#pragma once
#include <Arduino.h>
#include <Preferences.h>
#include <esp_ota_ops.h>
#include <esp_system.h>
#include <esp_task_wdt.h>
#include "Config.h"
#include "cloud/StandaloneOta.h"

/**
 * BootSafetyGuard (Zero-Brick 2027 Edition):
 * 1. Працює у парі з extern "C" bool verifyRollbackLater() { return true; } у main.cpp,
 *    щоб Arduino-ESP32 initArduino() НЕ підтверджував нову OTA-прошивку до завершення перевірки!
 * 2. Двоетапна OTA-пробація (ESP_OTA_IMG_PENDING_VERIFY):
 *    - Хмарний OTA (коли є збережений Wi-Fi): вимагає реального oracle_online після хвилини роботи (PROVEN_MS).
 *      Якщо за 150 с немає зв'язку із хмарою (або Wi-Fi онлайн 60 с без хмари) -> АВТО-ВІДКАТ!
 *    - Локальний OTA (/update через AP) : підтвердження після хвилини роботи.
 * 3. Рахує streak у NVS ВИКЛЮЧНО для реальних крашів (PANIC / WDT). Обнуляє його лише після STEADY_MS роботи:
 *    лампа, що виходить на зв'язок і за 20 с падає, інакше перезапускалася б вічно.
 * 4. У Failsafe Rescue Mode (streak >= 3 без відкату) НІКОЛИ не підтверджує биту прошивку.
 * 5. Промотує pending_ota_sha -> ota_sha в NVS виключно після підтвердження стабільності.
 */
class BootSafetyGuard {
    static constexpr uint32_t PROVEN_MS = 60000;                    // стільки має пропрацювати нова прошивка (сторож спрацьовує за 20 с)
    static constexpr uint32_t STEADY_MS = 180000;                   // після цього попередні збої вже не рахуються
private:
    static bool& isConfirmed() {
        static bool s_confirmed = false;
        return s_confirmed;
    }

    static uint32_t& getStreak() {
        static uint32_t s_streak = 0;
        return s_streak;
    }

    static uint32_t& getBootMs() {
        static uint32_t s_ms = 0;
        return s_ms;
    }

    static uint32_t& getWifiConnectedAtMs() {
        static uint32_t s_wifi_ms = 0;
        return s_wifi_ms;
    }

    static bool& getFailsafe() {
        static bool s_failsafe = false;
        return s_failsafe;
    }

    static bool& getForceAp() {
        static bool s_force_ap = false;
        return s_force_ap;
    }

    static String& confirmedSha() {
        static String s_sha;
        return s_sha;
    }

    static bool& isUnderProbation() {
        static bool s_probation = false;
        return s_probation;
    }

    static bool& wasLocalOta() {
        static bool s_local = false;
        return s_local;
    }

    static bool isCrashResetReason(esp_reset_reason_t rst) {
        return rst == ESP_RST_PANIC ||
               rst == ESP_RST_INT_WDT ||
               rst == ESP_RST_TASK_WDT ||
               rst == ESP_RST_WDT;
    }

    static void triggerVerifiedRollback(const char* reason) {
        Serial.printf("[BootSafetyGuard] CRITICAL ROLLBACK: %s\n", reason);
        Preferences p;
        if (p.begin("boot_safety", false)) {
            String bad_sha = p.getString("pending_sha", "");
            if (bad_sha.length() < 16) {                            // уже підтверджена, а падає: знов її не ставимо
                Preferences box;
                if (box.begin("box_state", true)) {
                    bad_sha = box.getString("ota_sha", "");
                    box.end();
                }
            }
            if (bad_sha.length() >= 16) {
                p.putString("failed_sha", bad_sha);
            }
            p.putUInt("streak", 0);
            p.putBool("local_ota", false);
            p.remove("pending_sha");
            p.end();
        }
        delay(150);
        if (esp_ota_check_rollback_is_possible()) {
            esp_err_t err = esp_ota_mark_app_invalid_rollback_and_reboot();
            Serial.printf("[BootSafetyGuard] esp_ota_mark_app_invalid_rollback_and_reboot err=0x%X\n", err);
        }
        getFailsafe() = true;
    }

public:
    static bool isFailedOtaSha(const char* sha) {
        if (!sha || strlen(sha) < 16) return false;
        String failed = "";
        Preferences p;
        if (p.begin("boot_safety", true)) {
            failed = p.getString("failed_sha", "");
            p.end();
        }
        if (failed.length() < 16) return false;
        String cand(sha);
        cand.toLowerCase();
        failed.toLowerCase();
        return cand.startsWith(failed) || failed.startsWith(cand);
    }
    static void markLocalOtaPending() {
        Preferences p;
        if (p.begin("boot_safety", false)) {
            p.putBool("local_ota", true);
            p.end();
        }
    }

    static void setPendingOtaSha(const char* sha) {
        if (!sha || sha[0] == '\0') return;
        Preferences p;
        if (p.begin("boot_safety", false)) {
            p.putString("pending_sha", sha);
            p.putBool("local_ota", false);
            p.end();
        }
    }

    static void getRunningElfSha256Hex(char* out, size_t max_len) {
        if (!out || max_len < 17) return;
        out[0] = '\0';
        const esp_app_desc_t* desc = esp_ota_get_app_description();
        if (!desc) return;
        size_t bytes = (max_len - 1) / 2;
        if (bytes > sizeof(desc->app_elf_sha256)) bytes = sizeof(desc->app_elf_sha256);
        for (size_t i = 0; i < bytes; ++i) {
            snprintf(out + i * 2, 3, "%02x", desc->app_elf_sha256[i]);
        }
        out[bytes * 2] = '\0';
    }

    static void onEarlyBoot() {
        getBootMs() = millis();
        esp_reset_reason_t rst = esp_reset_reason();

        // 1. Ліву кнопку тримають, коли вмикають лампу в розетку: 1.5 с -> аварійна точка доступу.
        // Після перезапуску самої лампи (оновлення, команда) кнопку не слухаємо: випадковий дотик забрав би її
        // з домашнього Wi-Fi, а нову прошивку лишив би без перевірки й без відкату
        const bool by_hand = rst == ESP_RST_POWERON || rst == ESP_RST_BROWNOUT || rst == ESP_RST_EXT;
        pinMode(Config::PIN_TOUCH_LEFT, INPUT_PULLDOWN);
        if (by_hand && digitalRead(Config::PIN_TOUCH_LEFT) == HIGH) {
            bool sustained = true;
            for (int i = 0; i < 15; i++) {
                delay(100);
                esp_task_wdt_reset();
                if (digitalRead(Config::PIN_TOUCH_LEFT) != HIGH) {
                    sustained = false;
                    break;
                }
            }
            if (sustained) {
                getForceAp() = true;
                Serial.println("[BootSafetyGuard] Hardware LEFT touch held 1.5s -> Force Emergency AP");
            }
        }

        // 2. Перевірка випробувального статусу OTA (ESP_OTA_IMG_PENDING_VERIFY)
        const esp_partition_t* running = esp_ota_get_running_partition();
        if (running) {
            esp_ota_img_states_t ota_state = ESP_OTA_IMG_UNDEFINED;
            if (esp_ota_get_state_partition(running, &ota_state) == ESP_OK) {
                if (ota_state == ESP_OTA_IMG_NEW || ota_state == ESP_OTA_IMG_PENDING_VERIFY) {
                    isUnderProbation() = true;
                    Serial.printf("[BootSafetyGuard] OTA probation active on %s (0x%08X)\n",
                                  running->label, running->address);
                }
            }
        }

        // 3. Лічильник аварійних крашів у NVS + прапорець локального OTA
        Preferences prefs;
        if (prefs.begin("boot_safety", false)) {
            wasLocalOta() = prefs.getBool("local_ota", false);
            uint32_t prev_streak = prefs.getUInt("streak", 0);
            if (isCrashResetReason(rst)) {
                getStreak() = prev_streak + 1;
                prefs.putUInt("streak", getStreak());
            } else {
                getStreak() = 0;
                if (prev_streak != 0) {
                    prefs.putUInt("streak", 0);
                }
            }
            prefs.end();
        }

        Serial.printf("[BootSafetyGuard] Boot started (rst=%d, crash_streak=%u, probation=%d, local_ota=%d)\n",
                      (int)rst, getStreak(), isUnderProbation() ? 1 : 0, wasLocalOta() ? 1 : 0);

        // 4. Захист від реального crash-loop (3 аварії PANIC/WDT поспіль)
        if (getStreak() >= 3) {
            if (esp_ota_check_rollback_is_possible()) {
                triggerVerifiedRollback("Crash loop detected (streak >= 3)");
            } else {
                Serial.println("[BootSafetyGuard] Rollback unavailable -> FAILSAFE RESCUE MODE");
                getFailsafe() = true;
            }
        }
    }

    static bool isFailsafeMode() {
        return getFailsafe();
    }

    static bool isForceApRecovery() {
        return getForceAp();
    }

    static bool isProbationActive() {
        return isUnderProbation() && !isConfirmed();
    }

    static void tick(bool is_cloud_online, bool is_wifi_connected = false) {
        if (isConfirmed() || getFailsafe() || getForceAp()) return;

        uint32_t now = millis();
        uint32_t uptime = now - getBootMs();

        if (is_wifi_connected && !is_cloud_online) {                // скільки Wi-Fi є, а сервера не чути
            if (getWifiConnectedAtMs() == 0) getWifiConnectedAtMs() = now;
        } else {
            getWifiConnectedAtMs() = 0;
        }

        if (isUnderProbation()) {
            // Оновлення прийшло через Wi-Fi, тож підтверджує його лише вихід на сервер. Якщо нова прошивка «не бачить»
            // збереженої мережі, це теж її вада, а не лампа без Wi-Fi: повертаємося на попередню
            if (!wasLocalOta()) {
                if (is_cloud_online && uptime >= PROVEN_MS) {
                    Serial.printf("[BootSafetyGuard] Cloud OTA verified ONLINE (uptime=%ums)\n", uptime);
                    markBootSuccessful();
                    return;
                }
                bool wifi_ok_cloud_dead = (getWifiConnectedAtMs() > 0) && ((now - getWifiConnectedAtMs()) >= 60000UL);
                if (wifi_ok_cloud_dead || uptime >= 150000UL) {
                    if (esp_ota_check_rollback_is_possible()) {
                        triggerVerifiedRollback(wifi_ok_cloud_dead
                            ? "Cloud unreachable for 60s on active Wi-Fi during OTA probation"
                            : "OTA probation timeout (150s) without cloud sync");
                    } else {
                        // Немає куди відкочуватись — не зациклюємо, лишаємось працювати
                        markBootSuccessful();
                    }
                }
                return;
            }

            // Файл поставили власноруч через сторінку лампи: сервера поруч може й не бути
            if (uptime >= PROVEN_MS) {
                Serial.printf("[BootSafetyGuard] Local/Offline OTA probation passed (uptime=%ums)\n", uptime);
                markBootSuccessful();
            }
            return;
        }

        // Звичайне завантаження (не пробація)
        if (uptime >= STEADY_MS) {
            markBootSuccessful();
        }
    }

    static void markBootSuccessful() {
        if (isConfirmed() || getFailsafe()) return;
        isConfirmed() = true;

        String promoted_sha = "";
        Preferences prefs;
        if (prefs.begin("boot_safety", false)) {
            if (prefs.getUInt("streak", 0) != 0) prefs.putUInt("streak", 0);
            if (prefs.getBool("local_ota", false)) prefs.putBool("local_ota", false);
            promoted_sha = prefs.getString("pending_sha", "");
            if (promoted_sha.length() > 0) {
                prefs.remove("pending_sha");
                prefs.remove("failed_sha");
            }
            prefs.end();
        }

        if (promoted_sha.length() > 0) {
            confirmedSha() = promoted_sha;
            Preferences box;
            if (box.begin("box_state", false)) {
                box.putString("ota_sha", promoted_sha);
                box.end();
            }
        }

        esp_ota_mark_app_valid_cancel_rollback();
        Serial.printf("[BootSafetyGuard] Firmware confirmed stable (uptime=%ums)\n",
                      millis() - getBootMs());
    }

    /** Один раз віддає відбиток щойно підтвердженої прошивки: лампа має називати серверу її, а не попередню. */
    static bool takeConfirmedSha(char* out, size_t size) {
        if (confirmedSha().length() == 0) return false;
        strlcpy(out, confirmedSha().c_str(), size);
        confirmedSha() = String();
        return true;
    }

    static uint32_t getBootStreak() {
        return getStreak();
    }
};
