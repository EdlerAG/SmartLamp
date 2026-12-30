#pragma once
#include <Arduino.h>
#include <Preferences.h>
#include <LittleFS.h>
#include <esp_task_wdt.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include "core/AppState.h"
#include "core/BootJournal.h"
#include "Config.h"

class StorageService {
private:
    BootJournal journal;
    SemaphoreHandle_t nvs_mutex = nullptr;
    SemaphoreHandle_t fs_mutex  = nullptr;
    bool fs_mounted = false;

    void ensureMutexes() {
        if (!nvs_mutex) nvs_mutex = xSemaphoreCreateRecursiveMutex();
        if (!fs_mutex)  fs_mutex  = xSemaphoreCreateMutex();
    }

    struct RecursiveLock {
        SemaphoreHandle_t m;
        bool locked = false;
        explicit RecursiveLock(SemaphoreHandle_t mtx) : m(mtx) {
            if (m) locked = (xSemaphoreTakeRecursive(m, pdMS_TO_TICKS(3000)) == pdTRUE);
        }
        ~RecursiveLock() {
            if (locked && m) xSemaphoreGiveRecursive(m);
        }
    };

    struct MutexLock {
        SemaphoreHandle_t m;
        bool locked = false;
        explicit MutexLock(SemaphoreHandle_t mtx) : m(mtx) {
            if (m) locked = (xSemaphoreTake(m, pdMS_TO_TICKS(5000)) == pdTRUE);
        }
        ~MutexLock() {
            if (locked && m) xSemaphoreGive(m);
        }
    };

public:
    StorageService() = default;

    bool initFs() {
        ensureMutexes();
        MutexLock lk(fs_mutex);
        if (LittleFS.begin(true)) {
            fs_mounted = true;
            return true;
        }
        Serial.println("[FS] LittleFS Mount Failed");
        fs_mounted = false;
        return false;
    }

    bool isFsMounted() const {
        return fs_mounted;
    }

    bool isOnboarded() {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", true)) {
            bool val = p.getBool("onboarded", false);
            p.end();
            return val;
        }
        return false;
    }

    void setOnboarded(bool val) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putBool("onboarded", val);
            if (val) p.remove("wiz_step");
            p.end();
        }
    }

    uint8_t getOnboardingStep() {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", true)) {
            uint8_t s = p.getUChar("wiz_step", 0);
            p.end();
            return s;
        }
        return 0;
    }

    void setOnboardingStep(uint8_t step) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putUChar("wiz_step", step);
            p.end();
        }
    }

    // Ключ браузерів, яким уже показали код. Скидання налаштувань його стирає
    String portalKey() {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        String key;
        if (p.begin("box_state", false)) {
            key = p.getString("portal_key", "");
            if (key.length() != 32) {
                char buf[33];
                for (int i = 0; i < 4; ++i) snprintf(buf + i * 8, 9, "%08lx", (unsigned long)esp_random());
                key = buf;
                p.putString("portal_key", key);
            }
            p.end();
        }
        return key;
    }

    // Власний ключ лампи, який видав сервер. Поки його немає, лампа представляється загальним ключем
    String lampKey() {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        String key;
        if (p.begin("box_state", true)) {
            if (p.isKey("lamp_key")) key = p.getString("lamp_key", "");
            p.end();
        }
        return key;
    }

    void saveLampKey(const String& key) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            if (key.length()) p.putString("lamp_key", key);
            else if (p.isKey("lamp_key")) p.remove("lamp_key");
            p.end();
        }
    }

    void factoryResetNvs() {
        ensureMutexes();
        {
            RecursiveLock lk(nvs_mutex);
            Preferences p;
            if (p.begin("box_state", false)) { p.clear(); p.end(); }
            if (p.begin("wifi_cfg", false))  { p.clear(); p.end(); }
            if (p.begin("boot_safety", false)) { p.clear(); p.end(); }
        }
        clearScreensaver();
    }

    uint32_t getSaverCrc() {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", true)) {
            uint32_t crc = p.getUInt("saver_crc", 0);
            p.end();
            return crc;
        }
        return 0;
    }

    void setSaverCrc(uint32_t crc) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putUInt("saver_crc", crc);
            p.end();
        }
    }

    bool getSaverShowClock() {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", true)) {
            bool clk = p.getBool("saver_clk", true);
            p.end();
            return clk;
        }
        return true;
    }

    void setSaverShowClock(bool val) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putBool("saver_clk", val);
            p.end();
        }
    }

    void setLastOtaSha(const char* sha) {
        if (!sha || sha[0] == '\0') return;
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putString("ota_sha", sha);
            p.end();
        }
    }

    bool saveSaverFile(const uint8_t* data, size_t len) {
        if (!data || len == 0) return false;
        ensureMutexes();
        if (!fs_mounted && !initFs()) return false;
        MutexLock lk(fs_mutex);
        if (!lk.locked) return false;

        const char* tmp_path = "/default_saver.tmp";
        if (LittleFS.exists(tmp_path)) LittleFS.remove(tmp_path);

        size_t free_fs = (LittleFS.totalBytes() > LittleFS.usedBytes()) ? (LittleFS.totalBytes() - LittleFS.usedBytes()) : 0;
        if (len + 8192 > free_fs && LittleFS.exists(Config::SAVER_FILE_PATH)) {
            LittleFS.remove(Config::SAVER_FILE_PATH);
        }

        File f = LittleFS.open(tmp_path, "w");
        if (!f) return false;

        size_t written = 0;
        const size_t chunk_sz = 4096;
        while (written < len) {
            esp_task_wdt_reset();
            size_t to_write = min(chunk_sz, len - written);
            size_t w = f.write(data + written, to_write);
            if (w == 0) break;
            written += w;
            vTaskDelay(pdMS_TO_TICKS(1));
        }
        f.flush();
        f.close();

        if (written != len) {
            LittleFS.remove(tmp_path);
            return false;
        }

        if (LittleFS.exists(Config::SAVER_FILE_PATH)) {
            LittleFS.remove(Config::SAVER_FILE_PATH);
        }
        if (!LittleFS.rename(tmp_path, Config::SAVER_FILE_PATH)) {
            LittleFS.remove(tmp_path);
            return false;
        }
        return true;
    }

    size_t loadSaverFile(uint8_t* dest, size_t max_len) {
        if (!dest || max_len == 0) return 0;
        ensureMutexes();
        if (!fs_mounted && !initFs()) return 0;
        MutexLock lk(fs_mutex);
        if (!lk.locked) return 0;
        if (!LittleFS.exists(Config::SAVER_FILE_PATH)) return 0;

        File f = LittleFS.open(Config::SAVER_FILE_PATH, "r");
        if (!f) return 0;

        size_t sz = f.size();
        if (sz == 0 || sz > max_len) {
            f.close();
            return 0;
        }

        size_t bytes_read = f.read(dest, sz);
        f.close();
        return bytes_read;
    }

    bool clearScreensaver() {
        ensureMutexes();
        setSaverCrc(0);
        if (!fs_mounted && !initFs()) return false;
        MutexLock lk(fs_mutex);
        if (!lk.locked) return false;
        if (LittleFS.exists("/default_saver.tmp")) LittleFS.remove("/default_saver.tmp");
        if (LittleFS.exists(Config::SAVER_FILE_PATH)) {
            return LittleFS.remove(Config::SAVER_FILE_PATH);
        }
        return true;
    }

    // Записує цей запуск у журнал. Викликати якомога раніше: наступний збій може статися будь-де
    void openBootJournal(AppState& state, char why) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("boot_log", false)) {
            if (p.getBytesLength("boots") == sizeof(journal.boots)) p.getBytes("boots", journal.boots, sizeof(journal.boots));
            journal.add(why);
            p.putBytes("boots", journal.boots, sizeof(journal.boots));
            p.end();
        }
        journal.text(state.boot_log);
    }

    void tickBootJournal(AppState& state) {
        if (!journal.live(millis() / 1000UL)) return;
        journal.text(state.boot_log);
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("boot_log", false)) {
            p.putBytes("boots", journal.boots, sizeof(journal.boots));
            p.end();
        }
    }

    void loadUserSettings(AppState& state) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            state.onboarded = p.getBool("onboarded", false);
            if (state.onboarded) {
                state.sys_ui_state = SystemUiState::SYS_NORMAL;
            }
            state.saver_crc        = p.getUInt("saver_crc", 0);
            state.saver_show_clock = p.getBool("saver_clk", true);

            String secret = p.getString("claim_secret", "");
            if (secret.length() < 8) {
                static const char chars[] = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz";
                char buf[13];
                for (int i = 0; i < 12; i++) {
                    buf[i] = chars[esp_random() % (sizeof(chars) - 1)];
                }
                buf[12] = '\0';
                secret = String(buf);
                p.putString("claim_secret", secret);
            }
            strncpy(state.claim_secret, secret.c_str(), sizeof(state.claim_secret) - 1);
            state.claim_secret[sizeof(state.claim_secret) - 1] = '\0';

            if (!state.onboarded) {
                uint8_t step = p.getUChar("wiz_step", 0);
                if (step <= (uint8_t)OnboardingStep::WIZ_STEP_DONE) {
                    state.onboarding_step = (OnboardingStep)step;
                }
            }

            if (p.isKey("l_mode"))  state.light_mode     = p.getUChar("l_mode", 0) % TOTAL_LIGHT_MODES;
            state.auto_brt = false;
            if (p.isKey("m_brt"))   state.manual_brt_idx = p.getUChar("m_brt", 2) % 4;
            if (p.isKey("m_pct"))   state.manual_brt_pct = p.getUChar("m_pct", 65);
            if (p.isKey("scr_ang")) state.screen_angle   = (p.getShort("scr_ang", 0) % 360 + 360) % 360;
            if (p.isKey("mus_fps")) state.music_fps      = AppState::musicFps(p.getUChar("mus_fps", 30));
            if (p.isKey("scr_mod")) state.screen_mode    = p.getUChar("scr_mod", SCREEN_CLIMATE) % MAIN_SCREEN_COUNT;
            if (p.isKey("sp_lnk"))  state.sp_linked      = p.getBool("sp_lnk", false);
            if (p.isKey("sp_view")) state.spotify_view = p.getUChar("sp_view", 0) % 2;
            if (p.isKey("cl_bg"))   state.climate_bg_style = p.getUChar("cl_bg", 0) % 2;
            if (p.isKey("n_dim"))   state.night_dim      = p.getBool("n_dim", false);
            if (p.isKey("an_spd"))  state.anim_speed     = constrain(p.getUChar("an_spd", 50), (uint8_t)1, (uint8_t)100);
            if (p.isKey("c_r"))     state.custom_r       = p.getUChar("c_r", 255);
            if (p.isKey("c_g"))     state.custom_g       = p.getUChar("c_g", 180);
            if (p.isKey("c_b"))     state.custom_b       = p.getUChar("c_b", 80);
            if (p.isKey("c_w"))     state.custom_w       = p.getUChar("c_w", 120);

            if (p.isKey("a_vol"))  state.audio_volume       = p.getUChar("a_vol", Config::DEFAULT_VOLUME);
            if (p.isKey("a_mut"))  state.audio_muted        = p.getBool("a_mut", false);
            if (p.isKey("t_beep")) state.touch_beep_enabled = p.getBool("t_beep", true);
            if (p.isKey("t_prof")) state.touch_click_profile = p.getUChar("t_prof", 0);

            if (p.isKey("t_trim")) state.temp_offset = p.getFloat("t_trim", 0.0f);
            else if (p.isKey("t_off")) {                            // у старих версіях −0,8 було грубою поправкою на нагрівання
                const float own = p.getFloat("t_off", -0.8f) + 0.8f;
                state.temp_offset = fabsf(own) < 0.05f ? 0.0f : own;
            }
            if (p.isKey("h_off")) state.humidity_offset = p.getFloat("h_off", 0.0f);
            if (p.isKey("p_off")) state.pressure_offset = p.getFloat("p_off", 0.0f);

            // Токен бота живе лише на сервері: стираємо копію, яку зберігали старі версії
            for (const char* old : {"tg_tok", "tg_adm", "tg_grl"}) if (p.isKey(old)) p.remove(old);

            String o_url = p.isKey("or_url") ? p.getString("or_url") : String(Config::ORACLE_SERVER_URL);
            String o_key = p.isKey("or_key") ? p.getString("or_key") : String(Config::ORACLE_API_KEY);
            state.setOracleConfig(o_url.c_str(), o_key.c_str());

            if (p.isKey("led_bot"))  state.led_layout.bottom_count         = p.getUShort("led_bot", Config::DEFAULT_BOTTOM_LEDS);
            if (p.isKey("led_bak"))  state.led_layout.back_count           = p.getUShort("led_bak", Config::DEFAULT_BACK_LEDS);
            if (p.isKey("led_off"))  state.led_layout.bottom_offset        = p.getUChar("led_off", 0);
            if (p.isKey("led_rev"))  state.led_layout.reversed             = p.getBool("led_rev", false);
            if (p.isKey("led_ma"))   state.led_layout.max_current_ma_div10 = p.getUChar("led_ma", 200);
            if (p.isKey("ota_sha")) {
                String ota_s = p.getString("ota_sha", "");
                strncpy(state.last_ota_sha256, ota_s.c_str(), sizeof(state.last_ota_sha256) - 1);
                state.last_ota_sha256[sizeof(state.last_ota_sha256) - 1] = '\0';
            }

            if (!p.isKey("led_bot") && p.isKey("led_cnt")) {
                uint16_t old_c = p.getUShort("led_cnt", 60);
                if (old_c > 24) {
                    state.led_layout.bottom_count = old_c - 24;
                    state.led_layout.back_count   = 24;
                } else {
                    state.led_layout.bottom_count = old_c;
                    state.led_layout.back_count   = 0;
                }
            }
            if (state.led_layout.bottom_count + state.led_layout.back_count > Config::MAX_LED_COUNT) {
                state.led_layout.bottom_count = Config::DEFAULT_BOTTOM_LEDS;
                state.led_layout.back_count   = Config::DEFAULT_BACK_LEDS;
            }
            state.led_layout.syncLegacy();
            p.end();
        }
    }

    void saveAudioSettings(uint8_t vol, bool muted, bool beep, uint8_t prof = 0) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putUChar("a_vol", vol);
            p.putBool("a_mut", muted);
            p.putBool("t_beep", beep);
            p.putUChar("t_prof", prof);
            p.end();
        }
    }

    void saveOracleConfig(AppState& state, const String& url, const String& key) {
        char cur_url[128], cur_key[64];
        state.getOracleConfig(cur_url, sizeof(cur_url), cur_key, sizeof(cur_key));

        const char* final_url = (url.length() > 8) ? url.c_str() : cur_url;
        const char* final_key = (key.length() > 0) ? key.c_str() : cur_key;

        state.setOracleConfig(final_url, final_key);
        state.cmd_reload_cloud_ws = true;

        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putString("or_url", final_url);
            p.putString("or_key", final_key);
            if (p.isKey("lamp_key")) p.remove("lamp_key");      // ключ видав попередній сервер
            p.end();
        }
    }

    void checkDelayedSave(AppState& state) {
        if (state.ota_in_progress) return;
        if (state.cmd_mark_onboarded.exchange(false)) {
            setOnboarded(true);
        }
        if (state.audio_settings_dirty && (millis() - state.audio_settings_change_ms >= 600)) {
            state.audio_settings_dirty = false;
            saveAudioSettings(state.audio_volume, state.audio_muted, state.touch_beep_enabled, state.touch_click_profile);
        }

        if (state.cloud_config_dirty) {
            state.cloud_config_dirty = false;
            char url[128], key[64];
            state.getOracleConfig(url, sizeof(url), key, sizeof(key));
            ensureMutexes();
            RecursiveLock lk(nvs_mutex);
            Preferences p;
            if (p.begin("box_state", false)) {
                p.putString("or_url", url);
                p.putString("or_key", key);
                p.end();
            }
        }

        if (state.led_layout_dirty) {
            state.led_layout_dirty = false;
            saveLedLayout(state.led_layout);
        }

        if (state.climate_offsets_dirty) {
            state.climate_offsets_dirty = false;
            saveClimateOffsets(state.temp_offset, state.humidity_offset, state.pressure_offset);
        }

        if (state.settings_dirty && (millis() - state.settings_change_ms >= 2000)) {
            state.settings_dirty = false;
            ensureMutexes();
            RecursiveLock lk(nvs_mutex);
            Preferences p;
            if (p.begin("box_state", false)) {
                p.putUChar("l_mode", state.light_mode);
                p.putBool("a_brt", state.auto_brt);
                p.putUChar("m_brt", state.manual_brt_idx);
                p.putShort("scr_ang", state.screen_angle);
                p.putUChar("m_pct", state.manual_brt_pct);
                p.putUChar("mus_fps", state.music_fps);
                p.putUChar("scr_mod", state.screen_mode % MAIN_SCREEN_COUNT);
                p.putBool("sp_lnk", state.sp_linked);
                p.putUChar("sp_view", state.spotify_view);
                p.putUChar("cl_bg", state.climate_bg_style);
                p.putBool("n_dim", state.night_dim);
                p.putUChar("an_spd", state.anim_speed);
                p.putUChar("c_r", state.custom_r);
                p.putUChar("c_g", state.custom_g);
                p.putUChar("c_b", state.custom_b);
                p.putUChar("c_w", state.custom_w);
                p.end();
            }
        }
    }

    void saveLedLayout(const LedLayoutConfig& cfg) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putUShort("led_bot", cfg.bottom_count);
            p.putUShort("led_bak", cfg.back_count);
            p.putUChar("led_off", cfg.bottom_offset);
            p.putBool("led_rev", cfg.reversed);
            p.putUChar("led_ma", cfg.max_current_ma_div10);
            p.putUShort("led_cnt", cfg.totalCount());
            p.end();
        }
    }

    void saveClimateOffsets(float t_off, float h_off, float p_off) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putFloat("t_trim", t_off);
            p.putFloat("h_off", h_off);
            p.putFloat("p_off", p_off);
            p.end();
        }
    }

    void saveScreenAngle(int16_t angle) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("box_state", false)) {
            p.putShort("scr_ang", (angle % 360 + 360) % 360);
            p.end();
        }
    }

    void loadWifiCredentials(String& ssid, String& pass) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("wifi_cfg", true)) {
            ssid = p.isKey("ssid") ? p.getString("ssid") : "";
            pass = p.isKey("pass") ? p.getString("pass") : "";
            p.end();
        }
    }

    void saveWifiCredentials(const String& ssid, const String& pass) {
        ensureMutexes();
        RecursiveLock lk(nvs_mutex);
        Preferences p;
        if (p.begin("wifi_cfg", false)) {
            p.putString("ssid", ssid);
            p.putString("pass", pass);
            p.end();
        }
    }
};
