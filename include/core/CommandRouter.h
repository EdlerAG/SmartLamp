#pragma once
#include <Arduino.h>
#include "core/AppState.h"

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
        char sub[32];
        snprintf(sub, sizeof(sub), "%s • %u%%", getLightModeName(state.light_mode), state.getLedBrightnessPercent());
        state.showHudToast(title, sub);
    }

    static void applyBrightnessPreset(AppState& state, uint8_t idx) {
        static constexpr uint8_t PCT_MAP[4] = {15, 35, 65, 100};
        state.auto_brt = false;
        state.manual_brt_idx = idx % 4;
        state.manual_brt_pct = PCT_MAP[state.manual_brt_idx];
        state.markSettingsDirty();
        state.showHudToast("🔆 Яскравість", getBrightnessPresetName(false, state.manual_brt_idx));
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
            "🎵 Spotify AmbiLight"
        };
        return names_ua[mode % TOTAL_LIGHT_MODES];
    }

    static const char* getBrightnessPresetName(bool auto_brt, uint8_t idx) {
        if (auto_brt) return "🤖 Авто (Фоторезистор)";
        static const char* const b_names[4] = {
            "🌙 15% (Нічник)",
            "☕ 35% (М'яко)",
            "✨ 65% (Комфорт)",
            "☀️ 100% (Максимум)"
        };
        return b_names[idx % 4];
    }

    static void setLightMode(AppState& state, uint8_t mode) {
        state.light_mode = mode % TOTAL_LIGHT_MODES;
        if (state.light_mode == MODE_LIGHT_OFF) {
            state.sleep_timer_active = false;
        }
        state.markSettingsDirty();
        showLightToast(state, "💡 Режим світла");
    }

    static void nextLightMode(AppState& state) {
        state.light_mode = (state.light_mode + 1) % TOTAL_LIGHT_MODES;
        state.markSettingsDirty();
        showLightToast(state, "💡 Режим світла");
    }

    static void togglePower(AppState& state) {
        if (state.light_mode == MODE_LIGHT_OFF) {
            state.light_mode = MODE_WARM_COZY;
            showLightToast(state, "💡 Світло увімкнено");
        } else {
            state.light_mode = MODE_LIGHT_OFF;
            state.sleep_timer_active = false;
            state.showHudToast("🌑 Світло вимкнено", "0%");
        }
        state.markSettingsDirty();
    }

    static void setScreenAngle(AppState& state, int16_t angle) {
        state.screen_angle = (angle % 360 + 360) % 360;
        state.ui_force_dirty = true;
        state.markSettingsDirty();
        char sub[32];
        snprintf(sub, sizeof(sub), "Орієнтація: %d°", state.screen_angle);
        state.showHudToast("🧭 Поворот екрана", sub);
    }

    static void setBrightnessPercent(AppState& state, uint8_t pct) {
        state.setBrightnessPercent(pct);
        char sub[32];
        snprintf(sub, sizeof(sub), "Рівень: %u%%", pct);
        state.showHudToast("🔆 Яскравість", sub);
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
        snprintf(sub, sizeof(sub), "Швидкість: %u%%", spd);
        state.showHudToast("⚡ Швидкість", sub);
    }

    static void setCustomRgbw(AppState& state, uint8_t r, uint8_t g, uint8_t b, uint8_t w) {
        state.setCustomRgbw(r, g, b, w);
        state.showHudToast("🎨 Колір RGBW", "Оновлено вручну");
    }

    static void setVolume(AppState& state, uint8_t vol) {
        state.setVolume(vol);
        char sub[32];
        snprintf(sub, sizeof(sub), "Рівень: %u%%", (vol * 100) / 21);
        state.showHudToast("🔊 Гучність", sub);
    }

    static void setMute(AppState& state, bool muted) {
        state.setMute(muted);
        if (muted) {
            state.showHudToast("🔇 Звук", "Вимкнено");
        } else {
            char sub[32];
            snprintf(sub, sizeof(sub), "Рівень: %u%%", (state.audio_volume * 100) / 21);
            state.showHudToast("🔊 Звук", sub);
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

    static void triggerReaction(AppState& state, NotifyLedType type, const char* sender = nullptr, const char* label = nullptr) {
        if (sender && label && label[0] != '\0') {
            state.setTelegramData(sender, label);
        }
        state.triggerLedNotification(type, true);
    }

    static void pushMessage(AppState& state, const char* sender, const char* text) {
        state.setTelegramData(sender, text);
        state.screen_mode = SCREEN_SMART_HUB;
        state.markSettingsDirty();
        state.triggerLedNotification(NOTIFY_CYAN_WAVE, false);
    }

    static void buildStatusJson(AppState& state, char* out, size_t max_len, bool consume_events = false) {
        char t_str[10];
        state.getTimeString(t_str, sizeof(t_str));

        bool ack_flag = false;
        uint8_t ping_val = 0;
        int8_t sp_act = 0;
        bool alarm_off_flag = false;

        portENTER_CRITICAL(&state.mux);
        if (state.oracle_online && state.oracle_manages_bot) {
            ack_flag = state.cmd_send_tg_ack;
            ping_val = state.cmd_send_meme_ping;
            if (consume_events) {
                state.cmd_send_tg_ack    = false;
                state.cmd_send_meme_ping = 0;
            }
        }
        sp_act = state.cmd_spotify_action;
        alarm_off_flag = state.alarm_dismissed;
        if (consume_events) {
            state.cmd_spotify_action = 0;
            state.alarm_dismissed = false;
        }
        portEXIT_CRITICAL(&state.mux);

        // Чесна передача тиску за прапорцем pressure_valid (не відкидаємо реальні 750.0 мм!)
        float send_p = state.pressure_valid ? state.pressure : 0.0f;

        snprintf(out, max_len,
                 "{\"fw\":\"%s\",\"t\":%.1f,\"h\":%.0f,\"p\":%.1f,\"p_diff\":%.1f,\"l\":%d,"
                 "\"m\":%d,\"m_name\":\"%s\","
                 "\"auto_b\":%s,\"b_idx\":%d,\"b_pct\":%d,"
                 "\"vol\":%u,\"muted\":%s,\"t_beep\":%s,\"t_prof\":%u,\"dnd\":%s,"
                 "\"pomo\":%s,\"pomo_rem\":%u,\"pomo_brk\":%s,\"pomo_dur\":%u,"
                 "\"sleep_m\":%u,\"media_m\":%u,\"scr\":%d,\"rssi\":%d,\"time\":\"%s\","
                 "\"unread\":%s,\"inbox_cnt\":%u,\"oracle\":%s,"
                 "\"sp_act\":%d,\"sp_playing\":%s,"
                 "\"heap\":%lu,\"psram_free\":%lu,"
                 "\"rst\":\"%s\","
                 "\"claim\":\"%s\","
                 "\"alarm_off\":%s,"
                 "\"ack\":%s,\"ping\":%u,"
                 "\"ota\":%u,\"ota_pct\":%u,\"ws_rec\":%u,\"scr_ang\":%d,\"sav_f\":%u,\"anm_f\":%u,"
                 "\"cpu_mhz\":%u,\"chip_t\":%.1f,"
                 "\"stk_net\":%lu,\"stk_cld\":%lu,\"stk_led\":%lu,"
                 "\"led_bot\":%u,\"led_bak\":%u,\"led_cnt\":%u,\"led_off\":%u,\"led_rev\":%s,\"led_ma\":%u,\"t_off\":%.1f,\"h_off\":%.0f,\"p_off\":%.0f,\"up\":%lu,\"ota_sha\":\"%s\"}",
                 Config::FW_VERSION,
                 state.temperature, state.humidity, send_p, state.pressure_diff, state.light_percent,
                 state.light_mode, getModeNameUa(state.light_mode),
                 state.auto_brt ? "true" : "false", state.manual_brt_idx, state.getLedBrightnessPercent(),
                 state.audio_volume, state.audio_muted ? "true" : "false", state.touch_beep_enabled ? "true" : "false", (unsigned int)state.touch_click_profile,
                 state.dnd_mode ? "true" : "false",
                 state.pomo_active ? "true" : "false", state.getPomoRemainingSeconds(),
                 state.pomo_is_break ? "true" : "false", (unsigned int)state.pomo_duration_min,
                 state.getSleepTimerRemainingMin(), state.getMediaRemainingMin(), state.screen_mode, (int)state.wifi_rssi, t_str,
                 state.tg_unread ? "true" : "false", state.inbox_count,
                 state.oracle_online ? "true" : "false",
                 (int)sp_act, state.spotify.playing ? "true" : "false",
                 (unsigned long)ESP.getFreeHeap(), (unsigned long)ESP.getFreePsram(),
                 state.reset_reason,
                 state.claim_secret,
                 alarm_off_flag ? "true" : "false",
                 ack_flag ? "true" : "false", ping_val,
                 state.ota_in_progress ? 1 : 0, (unsigned int)state.ota_progress.load(), (unsigned int)state.ws_reconnect_cnt,
                 (int)state.screen_angle, (unsigned int)state.saver_num_frames, (unsigned int)state.anim_frames_count,
                 (unsigned int)getCpuFrequencyMhz(), (float)state.chip_temp,
                 (unsigned long)state.stk_net, (unsigned long)state.stk_cloud, (unsigned long)state.stk_led,
                 (unsigned int)state.led_layout.bottom_count, (unsigned int)state.led_layout.back_count,
                 (unsigned int)state.led_layout.totalCount(), (unsigned int)state.led_layout.bottom_offset,
                 state.led_layout.reversed ? "true" : "false",
                 (unsigned int)(state.led_layout.max_current_ma_div10 * 10),
                  state.temp_offset, state.humidity_offset, state.pressure_offset,
                  (unsigned long)(millis() / 1000UL), state.last_ota_sha256);
    }

    static void buildInboxJson(AppState& state, char* out, size_t max_len) {
        size_t pos = snprintf(out, max_len, "{\"unread\":%s,\"messages\":[", state.tg_unread ? "true" : "false");
        if (pos >= max_len) pos = max_len > 0 ? max_len - 1 : 0;
        for (uint8_t i = 0; i < state.inbox_count; i++) {
            if (pos + 8 >= max_len) break;
            char raw_s[36], raw_m[128], tm[8];
            portENTER_CRITICAL(&state.mux);
            strncpy(raw_s, state.inbox[i].sender, sizeof(raw_s) - 1); raw_s[sizeof(raw_s) - 1] = '\0';
            strncpy(raw_m, state.inbox[i].text, sizeof(raw_m) - 1);   raw_m[sizeof(raw_m) - 1] = '\0';
            strncpy(tm, state.inbox[i].time_received, sizeof(tm) - 1); tm[sizeof(tm) - 1] = '\0';
            portEXIT_CRITICAL(&state.mux);

            char safe_s[36], safe_m[128];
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
