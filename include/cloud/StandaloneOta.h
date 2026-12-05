#pragma once
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Update.h>
#include <esp_ota_ops.h>
#include <esp_task_wdt.h>
#include <mbedtls/sha256.h>

/**
 * ============================================================================
 * Standalone Remote Firmware Flasher (v3.8 Hallmark & Standalone OTA Edition)
 * Zero-dependency, single-header production module for ESP32-S3.
 * ============================================================================
 */

using OtaProgressCallback = void(*)(uint8_t percent, const char* status_msg);

class StandaloneOta {
public:
    static void confirmBootValid() {
        esp_err_t err = esp_ota_mark_app_valid_cancel_rollback();
        if (err == ESP_OK) {
            Serial.println("[StandaloneOTA] Boot partition confirmed valid (rollback cancelled).");
        } else {
            Serial.printf("[StandaloneOTA] confirmBootValid warning: 0x%X\n", err);
        }
    }

    static bool canRollback() {
        return esp_ota_check_rollback_is_possible();
    }

    static bool rollback(String* err_out = nullptr) {
        if (!esp_ota_check_rollback_is_possible()) {
            if (err_out) *err_out = "Попередній валідний розділ Flash відсутній.";
            return false;
        }
        esp_err_t err = esp_ota_mark_app_invalid_rollback_and_reboot();
        if (err == ESP_OK) {
            return true;
        }
        if (Update.rollBack()) {
            return true;
        }
        if (err_out) *err_out = "Помилка rollback (0x" + String((unsigned)err, HEX) + ").";
        return false;
    }

    static String getPartitionInfo() {
        const esp_partition_t* running = esp_ota_get_running_partition();
        char buf[96];
        snprintf(buf, sizeof(buf), "%s (0x%08X)",
                 running ? running->label : "app",
                 running ? running->address : 0);
        return String(buf);
    }

    static bool flashFromUrl(const char* url,
                            const char* expected_sha256 = nullptr,
                            OtaProgressCallback cb = nullptr,
                            String* err_out = nullptr,
                            bool auto_restart = true,
                            const char* device_key = nullptr) {
        if (!url || strlen(url) < 10) {
            if (err_out) *err_out = "Порожній або занадто короткий URL прошивки.";
            return false;
        }

        String str_url(url);
        str_url.trim();
        bool is_https = str_url.startsWith("https://");
        if (!str_url.startsWith("http://") && !is_https) {
            if (err_out) *err_out = "URL має починатися з http:// або https://";
            return false;
        }

        if (WiFi.status() != WL_CONNECTED) {
            if (err_out) *err_out = "Wi-Fi не підключено.";
            return false;
        }

        if (cb) cb(0, "Підключення до сервера...");

        WiFiClientSecure sec_client;
        WiFiClient       net_client;
        HTTPClient       http;

        if (is_https) {
            sec_client.setInsecure();
            sec_client.setTimeout(10);
            sec_client.setNoDelay(true);
        } else {
            net_client.setNoDelay(true);
        }

        http.setConnectTimeout(7000);
        http.setTimeout(10000);
        http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
        http.addHeader("ngrok-skip-browser-warning", "1");
        http.addHeader("User-Agent", "MagicBox-OTA/7.7");
        if (device_key && device_key[0] != '\0') {
            http.addHeader("X-Device-Key", device_key);
        }

        esp_task_wdt_reset();
        bool begun = is_https ? http.begin(sec_client, str_url) : http.begin(net_client, str_url);
        if (!begun) {
            if (err_out) *err_out = "Не вдалося ініціалізувати HTTP-з'єднання.";
            return false;
        }

        esp_task_wdt_reset();
        int http_code = http.GET();
        esp_task_wdt_reset();
        if (http_code != HTTP_CODE_OK) {
            http.end();
            if (err_out) *err_out = "Помилка HTTP сервера: " + String(http_code);
            return false;
        }

        int total_len = http.getSize();
        if (total_len > 0 && total_len < 150000) {
            http.end();
            if (err_out) *err_out = "Файл замалий для прошивки ESP32 (" + String(total_len) + " Б).";
            return false;
        }

        constexpr size_t CHUNK_SIZE = 4096;
        uint8_t* buff = (uint8_t*)heap_caps_malloc(CHUNK_SIZE, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
        if (!buff) buff = (uint8_t*)malloc(CHUNK_SIZE);
        if (!buff) {
            http.end();
            if (err_out) *err_out = "Недостатньо RAM/PSRAM для буфера OTA.";
            return false;
        }

        // Ініціалізація SHA256 контексту для контролю цілісності на льоту
        mbedtls_sha256_context sha_ctx;
        mbedtls_sha256_init(&sha_ctx);
        mbedtls_sha256_starts(&sha_ctx, 0); // 0 = SHA-256

        WiFiClient* stream = http.getStreamPtr();
        size_t written = 0;
        bool header_checked = false;
        uint8_t hdr_buf[16];
        size_t hdr_len = 0;
        uint32_t last_data_ms = millis();
        uint32_t last_yield_ms = millis();
        uint8_t last_pct = 0;

        if (cb) cb(1, "Перевірка заголовка...");

        uint32_t ota_global_start_ms = millis();

        while (http.connected() && (total_len > 0 ? (written < (size_t)total_len) : true)) {
            esp_task_wdt_reset();

            if (millis() - ota_global_start_ms > 120000) {
                Update.abort();
                mbedtls_sha256_free(&sha_ctx);
                http.end();
                free(buff);
                if (err_out) *err_out = "Загальний тайм-аут OTA перевищено (120 с).";
                return false;
            }
            size_t avail = stream->available();
            if (avail > 0) {
                last_data_ms = millis();
                size_t to_read = (avail > CHUNK_SIZE) ? CHUNK_SIZE : avail;
                int c = stream->readBytes(buff, to_read);
                if (c <= 0) break;

                // Накопичуємо перші >=14 байт для гарантованої перевірки 0xE9 та chip_id ESP32-S3 (0x0009 LE)
                if (!header_checked) {
                    size_t need = (hdr_len < 14) ? (14 - hdr_len) : 0;
                    size_t take = ((size_t)c < need) ? (size_t)c : need;
                    if (take > 0) {
                        memcpy(hdr_buf + hdr_len, buff, take);
                        hdr_len += take;
                    }
                    if (hdr_len >= 1 && hdr_buf[0] != 0xE9) {
                        mbedtls_sha256_free(&sha_ctx);
                        http.end();
                        free(buff);
                        if (err_out) *err_out = "Файл не є прошивкою ESP32 (немає магічного байта 0xE9).";
                        return false;
                    }
                    if (hdr_len < 14) {
                        // Чекаємо наступну порцію заголовка перед Update.begin()
                        continue;
                    }
                    uint16_t chip_id = (uint16_t)hdr_buf[12] | ((uint16_t)hdr_buf[13] << 8);
                    if (chip_id != 0x0009) {
                        mbedtls_sha256_free(&sha_ctx);
                        http.end();
                        free(buff);
                        if (err_out) *err_out = "Несумісний чіп прошивки (очікується ESP32-S3 0x0009, отримано 0x" + String(chip_id, HEX) + ").";
                        return false;
                    }
                    if (!Update.begin(total_len > 0 ? total_len : UPDATE_SIZE_UNKNOWN, U_FLASH)) {
                        mbedtls_sha256_free(&sha_ctx);
                        http.end();
                        free(buff);
                        if (err_out) *err_out = "Update.begin failed (недостатньо місця у розділі).";
                        return false;
                    }
                    header_checked = true;

                    // Записуємо накопичений заголовок + хвіст поточного чанка
                    mbedtls_sha256_update(&sha_ctx, hdr_buf, hdr_len);
                    esp_task_wdt_reset();
                    if (Update.write(hdr_buf, hdr_len) != hdr_len) {
                        Update.abort();
                        mbedtls_sha256_free(&sha_ctx);
                        http.end();
                        free(buff);
                        if (err_out) *err_out = "Помилка запису заголовка у Flash.";
                        return false;
                    }
                    written += hdr_len;

                    if ((size_t)c > take) {
                        size_t rem = (size_t)c - take;
                        mbedtls_sha256_update(&sha_ctx, buff + take, rem);
                        esp_task_wdt_reset();
                        if (Update.write(buff + take, rem) != rem) {
                            Update.abort();
                            mbedtls_sha256_free(&sha_ctx);
                            http.end();
                            free(buff);
                            if (err_out) *err_out = "Помилка запису у Flash-пам'ять.";
                            return false;
                        }
                        written += rem;
                    }
                } else {
                    mbedtls_sha256_update(&sha_ctx, buff, c);
                    esp_task_wdt_reset();
                    if (Update.write(buff, c) != (size_t)c) {
                        Update.abort();
                        mbedtls_sha256_free(&sha_ctx);
                        http.end();
                        free(buff);
                        if (err_out) *err_out = "Помилка запису у Flash-пам'ять.";
                        return false;
                    }
                    written += c;
                }
                if (total_len > 0) {
                    uint8_t pct = (uint8_t)(((uint64_t)written * 100ULL) / (uint64_t)total_len);
                    if (pct != last_pct) {
                        last_pct = pct;
                        if (cb) cb(pct, "Запис у Flash...");
                    }
                }

                if (millis() - last_yield_ms >= 12) {
                    last_yield_ms = millis();
                    vTaskDelay(pdMS_TO_TICKS(1));
                }
            } else {
                if (millis() - last_data_ms > 15000) {
                    Update.abort();
                    mbedtls_sha256_free(&sha_ctx);
                    http.end();
                    free(buff);
                    if (err_out) *err_out = "Тайм-аут завантаження (15 с без даних).";
                    return false;
                }
                esp_task_wdt_reset();
                vTaskDelay(pdMS_TO_TICKS(2));
            }
        }

        http.end();
        free(buff);

        // Фіналізація та порівняння SHA256
        uint8_t sha_bytes[32];
        mbedtls_sha256_finish(&sha_ctx, sha_bytes);
        mbedtls_sha256_free(&sha_ctx);

        char calc_sha[65];
        for (int i = 0; i < 32; i++) {
            snprintf(calc_sha + i * 2, 3, "%02x", sha_bytes[i]);
        }
        calc_sha[64] = '\0';

        if (expected_sha256 && strlen(expected_sha256) >= 32) {
            String exp_s(expected_sha256);
            exp_s.trim();
            exp_s.toLowerCase();
            String calc_s(calc_sha);
            calc_s.toLowerCase();

            if (!calc_s.startsWith(exp_s) && !exp_s.startsWith(calc_s)) {
                Update.abort();
                if (err_out) {
                    *err_out = "Незбіг SHA256! Розраховано: " + calc_s.substring(0, 12) +
                               "... Очікувалось: " + exp_s.substring(0, 12) + "...";
                }
                return false;
            }
        }

        // Сувора перевірка повноти завантаження (захист від обірваного TCP без expected_sha256)
        if (!header_checked || written < 150000 || (total_len > 0 && written != (size_t)total_len)) {
            Update.abort();
            if (err_out) {
                *err_out = "Неповне завантаження прошивки (" + String((unsigned long)written) +
                           " / " + String(total_len) + " байт).";
            }
            return false;
        }

        if (!Update.end(total_len <= 0) || Update.hasError()) {
            if (err_out) *err_out = "Помилка фіналізації Flash (Update.end failed).";
            return false;
        }

        if (cb) cb(100, "Оновлено успішно! Перезавантаження...");
        Serial.printf("[StandaloneOTA] Successfully flashed %u bytes. SHA256: %s\n", written, calc_sha);

        if (auto_restart) {
            vTaskDelay(pdMS_TO_TICKS(600));
            ESP.restart();
        }
        return true;
    }
};
