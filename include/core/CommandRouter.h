#pragma once
#include <Arduino.h>
#include "core/AppState.h"
#include "cloud/OtaTrust.h"

class CommandRouter {
private:
    static void sanitizeJsonStr(const char* in, char* out, size_t max_len) {
        size_t j = 0;
        for (size_t i = 0; in[i] != '\0' && j < max_len - 1; i++) {
            char c = in[i];
            if (c == '\"' || c == '\\') c = '\'';
            else if ((uint8_t)c < 0x20) c = ' ';
            out[j++] = c;
        }
        out[j] = '\0';
    }

    static void showLightToast(AppState& state, const char* title) {
        state.showHudToast(title, getLightModeName(state.light_mode));
    }

    static void applyBrightnessPreset(AppState& state, uint8_t idx) {
        static constexpr uint8_t PCT_MAP[4] = {15, 35, 65, 100};
        state.auto_brt = false;
        state.manual_brt_idx = idx % 4;
        state.manual_brt_pct = PCT_MAP[state.manual_brt_idx];
        state.markSettingsDirty();
        state.showHudToast("Яскравість", getBrightnessPresetName(state.manual_brt_idx));
    }

public:
    static const char* getModeNameUa(uint8_t mode) {
        static const char* const names_ua[TOTAL_LIGHT_MODES] = {
            "☀️ Теплий затишок",
            "🕯 Жива свічка",
            "🍯 Бурштинова свічка",
            "🔥 Камін з іскрами",
            "🌅 Захід сонця",
            "🌸 Сакура Неон",
            "🌌 Північне сяйво",
            "🌊 Океанський бриз",
            "⚡ Кібер-комета",
            "🌈 Веселка",
            "🌑 Вимкнено",
            "🎵 Spotify AmbiLight",
            "🎨 Свій колір"
        };
        return names_ua[mode % TOTAL_LIGHT_MODES];
    }

    static const char* getBrightnessPresetName(uint8_t idx) {
        static const char* const b_names[4] = {
            "15%, нічник",
            "35%, м'яко",
            "65%, комфортно",
            "100%, максимум"
        };
        return b_names[idx % 4];
    }

    static void setLightMode(AppState& state, uint8_t mode) {
        state.light_mode = mode % TOTAL_LIGHT_MODES;
        if (state.light_mode == MODE_LIGHT_OFF) {
            state.sleep_timer_active = false;
        }
        state.markSettingsDirty();
        showLightToast(state, "Режим світла");
    }

    static void nextLightMode(AppState& state) {
        state.light_mode = (state.light_mode + 1) % TOTAL_LIGHT_MODES;
        state.markSettingsDirty();
        showLightToast(state, "Режим світла");
    }

    static void togglePower(AppState& state) {
        if (state.light_mode == MODE_LIGHT_OFF) {
            state.light_mode = MODE_WARM_COZY;
            showLightToast(state, "Світло увімкнено");
        } else {
            state.light_mode = MODE_LIGHT_OFF;
            state.sleep_timer_active = false;
            state.showHudToast("Світло вимкнено", "");
        }
        state.markSettingsDirty();
    }

    static void setScreenAngle(AppState& state, int16_t angle) {
        state.screen_angle = (angle % 360 + 360) % 360;
        state.ui_force_dirty = true;
        state.markSettingsDirty();
        char sub[32];
        snprintf(sub, sizeof(sub), "%d°", state.screen_angle);
        state.showHudToast("Поворот екрана", sub);
    }

    static void setBrightnessPercent(AppState& state, uint8_t pct) {
        state.setBrightnessPercent(pct);
        char sub[32];
        snprintf(sub, sizeof(sub), "%u%%", pct);
        state.showHudToast("Яскравість", sub);
    }

    static void setBrightnessPreset(AppState& state, bool /*auto_mode*/, uint8_t preset_idx = 2) {
        applyBrightnessPreset(state, preset_idx);
    }

    static void cycleBrightness(AppState& state) {
        applyBrightnessPreset(state, state.manual_brt_idx + 1);
    }

    static void setAnimSpeed(AppState& state, uint8_t spd) {
        state.setAnimSpeed(spd);
        char sub[32];
        snprintf(sub, sizeof(sub), "%u%%", spd);
        state.showHudToast("Швидкість анімації", sub);
    }

    static void setCustomRgbw(AppState& state, uint8_t r, uint8_t g, uint8_t b, uint8_t w) {
        state.setCustomRgbw(r, g, b, w);
        state.showHudToast("Режим світла", getLightModeName(MODE_CUSTOM));
    }

    static void setVolume(AppState& state, uint8_t vol) {
        state.setVolume(vol);
        char sub[32];
        snprintf(sub, sizeof(sub), "%u%%", (vol * 100) / 21);
        state.showHudToast("Гучність", sub);
    }

    static void setMute(AppState& state, bool muted) {
        state.setMute(muted);
        if (muted) {
            state.showHudToast("Звук", "Вимкнено");
        } else {
            char sub[32];
            snprintf(sub, sizeof(sub), "%u%%", (state.audio_volume * 100) / 21);
            state.showHudToast("Звук увімкнено", sub);
        }
    }

    static void setTouchBeep(AppState& state, bool beep) {
        state.setTouchBeep(beep);
    }

    static void stopActiveMedia(AppState& state) {
        state.stopActiveMedia();
    }

    static void setMediaTimer(AppState& state, uint16_t minutes) {
        state.setMediaTimer(minutes);
    }

    static void setSleepTimer(AppState& state, uint16_t minutes) {
        if (minutes == 0) {
            state.sleep_timer_active = false;
        } else {
            uint32_t dur = (uint32_t)minutes * 60000UL;
            state.sleep_timer_total_ms = dur;
            state.sleep_timer_end_ms   = millis() + dur;
            state.sleep_timer_active   = true;
            if (state.light_mode == MODE_LIGHT_OFF) {
                state.light_mode = MODE_AMBER_EMBER;
            }
        }
        state.registerActivity();
    }

    static void nextInboxMessage(AppState& state) {
        if (state.inbox_count > 1) {
            state.inbox_view_idx = (state.inbox_view_idx + 1) % state.inbox_count;
            state.registerActivity();
        }
    }

    static void pushMessage(AppState& state, const char* sender, const char* text) {
        state.setTelegramData(sender, text);
        state.screen_mode = SCREEN_SMART_HUB;
        state.markSettingsDirty();
        state.triggerLedNotification(NOTIFY_CYAN_WAVE);
    }

    static void buildStatusJson(AppState& state, char* out, size_t max_len, bool for_cloud) {
        char t_str[10];
        state.getTimeString(t_str, sizeof(t_str));

        bool ack_flag = false;
        int8_t sp_act = 0;
        bool alarm_off_flag = false;

        portENTER_CRITICAL(&state.mux);
        if (state.oracle_online && state.oracle_manages_bot) {
            ack_flag = state.cmd_send_tg_ack;
        }
        sp_act = state.cmd_spotify_action;
        alarm_off_flag = state.alarm_dismissed;
        portEXIT_CRITICAL(&state.mux);

        // Чесна передача тиску за прапорцем pressure_valid (не відкидаємо реальні 750.0 мм!)
        float send_p = state.pressure_valid ? state.pressure : 0.0f;

        snprintf(out, max_len,
                 "{\"fw\":\"%s\",\"t\":%.1f,\"h\":%.0f,\"p\":%.1f,\"p_diff\":%.1f,\"l\":%d,"
                 "\"m\":%d,\"m_name\":\"%s\","
                 "\"auto_b\":%s,\"b_idx\":%d,\"b_pct\":%d,"
                 "\"vol\":%u,\"muted\":%s,\"t_beep\":%s,\"t_prof\":%u,\"dnd\":%s,\"n_dim\":%s,"
                 "\"tmr\":%s,\"tmr_s\":%u,\"tmr_p\":%s,\"tmr_m\":%u,"
                 "\"sleep_m\":%u,\"media_m\":%u,\"scr\":%d,\"rssi\":%d,\"time\":\"%s\","
                 "\"unread\":%s,\"inbox_cnt\":%u,\"oracle\":%s,"
                 "\"sp_act\":%d,\"sp_playing\":%s,"
                 "\"heap\":%lu,\"heap_blk\":%lu,\"art_w\":%u,\"psram_free\":%lu,"
                 "\"rst\":\"%s\","
                 "\"claim\":\"%s\","
                 "\"alarm_off\":%s,"
                 "\"ack\":%s,"
                 "\"ota\":%u,\"ota_pct\":%u,\"ws_rec\":%u,\"scr_ang\":%d,\"sav_f\":%u,\"anm_f\":%u,"
                 "\"cpu_mhz\":%u,\"chip_t\":%.1f,"
                 "\"stk_net\":%lu,\"stk_cld\":%lu,\"stk_led\":%lu,\"stk_push\":%lu,"
                 "\"led_bot\":%u,\"led_bak\":%u,\"led_cnt\":%u,\"led_off\":%u,\"led_rev\":%s,\"led_ma\":%u,\"spd\":%u,\"rgbw\":[%u,%u,%u,%u],\"t_off\":%.1f,\"h_off\":%.0f,\"p_off\":%.0f,\"up\":%lu,\"ota_sha\":\"%s\",\"ota_err\":\"%s\",\"sig\":%u,\"fps\":%u,\"f_ms\":%.1f,\"p_ms\":%.1f,\"f_gap\":%u,\"f_stl\":%u,\"mus_fps\":%u,\"g_ms\":%.1f,\"g_late\":%u,\"heat\":%.2f,\"boots\":\"%s\"}",
                 Config::FW_VERSION,
                 state.temperature, state.humidity, send_p, state.pressure_diff, state.light_percent,
                 state.light_mode, getModeNameUa(state.light_mode),
                 state.auto_brt ? "true" : "false", state.manual_brt_idx, state.getLedBrightnessPercent(),
                 state.audio_volume, state.audio_muted ? "true" : "false", state.touch_beep_enabled ? "true" : "false", (unsigned int)state.touch_click_profile,
                 state.dnd_mode ? "true" : "false", state.night_dim ? "true" : "false",
                 state.timer_active ? "true" : "false", (unsigned)state.timerLeftSeconds(),
                 state.timer_paused ? "true" : "false", (unsigned)state.timer_min,
                 state.getSleepTimerRemainingMin(), state.getMediaRemainingMin(), state.screen_mode, (int)state.wifi_rssi, t_str,
                 state.tg_unread ? "true" : "false", state.inbox_count,
                 state.oracle_online ? "true" : "false",
                 (int)sp_act, state.spotify.playing ? "true" : "false",
                 (unsigned long)ESP.getFreeHeap(), (unsigned long)ESP.getMaxAllocHeap(), state.song_art_wanted[0] ? 1u : 0u, (unsigned long)ESP.getFreePsram(),
                 state.reset_reason,
                 for_cloud ? state.claim_secret : "",      // секрет прив'язки знає лише сервер
                 alarm_off_flag ? "true" : "false",
                 ack_flag ? "true" : "false",
                 state.ota_in_progress ? 1 : 0, (unsigned int)state.ota_progress.load(), (unsigned int)state.ws_reconnect_cnt,
                 (int)state.screen_angle, (unsigned int)state.saver_num_frames, (unsigned int)state.anim_frames_count,
                 (unsigned int)getCpuFrequencyMhz(), (float)state.chip_temp,
                 (unsigned long)state.stk_net, (unsigned long)state.stk_cloud, (unsigned long)state.stk_led, (unsigned long)state.stk_push,
                 (unsigned int)state.led_layout.bottom_count, (unsigned int)state.led_layout.back_count,
                 (unsigned int)state.led_layout.totalCount(), (unsigned int)state.led_layout.bottom_offset,
                 state.led_layout.reversed ? "true" : "false",
                 (unsigned int)(state.led_layout.max_current_ma_div10 * 10),
                 (unsigned int)state.anim_speed, (unsigned int)state.custom_r, (unsigned int)state.custom_g,
                 (unsigned int)state.custom_b, (unsigned int)state.custom_w,
                  state.temp_offset, state.humidity_offset, state.pressure_offset,
                  (unsigned long)(millis() / 1000UL), state.last_ota_sha256, state.ota_error, OTA_SIGNATURE_REQUIRED ? 1u : 0u,
                 (unsigned)state.frame_fps, state.frame_render_us10 / 100.0f, state.frame_push_us10 / 100.0f,
                 (unsigned)state.frame_gap_ms, (unsigned)state.frame_stalls, (unsigned)state.music_fps,
                 state.gif_decode_us10 / 100.0f, (unsigned)state.gif_late, state.sensor_warmth, state.boot_log);
        if (for_cloud) state.frame_gap_ms = 0;
    }

    static void buildInboxJson(AppState& state, char* out, size_t max_len) {
        size_t pos = snprintf(out, max_len, "{\"unread\":%s,\"messages\":[", state.tg_unread ? "true" : "false");
        if (pos >= max_len) pos = max_len > 0 ? max_len - 1 : 0;
        for (uint8_t i = 0; i < state.inbox_count; i++) {
            if (pos + 8 >= max_len) break;
            char raw_s[sizeof(InboxMessage::sender)], raw_m[sizeof(InboxMessage::text)], tm[8];
            portENTER_CRITICAL(&state.mux);
            strncpy(raw_s, state.inbox[i].sender, sizeof(raw_s) - 1); raw_s[sizeof(raw_s) - 1] = '\0';
            strncpy(raw_m, state.inbox[i].text, sizeof(raw_m) - 1);   raw_m[sizeof(raw_m) - 1] = '\0';
            strncpy(tm, state.inbox[i].time_received, sizeof(tm) - 1); tm[sizeof(tm) - 1] = '\0';
            portEXIT_CRITICAL(&state.mux);

            char safe_s[sizeof(raw_s)], safe_m[sizeof(raw_m)];
            sanitizeJsonStr(raw_s, safe_s, sizeof(safe_s));
            sanitizeJsonStr(raw_m, safe_m, sizeof(safe_m));

            size_t avail = max_len - pos - 4;
            int w = snprintf(out + pos, avail,
                             "%s{\"sender\":\"%s\",\"text\":\"%s\",\"time\":\"%s\"}",
                             (i == 0) ? "" : ",", safe_s, safe_m, tm);
            if (w > 0 && (size_t)w < avail) pos += (size_t)w;
        }
        if (pos < max_len) snprintf(out + pos, max_len - pos, "]}");
    }
};
