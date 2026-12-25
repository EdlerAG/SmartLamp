#pragma once
#include <Arduino.h>
#include <atomic>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include "Config.h"
#include "core/Types.h"
#include "utils/TextSanitizer.h"

struct LedLayoutConfig {
    uint16_t bottom_count         = Config::DEFAULT_BOTTOM_LEDS; // Зона 1: Дно (Underglow, за замовчуванням 36)
    uint16_t back_count           = Config::DEFAULT_BACK_LEDS;   // Зона 2: Задня стінка (Wall-Wash, за замовчуванням 24)
    uint8_t  bottom_offset        = 0;                           // Індекс центру передньої дуги під екраном
    bool     reversed             = false;                       // true = інверсія обходу стрічки
    uint8_t  max_current_ma_div10 = 200;                         // 200 => 2000 мА

    uint16_t active_led_count     = 60;
    uint8_t  start_offset         = 0;
    bool     reverse_dir          = false;

    uint16_t totalCount() const {
        uint16_t total = bottom_count + back_count;
        if (total == 0) total = 60;
        if (total > Config::MAX_LED_COUNT) total = Config::MAX_LED_COUNT;
        return total;
    }

    void syncLegacy() {
        active_led_count = totalCount();
        start_offset = bottom_offset;
        reverse_dir = reversed;
    }
};

struct AppState {
    portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;

    // Системні стани інтерфейсу (Рівень А)
    volatile SystemUiState sys_ui_state         = SystemUiState::SYS_BOOT_SPLASH;
    volatile uint32_t      boot_splash_start_ms = 0;
    std::atomic<bool>      onboarded{false};
    volatile OnboardingStep onboarding_step     = OnboardingStep::WIZ_STEP_WELCOME_SOUND;
    volatile uint32_t      onboarding_ready_ms  = 0;
    volatile uint32_t      diag_opened_ms       = 0;
    char                   claim_secret[16]     = "";
    char                   ap_password[9]       = "";     // пароль точки доступу лампи, новий при кожному запуску
    char                   portal_code[7]       = "";     // код для сторінки лампи в домашній мережі
    volatile uint32_t      portal_code_until_ms = 0;
    volatile uint8_t       setup_bitmask        = 0;
    char                   bot_name[36]         = "SmartLampEdlerAGBot";   // сервер надсилає справжнє ім'я

    // Кліматичні дані + тренд барометра + калібрувальні зміщення
    volatile float temperature     = 22.0f;
    volatile float humidity        = 50.0f;
    volatile float pressure        = 750.0f;
    volatile float pressure_diff   = 0.0f;
    volatile bool  sht_connected   = false;
    volatile bool  bmp_connected   = false;
    volatile bool  sensors_valid   = false;
    volatile bool  pressure_valid  = false;
    volatile float temp_offset     = -0.8f; // Базове зміщення для компенсації тепла ESP32+LCD всередині корпусу (-2.2°C)
    volatile float humidity_offset = 0.0f;  // Калібрувальне зміщення вологості (%)
    volatile float pressure_offset = 0.0f;  // Калібрувальне зміщення тиску (мм рт. ст.)
    volatile float outdoor_temp    = 999.0f; // Температура на вулиці (з метеосервісу сервера)
    char           outdoor_desc[64] = "";    // Опис погоди за вікном (наприклад, "Хмарно", "Ясно")
    volatile uint8_t climate_bg_style = 0;   // Стиль Вікна 1: 0 - Глибокий графіт, 1 - Жива аура

    float   pressure_hist[24]   = {0};
    uint8_t pressure_hist_count = 0;

    // Яскравість (LDR видалено — керування фіксованими рівнями або 1..100%)
    volatile int     light_percent   = 0;
    volatile bool    auto_brt        = false;
    volatile uint8_t manual_brt_idx  = 2;
    volatile uint8_t manual_brt_pct  = 65;
    volatile uint8_t current_led_brt = 65;
    volatile uint8_t current_lcd_brt = 220;

    // Швидкість анімацій та кастомний колір (1..100, RGBW)
    volatile uint8_t anim_speed      = 50;
    volatile uint8_t custom_r        = 255;
    volatile uint8_t custom_g        = 180;
    volatile uint8_t custom_b        = 80;
    volatile uint8_t custom_w        = 120;

    // Топологія стрічки та калібратор пікселів
    LedLayoutConfig   led_layout;
    volatile bool     led_layout_dirty     = false;
    volatile bool     climate_offsets_dirty = false;
    volatile int16_t  cal_pixel            = -1;
    volatile uint32_t cal_until_ms         = 0;

    // Stack High-Water Marks для RTOS-телеметрії
    volatile uint32_t stk_net   = 0;
    volatile uint32_t stk_cloud = 0;
    volatile uint32_t stk_led   = 0;
    volatile uint32_t stk_push  = 0;

    void triggerCalibratePixel(int16_t px, uint32_t duration_ms = 4000) {
        portENTER_CRITICAL(&mux);
        cal_pixel = px;
        cal_until_ms = millis() + duration_ms;
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    bool isCalActive(uint32_t now) const {
        return (cal_until_ms > 0 && (int32_t)(cal_until_ms - now) > 0);
    }

    // Тактильний хорологічний HUD-тост на GC9A01 (1.8 с з авто-пробудженням дисплея)
    volatile uint32_t hud_until_ms    = 0;
    char              hud_title[64]   = "";
    char              hud_subtitle[96] = "";

    void showHudToast(const char* title, const char* subtitle, uint32_t duration_ms = 1500) {
        char t[sizeof(hud_title)], s[sizeof(hud_subtitle)];
        TextSanitizer::sanitize(title ? title : "", t, sizeof(t));
        TextSanitizer::sanitize(subtitle ? subtitle : "", s, sizeof(s));
        portENTER_CRITICAL(&mux);
        memcpy(hud_title, t, sizeof(t));
        memcpy(hud_subtitle, s, sizeof(s));
        hud_until_ms = millis() + duration_ms;
        if (current_lcd_brt == 0) {
            current_lcd_brt = 120;
        }
        ui_force_dirty = true;
        portEXIT_CRITICAL(&mux);
        registerActivity();
    }

    bool isHudActive(uint32_t now) const {
        return (hud_until_ms > 0 && (int32_t)(hud_until_ms - now) > 0);
    }

    void setBrightnessPercent(uint8_t pct) {
        portENTER_CRITICAL(&mux);
        auto_brt = false;
        manual_brt_pct = constrain(pct, (uint8_t)1, (uint8_t)100);
        manual_brt_idx = (manual_brt_pct <= 20) ? 0 : (manual_brt_pct <= 45 ? 1 : (manual_brt_pct <= 75 ? 2 : 3));
        portEXIT_CRITICAL(&mux);
        markSettingsDirty();
    }

    void setAnimSpeed(uint8_t spd) {
        portENTER_CRITICAL(&mux);
        anim_speed = constrain(spd, (uint8_t)1, (uint8_t)100);
        portEXIT_CRITICAL(&mux);
        markSettingsDirty();
    }

    void setCustomRgbw(uint8_t r, uint8_t g, uint8_t b, uint8_t w) {
        portENTER_CRITICAL(&mux);
        custom_r = r;
        custom_g = g;
        custom_b = b;
        custom_w = w;
        light_mode = MODE_CUSTOM;
        portEXIT_CRITICAL(&mux);
        markSettingsDirty();
    }

    // Таймер сну
    volatile uint32_t sleep_timer_end_ms   = 0;
    volatile uint32_t sleep_timer_total_ms = 0;
    volatile bool     sleep_timer_active   = false;

    // Режими екрана (Рівень Б: 4 основні вікна) та підсвітки
    volatile uint8_t screen_mode          = SCREEN_CLIMATE;
    volatile uint8_t prev_screen_mode     = SCREEN_CLIMATE;
    volatile bool     slide_active         = false;
    volatile uint32_t slide_start_ms       = 0;
    volatile int8_t   slide_dir            = 1;  // +1: right/forward, -1: left/back
    static constexpr uint32_t SLIDE_DURATION_MS = 240;

    void triggerScreenSlide(uint8_t target_mode, int8_t dir) {
        if (target_mode == screen_mode && !slide_active) return;
        portENTER_CRITICAL(&mux);
        prev_screen_mode = screen_mode;
        screen_mode = target_mode;
        slide_dir = dir;
        slide_start_ms = millis();
        slide_active = true;
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    // --- НІЧНИЙ РЕЖИМ (Night Mode з теплим бурштиновим годинником) ---
    volatile bool night_mode_enabled = true; // Авто-режим за замовчуванням
    volatile bool night_mode_manual  = false; // Ручне примусове вмикання

    bool isNightModeActive() const {
        if (!night_mode_enabled) return false;
        if (night_mode_manual) return true;
        if (quiet_hours_active) return true;
        if (time_synced && time_str[0] >= '0' && time_str[0] <= '9') {
            int hr = (time_str[0] - '0') * 10 + (time_str[1] - '0');
            if (hr >= 23 || hr < 7) return true;
        }
        return false;
    }

    // Скільки минуло. Інше ядро могло щойно записати мить, пізнішу за наш now: це нуль, а не 49 діб
    static uint32_t ago(uint32_t now, uint32_t then) { const uint32_t d = now - then; return d > 0xFFFFF000UL ? 0 : d; }

    // Поки грає музика, на лампу дивляться: екран не тьмяніє, Wi-Fi не дрімає. Коротка тиша між піснями не рахується
    bool isMusicOn(uint32_t now) {
        if (spotify.playing && ago(now, spotify.last_sync_ms) < 60000UL) last_music_ms = now ? now : 1;
        return last_music_ms != 0 && ago(now, last_music_ms) < 25000UL;
    }

    // Давно не грає музика й ніхто не торкався лампи: радіо може дрімати, а звіти йти рідше
    static constexpr uint32_t CALM_AFTER_MS = 180000UL;
    bool isCalm(uint32_t now) {
        return !isMusicOn(now) && !isActiveWithin(now, CALM_AFTER_MS) && (last_music_ms == 0 || ago(now, last_music_ms) > CALM_AFTER_MS);
    }

    bool isNightHours() const {
        return isNightModeActive();
    }

    volatile uint8_t light_mode  = MODE_WARM_COZY;
    static constexpr uint8_t LIGHT_MODE_COUNT = TOTAL_LIGHT_MODES;
    volatile int16_t screen_angle = 0; // 0..359 градусів вільного повороту круглої матриці GC9A01

    // Активність користувача та мережі
    volatile uint32_t last_user_activity_ms = 0;
    volatile uint32_t last_net_activity_ms  = 0;
    volatile uint32_t last_music_ms         = 0;
    std::atomic<bool> ui_force_dirty{true};

    // --- МУЛЬТИКАДРОВИЙ ПРОГРАВАЧ ГІФОК ТА НАЛІПОК У PSRAM (v4.5) ---
    uint8_t*          psram_anim_buf        = nullptr; // Буфер під активні стріми (до 36 кадрів)
    uint8_t*          psram_saver_buf       = nullptr; // Окремий буфер під постійну заставку LittleFS
    uint8_t*          shared_canvas_buf     = nullptr;
    volatile uint8_t  anim_frames_count     = 0;
    volatile uint8_t  anim_fps              = 15;
    volatile uint32_t media_expire_ms       = 0;       // 0: постійно; >0: час завершення за таймером
    volatile bool     stop_media_requested  = false;
    volatile bool     canvas_loading        = false;

    // Постійна GIF-Заставка (Вікно 2)
    volatile uint32_t saver_crc             = 0;
    volatile uint8_t  saver_num_frames      = 0;
    volatile uint8_t  saver_fps             = 12;
    volatile size_t   saver_buf_size        = 0;
    volatile bool     saver_loaded          = false;
    volatile bool     saver_show_clock      = true;
    volatile uint8_t  saver_clock_mode      = 0;       // 0: Вгорі, 1: Знизу (напівпрозоре скло), 2: Full Art (лише арт)
    volatile bool     cmd_save_saver        = false;

    // Колір AmbiLight для синхронізації стрічки SK6812 з активною гіфкою або Spotify (Теплий графіт за замовчуванням)
    volatile uint8_t  ambi_r                = 54;
    volatile uint8_t  ambi_g                = 48;
    volatile uint8_t  ambi_b                = 44;
    volatile uint8_t  ambi2_r               = 38;
    volatile uint8_t  ambi2_g               = 34;
    volatile uint8_t  ambi2_b               = 32;
    volatile uint8_t  ambi3_r               = 78;
    volatile uint8_t  ambi3_g               = 66;
    volatile uint8_t  ambi3_b               = 54;
    volatile bool     ambi_active           = false;

    // --- АВТОНОМНА «ЧОРНА СКРИНЬКА» ТЕЛЕМЕТРІЇ ПРИ БЛЕКАУТАХ (v5.5) ---
    struct OfflineSample {
        uint32_t sample_millis;
        float    temp;
        float    hum;
        float    pres;
        uint8_t  light;
        uint8_t  mode;
    };
    OfflineSample     offline_buf[144];
    volatile uint8_t  offline_buf_count      = 0;
    volatile uint32_t last_offline_sample_ms = 0;

    void pushOfflineSample(float t, float h, float p, uint8_t l, uint8_t m) {
        portENTER_CRITICAL(&mux);
        if (offline_buf_count < 144) {
            offline_buf[offline_buf_count] = { millis(), t, h, p, l, m };
            offline_buf_count++;
        } else {
            for (int i = 1; i < 144; i++) {
                offline_buf[i - 1] = offline_buf[i];
            }
            offline_buf[143] = { millis(), t, h, p, l, m };
        }
        portEXIT_CRITICAL(&mux);
    }

    void clearOfflineSamples() {
        portENTER_CRITICAL(&mux);
        offline_buf_count = 0;
        portEXIT_CRITICAL(&mux);
    }

    uint8_t copyOfflineSamples(OfflineSample* dest, uint8_t max_count) {
        if (!dest || max_count == 0) return 0;
        portENTER_CRITICAL(&mux);
        uint8_t count = (offline_buf_count < max_count) ? offline_buf_count : max_count;
        for (uint8_t i = 0; i < count; i++) {
            dest[i] = offline_buf[i];
        }
        portEXIT_CRITICAL(&mux);
        return count;
    }

    void dropOfflineSamples(uint8_t count) {
        portENTER_CRITICAL(&mux);
        if (count >= offline_buf_count) {
            offline_buf_count = 0;
        } else {
            for (int i = count; i < offline_buf_count; i++) {
                offline_buf[i - count] = offline_buf[i];
            }
            offline_buf_count -= count;
        }
        portEXIT_CRITICAL(&mux);
    }

    // --- SPOTIFY VINYL HUB (v4.5) ---
    SpotifyTrackInfo  spotify;
    volatile int8_t   cmd_spotify_action    = 0; // 0: none, 1: next, 2: prev, 3: play_pause
    volatile bool     sp_linked             = false; // Офіційний Spotify акаунт прив'язано до сервера
    volatile bool     tonearm_moving        = false;
    volatile bool     deck_still            = false; // пауза, і на екрані музики вже нічого не рухається
    volatile uint8_t  spotify_view          = 0;    // 0: платівка, 1: обкладинка на весь екран

    // Зміна пісні (ui/SongSwitch.h): нова чекає тут, доки не прийде її обкладинка
    SpotifyTrackInfo  song_in;                      // нова пісня від сервера
    uint32_t          song_in_ms            = 0;    // коли про неї дізналися; 0: нової немає
    SpotifyTrackInfo  song_next;                    // наступна в черзі
    volatile bool     song_skip             = false;// натиснули «Далі»
    char              song_left[36]         = "";   // з якої пісні пішли самі, не чекаючи сервера
    uint32_t          song_left_ms          = 0;
    uint32_t          song_shown_ms         = 0;
    char              song_art_wanted[36]   = "";   // чию обкладинку завантажити
    char              song_art_missing[36]  = "";   // чиєї обкладинки сервер не має
    uint32_t          song_art_missing_ms   = 0;

    bool isSongArtMissing(const char* id, uint32_t now) const {
        return song_art_missing[0] && strcmp(id, song_art_missing) == 0 && now - song_art_missing_ms < 15000UL;
    }

    void markSongArtMissing(const char* id, uint32_t now) {
        portENTER_CRITICAL(&mux);
        strncpy(song_art_missing, id, sizeof(song_art_missing) - 1);
        song_art_missing_ms = now;
        portEXIT_CRITICAL(&mux);
    }

    void skipSong(uint32_t now) {
        portENTER_CRITICAL(&mux);
        cmd_spotify_action = 1;
        spotify.triggerOptimisticNext(now);
        song_skip = true;
        portEXIT_CRITICAL(&mux);
    }

    void previousSong() {
        portENTER_CRITICAL(&mux);
        cmd_spotify_action = 2;
        song_left[0] = '\0';                        // сервер має право повернути пісню, з якої ми щойно пішли
        portEXIT_CRITICAL(&mux);
    }

    volatile uint16_t frame_render_us10     = 0;    // скільки триває малювання кадру, десятки мкс
    volatile uint16_t frame_push_us10       = 0;    // передача кадру на дисплей, десятки мкс
    volatile uint8_t  frame_fps             = 0;
    volatile uint16_t frame_gap_ms          = 0;    // найдовша пауза між кадрами від попереднього звіту
    volatile uint16_t frame_stalls          = 0;    // скільки разів передача кадру не встигла й кадр пропущено
    volatile uint32_t frame_ms              = 0;    // розклад кадру, за яким крутиться платівка; 0: розкладу немає
    char              boot_log[17]          = "";   // останні запуски, див. BootJournal
    volatile uint8_t  music_fps             = 30;   // кадрів за секунду, поки крутиться платівка: 30, 45 або 60
    static uint8_t musicFps(int v) { return v >= 60 ? 60 : (v >= 45 ? 45 : 30); }

    void copySpotify(SpotifyTrackInfo& dest) const {
        portENTER_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
        dest = spotify;
        portEXIT_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
    }

    void toggleSpotifyPlayPause(uint32_t now) {
        portENTER_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
        bool next_p = !spotify.playing;
        if (!next_p) {
            // Ставимо на паузу: акуратно фіксуємо поточний час прогресу в last_server_progress_ms
            if (spotify.last_sync_millis > 0) {
                uint32_t elapsed = (now >= spotify.last_sync_millis) ? (now - spotify.last_sync_millis) : 0;
                uint32_t est = spotify.last_server_progress_ms + elapsed;
                if (spotify.duration_ms > 0 && est > spotify.duration_ms) {
                    est = spotify.duration_ms;
                }
                spotify.last_server_progress_ms = est;
                spotify.progress_ms = est;
            }
        } else {
            // Знімаємо з паузи: скидаємо опорний момент часу на поточний
            spotify.last_sync_millis = now;
        }
        spotify.playing = next_p;
        spotify.optimistic_play_pause_until_ms = now + 3000;
        cmd_spotify_action = next_p ? 3 : 4; // 3 = Play, 4 = Pause
        portEXIT_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
        ui_force_dirty = true;
    }

    uint32_t getLocalSpotifyProgressMs() const {
        portENTER_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
        if (!spotify.playing) {
            uint32_t p = spotify.last_server_progress_ms > 0 ? spotify.last_server_progress_ms : spotify.progress_ms;
            portEXIT_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
            return p;
        }
        if (spotify.last_sync_millis == 0) {
            uint32_t p = spotify.progress_ms;
            portEXIT_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
            return p;
        }
        uint32_t elapsed = (uint32_t)(millis() - spotify.last_sync_millis);
        uint32_t est = spotify.last_server_progress_ms + elapsed;
        uint32_t dur = spotify.duration_ms;
        portEXIT_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
        if (dur > 0 && est > dur) {
            return dur;
        }
        return est;
    }

    // --- ЗВУКОВА ПІДСИСТЕМА I2S ТА МУТЕ-КОНТРОЛЬ (v4.5) ---
    volatile uint8_t  audio_volume             = Config::DEFAULT_VOLUME; // 0..21
    std::atomic<bool> audio_muted{false};       // Повне відключення звуку (100% тиша)
    std::atomic<bool> touch_beep_enabled{true}; // Тактильні кліки сенсорних кнопок
    volatile uint8_t  touch_click_profile      = 0;     // 0: Apple Tock, 1: Wood Tap, 2: Soft Pop
    std::atomic<bool> audio_settings_dirty{false};
    volatile uint32_t audio_settings_change_ms = 0;
    std::atomic<bool> dnd_mode{false};          // Режим "Не турбувати" (DND)

    // --- ОСОБИСТИЙ КАЛЕНДАР НАСТІ ТА ТИХІ ГОДИНИ (v5.0) ---
    char              cal_summary[96]       = "";
    char              cal_time[20]          = "";   // «18:30» або «весь день»
    volatile bool     cal_is_soon           = false;
    volatile bool     cal_active            = false;
    std::atomic<bool> quiet_hours_active{false};

    // --- ТАЙМЕР ---
    static constexpr uint8_t TIMER_MAX_MIN = 180;
    volatile bool     timer_active        = false;
    volatile bool     timer_paused        = false;
    volatile bool     timer_done          = false;   // час вийшов, на екрані чекає «Готово»
    volatile uint8_t  timer_min           = 25;      // обрана тривалість
    volatile uint32_t timer_total_ms      = 0;       // повне коло на екрані
    volatile uint32_t timer_end_ms        = 0;       // коли задзвонить; після дзвінка: коли задзвонив
    volatile uint32_t timer_left_ms       = 0;       // скільки лишилось на паузі
    volatile uint32_t timer_paused_at_ms  = 0;

    // --- РАНКОВИЙ БУДИЛЬНИК (v5.3 - v5.4) ---
    volatile bool     alarm_active          = false;
    volatile bool     alarm_dismissed       = false;
    volatile uint32_t alarm_active_until_ms = 0;

    // --- ПРИВІТАННЯ З ДНЕМ НАРОДЖЕННЯ (v5.1) ---
    volatile bool     birthday_greeted          = false;
    char              birthday_name[40]         = "";     // кого вітаємо, кличний відмінок
    volatile bool     birthday_celebrate_active = false;
    volatile uint32_t birthday_celebrate_end_ms = 0;

    // Процедурні тригери синтезатора (lock-free між ядрами)
    std::atomic<bool>    trig_boot_chord{false};
    std::atomic<bool>    trig_notify_bell{false};
    std::atomic<bool> trig_birthday_fanfare{false};

    // Відкладене збереження в NVS
    std::atomic<bool> settings_dirty{false};
    volatile uint32_t settings_change_ms = 0;
    std::atomic<bool> cloud_config_dirty{false};
    std::atomic<bool> cmd_mark_onboarded{false};

    // Стан сенсорних кнопок
    volatile bool btn_l_pressed = false;
    volatile bool btn_t_pressed = false;
    volatile bool btn_r_pressed = false;

    // Мережа, TLS-захист та Oracle Cloud (std::atomic для між'ядерної безпеки Core 0 <-> Core 1)
    std::atomic<bool>     wifi_connected{false};
    std::atomic<bool>     ap_mode_active{false};
    volatile uint8_t      ap_clients          = 0;
    std::atomic<WifiJoin> wifi_join{WifiJoin::NONE};
    volatile uint32_t     wifi_joined_ms      = 0;      // коли з'явився Wi-Fi: від цього рахуємо, чи не мовчить сервер
    volatile bool         wifi_sleeping       = false;
    volatile int8_t       wifi_rssi           = -60;
    std::atomic<bool>     cmd_start_ap{false};
    std::atomic<bool>     cmd_connect_wifi{false};
    std::atomic<bool>     cmd_reboot{false};
    std::atomic<bool>     cmd_rollback{false};
    std::atomic<bool>     cmd_factory_reset{false};
    std::atomic<bool>     cmd_reload_cloud_ws{false};
    std::atomic<bool>     cmd_clear_cache{false};
    std::atomic<bool>     has_saved_wifi{false};
    std::atomic<bool>     time_synced{false};
    volatile float        chip_temp           = 0.0f;
    volatile bool         had_blackout_drop   = false;
    std::atomic<bool>     tls_in_flight{false};
    std::atomic<bool>     oracle_online{false};
    std::atomic<bool>     oracle_manages_bot{false};
    std::atomic<bool>     has_more_cloud_cmds{false};
    std::atomic<bool>     audio_playing{false};
    char                  reset_reason[16]    = "UNKNOWN";
    volatile uint32_t     last_cloud_sync_ms  = 0;
    volatile uint32_t     last_screen_switch_ms = 0;
    std::atomic<uint16_t> cloud_sync_ok_cnt{0};
    std::atomic<uint16_t> cloud_sync_err_cnt{0};
    std::atomic<uint16_t> ws_reconnect_cnt{0};

    char wifi_ssid[33]  = "Підключення...";
    char ip_address[20] = "0.0.0.0";
    char time_str[10]   = "--:--";
    char date_str[16]   = "---";

    // Черги URL для OTA, Аудіо (I2S) та Анімацій (.mbx / .rgb565)
    std::atomic<bool>    ota_in_progress{false};
    std::atomic<uint8_t> ota_progress{0};

    // Touch Ripple & WiFi Combo states (v5.6)
    volatile int16_t  touch_ripple_angle = -999; // -90 (Left), 0 (Top), +90 (Right)
    volatile uint32_t touch_ripple_ms    = 0;
    volatile float    combo_wifi_prog    = 0.0f; // 0.0f .. 1.0f прогрес комбо Wi-Fi скидання

    void triggerTouchRipple(int16_t angle) {
        touch_ripple_angle = angle;
        touch_ripple_ms = millis();
    }

    char pending_ota_url[256]        = "";
    char ota_error[72]               = "";    // чому останнє оновлення відхилено
    char pending_ota_sha256[65]      = "";
    char last_ota_sha256[65]         = "";
    char pending_audio_url[256]      = "";
    char pending_media_url[256]      = "";
    char pending_media_name[32]      = "";
    char pending_media_crc[16]       = "";
    volatile bool pending_media_is_saver = false;

    // Telegram, Oracle Cloud та Історія повідомлень (Inbox на 5 повідомлень)
    char oracle_url[128] = "";
    char oracle_key[64]  = "";

    static constexpr uint8_t INBOX_CAPACITY = 5;
    InboxMessage inbox[INBOX_CAPACITY];
    volatile uint8_t inbox_count    = 1;
    volatile uint8_t inbox_view_idx = 0;

    volatile bool    tg_unread              = false;
    volatile uint8_t led_notify_type        = NOTIFY_NONE;
    volatile bool    cmd_send_tg_ack        = false;
    volatile bool    cmd_send_power_restore = false;

    QueueHandle_t eventQueue = nullptr;

    void initQueue() {
        eventQueue = xQueueCreate(16, sizeof(AppEvent));
        uint32_t now = millis();
        last_user_activity_ms = now;
        last_net_activity_ms  = now;
        boot_splash_start_ms  = now;

        // Виділяємо буфери у 8 MB PSRAM з урахуванням заголовка MbxHeader
        if (psramFound()) {
            psram_anim_buf  = (uint8_t*)ps_malloc(sizeof(MbxHeader) + Config::MBX_MAX_FRAMES * Config::FRAME_BYTES_RGB565);
            psram_saver_buf = (uint8_t*)ps_malloc(sizeof(MbxHeader) + 18 * Config::FRAME_BYTES_RGB565); // До 18 кадрів постійної заставки (~2.0 MB)
        }

        strncpy(oracle_url, Config::ORACLE_SERVER_URL, sizeof(oracle_url) - 1);
        strncpy(oracle_key, Config::ORACLE_API_KEY, sizeof(oracle_key) - 1);

        inbox_count = 0;
        inbox[0].sender[0] = '\0';
        inbox[0].text[0] = '\0';
        inbox[0].time_received[0] = '\0';
        for (int i = 0; i < 24; i++) pressure_hist[i] = 750.0f;
    }

    void registerActivity() {
        last_user_activity_ms = millis();
        ui_force_dirty = true;
    }

    // Чи торкалися лампи за останні ms
    bool isActiveWithin(uint32_t now, uint32_t ms) const { return ago(now, last_user_activity_ms) <= ms; }

    void registerNetActivity() {
        last_net_activity_ms = millis();
    }

    bool isAlarmActive(uint32_t now) {
        if (!alarm_active) return false;
        if (alarm_active_until_ms > 0 && (int32_t)(now - alarm_active_until_ms) >= 0) {
            portENTER_CRITICAL(&mux);
            alarm_active = false;
            alarm_active_until_ms = 0;
            portEXIT_CRITICAL(&mux);
            return false;
        }
        return true;
    }

    bool isCustomFrameActive(uint32_t now) const {
        if (canvas_loading || anim_frames_count == 0 || stop_media_requested) return false;
        // Якщо встановлено таймер показу медіа — перевіряємо його закінчення
        if (media_expire_ms > 0 && (int32_t)(now - media_expire_ms) >= 0) return false;
        return true;
    }

    void activateCustomAnimation(uint8_t frames, uint8_t fps, uint8_t r, uint8_t g, uint8_t b, uint32_t duration_ms = 0) {
        portENTER_CRITICAL(&mux);
        anim_frames_count     = constrain(frames, (uint8_t)1, Config::MBX_MAX_FRAMES);
        anim_fps              = constrain(fps, (uint8_t)4, (uint8_t)30);
        ambi_r                = r;
        ambi_g                = g;
        ambi_b                = b;
        ambi_active           = true;
        stop_media_requested  = false;
        media_expire_ms       = (duration_ms > 0) ? (millis() + duration_ms) : 0;
        canvas_loading        = false;
        portEXIT_CRITICAL(&mux);
        led_notify_type = NOTIFY_AMBILIGHT;
        registerActivity();
    }

    void stopActiveMedia() {
        portENTER_CRITICAL(&mux);
        anim_frames_count    = 0;
        media_expire_ms      = 0;
        stop_media_requested = true;
        ambi_active          = false;
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    void setMediaTimer(uint16_t minutes) {
        portENTER_CRITICAL(&mux);
        media_expire_ms = (minutes == 0) ? 0 : (millis() + ((uint32_t)minutes * 60000UL));
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    void setVolume(uint8_t vol) {
        portENTER_CRITICAL(&mux);
        audio_volume = constrain(vol, (uint8_t)0, (uint8_t)21);
        audio_muted = (audio_volume == 0);   // повзунок угору завжди вмикає звук
        audio_settings_dirty = true;
        audio_settings_change_ms = millis();
        portEXIT_CRITICAL(&mux);
        registerActivity();
    }

    void setMute(bool muted) {
        portENTER_CRITICAL(&mux);
        audio_muted = muted;
        audio_settings_dirty = true;
        audio_settings_change_ms = millis();
        portEXIT_CRITICAL(&mux);
        registerActivity();
    }

    void setTouchBeep(bool enabled) {
        portENTER_CRITICAL(&mux);
        touch_beep_enabled = enabled;
        audio_settings_dirty = true;
        audio_settings_change_ms = millis();
        portEXIT_CRITICAL(&mux);
        registerActivity();
    }

    void setTouchClickProfile(uint8_t prof) {
        portENTER_CRITICAL(&mux);
        touch_click_profile = (prof > 2) ? 0 : prof;
        audio_settings_dirty = true;
        audio_settings_change_ms = millis();
        portEXIT_CRITICAL(&mux);
        registerActivity();
    }

    void cycleTouchClickProfile() {
        uint8_t next_prof = (touch_click_profile + 1) % 3;
        setTouchClickProfile(next_prof);
    }

    void setQuietHours(bool active) {
        if (quiet_hours_active != active) {
            quiet_hours_active = active;
            dnd_mode = active;
            ui_force_dirty = true;
        }
    }

    // true: подія щойно стала близькою. Сервер повторює її з кожною відповіддю, тож сигнал і перемальовування лише на зміну
    bool setCalendarEvent(const char* summary, const char* time_val, bool is_soon) {
        char clean[sizeof(cal_summary)];
        TextSanitizer::sanitize(summary ? summary : "", clean, sizeof(clean));
        portENTER_CRITICAL(&mux);
        const bool same = cal_active && !strcmp(cal_summary, clean) && (!time_val || !strncmp(cal_time, time_val, sizeof(cal_time) - 1));
        const bool was_soon = same && cal_is_soon;
        memcpy(cal_summary, clean, sizeof(clean));
        if (time_val) {
            strncpy(cal_time, time_val, sizeof(cal_time) - 1);
            cal_time[sizeof(cal_time) - 1] = '\0';
        }
        cal_is_soon = is_soon;
        cal_active = (cal_summary[0] != '\0');
        const bool active = cal_active;
        portEXIT_CRITICAL(&mux);
        if (!same || was_soon != is_soon) ui_force_dirty = true;
        return active && is_soon && !was_soon;
    }

    void clearCalendarEvent() {
        if (cal_active) {
            portENTER_CRITICAL(&mux);
            cal_summary[0] = '\0';
            cal_time[0] = '\0';
            cal_is_soon = false;
            cal_active = false;
            portEXIT_CRITICAL(&mux);
            ui_force_dirty = true;
        }
    }

    void timerStart(uint8_t minutes) {
        portENTER_CRITICAL(&mux);
        timer_min      = constrain(minutes, (uint8_t)1, TIMER_MAX_MIN);
        timer_total_ms = (uint32_t)timer_min * 60000UL;
        timer_end_ms   = millis() + timer_total_ms;
        timer_active   = true;
        timer_paused   = false;
        timer_done     = false;
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    void timerStop() {
        portENTER_CRITICAL(&mux);
        timer_active = timer_paused = timer_done = false;
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    void timerStartPause() {
        if (!timer_active) {
            timerStart(timer_min);
            return;
        }
        portENTER_CRITICAL(&mux);
        const uint32_t now = millis();
        if (timer_paused) {
            timer_end_ms = now + timer_left_ms;
        } else {
            timer_left_ms = (uint32_t)max((int32_t)0, (int32_t)(timer_end_ms - now));
            timer_paused_at_ms = now;
        }
        timer_paused = !timer_paused;
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    // До запуску змінює тривалість кроком 5 хвилин, під час відліку додає чи забирає хвилину
    void timerAdjust(int8_t dir) {
        portENTER_CRITICAL(&mux);
        if (!timer_active) {
            timer_min = (uint8_t)constrain((int)timer_min / 5 * 5 + dir * 5, 5, (int)TIMER_MAX_MIN);
        } else {
            const uint32_t now = millis();
            int32_t left = timer_paused ? (int32_t)timer_left_ms : (int32_t)(timer_end_ms - now);
            left = constrain(left + (int32_t)dir * 60000L, 30000L, (int32_t)TIMER_MAX_MIN * 60000L);
            timer_total_ms = max((uint32_t)timer_total_ms, (uint32_t)left);
            if (timer_paused) timer_left_ms = (uint32_t)left;
            else              timer_end_ms = now + (uint32_t)left;
        }
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    uint32_t timerLeftMs() const {
        if (!timer_active) return 0;
        const int32_t left = timer_paused ? (int32_t)timer_left_ms : (int32_t)(timer_end_ms - millis());
        return left > 0 ? (uint32_t)left : 0;
    }
    uint16_t timerLeftSeconds() const { return (uint16_t)((timerLeftMs() + 999) / 1000); }

    void updateTimer(uint32_t now) {
        if (timer_active && timer_paused && now - timer_paused_at_ms >= 3600000UL) timerStop();      // забута пауза
        if (timer_active && !timer_paused && (int32_t)(now - timer_end_ms) >= 0) {
            portENTER_CRITICAL(&mux);
            timer_active = false;
            timer_done   = true;
            portEXIT_CRITICAL(&mux);
            screen_mode      = SCREEN_TIMER;      // видно й тоді, коли на лампі був інший екран
            trig_notify_bell = true;
            triggerLedNotification(NOTIFY_CYAN_WAVE);
            ui_force_dirty = true;
            registerActivity();
        } else if (timer_done && now - timer_end_ms >= 300000UL) {
            timer_done = false;
            if (screen_mode == SCREEN_TIMER) screen_mode = SCREEN_CLIMATE;
            ui_force_dirty = true;
        }
    }

    void triggerBirthdayCelebration(uint32_t duration_ms = 20000) {
        portENTER_CRITICAL(&mux);
        birthday_celebrate_active = true;
        birthday_celebrate_end_ms = millis() + duration_ms;
        sys_ui_state = SystemUiState::SYS_BIRTHDAY_CELEBRATE;
        birthday_greeted = true;
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
        registerActivity();
    }

    void triggerLedNotification(NotifyLedType type) {
        led_notify_type = type;
        registerActivity();
    }

    uint8_t getLedBrightnessPercent() const {
        if (light_mode == MODE_LIGHT_OFF) return 0;
        int pct = ((int)current_led_brt * 100) / Config::MAX_SAFE_BRT;
        return (uint8_t)constrain(pct, 1, 100);
    }

    uint16_t getSleepTimerRemainingMin() const {
        if (!sleep_timer_active) return 0;
        int32_t rem = (int32_t)(sleep_timer_end_ms - millis());
        if (rem <= 0) return 0;
        return (uint16_t)((rem + 59999) / 60000);
    }

    uint16_t getMediaRemainingMin() const {
        if (media_expire_ms == 0 || anim_frames_count == 0) return 0;
        int32_t rem = (int32_t)(media_expire_ms - millis());
        if (rem <= 0) return 0;
        return (uint16_t)((rem + 59999) / 60000);
    }

    void addPressureSample(float p) {
        portENTER_CRITICAL(&mux);
        if (pressure_hist_count == 0) {
            for (int i = 0; i < 24; i++) pressure_hist[i] = p;
            pressure_hist_count = 1;
        } else {
            for (int i = 0; i < 23; i++) pressure_hist[i] = pressure_hist[i + 1];
            pressure_hist[23] = p;
            if (pressure_hist_count < 24) pressure_hist_count++;
        }
        pressure_diff = p - pressure_hist[0];
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
    }

    void getPressureHistory(float* out24, uint8_t& count_out, float& diff_out) {
        portENTER_CRITICAL(&mux);
        count_out = pressure_hist_count;
        diff_out  = pressure_diff;
        for (int i = 0; i < 24; i++) out24[i] = pressure_hist[i];
        portEXIT_CRITICAL(&mux);
    }

    void sendEvent(EventType type) {
        if (eventQueue) {
            AppEvent ev{type};
            xQueueSend(eventQueue, &ev, 0);
            registerActivity();
        }
    }

    void markSettingsDirty() {
        settings_dirty = true;
        settings_change_ms = millis();
        registerActivity();
    }

    void setTimeStrings(const char* t_in, const char* d_in) {
        bool minute_changed = false;
        portENTER_CRITICAL(&mux);
        if (strncmp(time_str, t_in, sizeof(time_str) - 1) != 0) {
            strncpy(time_str, t_in, sizeof(time_str) - 1);
            time_str[sizeof(time_str) - 1] = '\0';
            minute_changed = true;
        }
        strncpy(date_str, d_in, sizeof(date_str) - 1);
        date_str[sizeof(date_str) - 1] = '\0';
        time_synced = true;
        portEXIT_CRITICAL(&mux);
        if (minute_changed) ui_force_dirty = true;
    }

    void getTimeString(char* t_out, size_t t_len) {
        portENTER_CRITICAL(&mux);
        strncpy(t_out, time_str, t_len - 1);
        t_out[t_len - 1] = '\0';
        portEXIT_CRITICAL(&mux);
    }

    void setPendingOtaUrl(const char* url, const char* sha256 = "") {
        portENTER_CRITICAL(&mux);
        strncpy(pending_ota_url, url ? url : "", sizeof(pending_ota_url) - 1);
        pending_ota_url[sizeof(pending_ota_url) - 1] = '\0';
        strncpy(pending_ota_sha256, sha256 ? sha256 : "", sizeof(pending_ota_sha256) - 1);
        pending_ota_sha256[sizeof(pending_ota_sha256) - 1] = '\0';
        portEXIT_CRITICAL(&mux);
    }

    bool popPendingOtaUrl(char* url_out, size_t max_len, char* sha_out = nullptr, size_t sha_len = 0) {
        bool has = false;
        portENTER_CRITICAL(&mux);
        if (strlen(pending_ota_url) > 10) {
            strncpy(url_out, pending_ota_url, max_len - 1);
            url_out[max_len - 1] = '\0';
            if (sha_out && sha_len > 0) {
                strncpy(sha_out, pending_ota_sha256, sha_len - 1);
                sha_out[sha_len - 1] = '\0';
            }
            pending_ota_url[0] = '\0';
            pending_ota_sha256[0] = '\0';
            has = true;
        }
        portEXIT_CRITICAL(&mux);
        return has;
    }

    void setPendingAudioUrl(const char* url) {
        portENTER_CRITICAL(&mux);
        strncpy(pending_audio_url, url, sizeof(pending_audio_url) - 1);
        pending_audio_url[sizeof(pending_audio_url) - 1] = '\0';
        portEXIT_CRITICAL(&mux);
        registerNetActivity();
    }

    bool popPendingAudioUrl(char* url_out, size_t max_len) {
        bool has = false;
        portENTER_CRITICAL(&mux);
        if (strlen(pending_audio_url) > 8) {
            strncpy(url_out, pending_audio_url, max_len - 1);
            url_out[max_len - 1] = '\0';
            pending_audio_url[0] = '\0';
            has = true;
        }
        portEXIT_CRITICAL(&mux);
        return has;
    }

    void setPendingMedia(const char* url, const char* name = "", const char* crc = "", bool is_saver = false) {
        portENTER_CRITICAL(&mux);
        strncpy(pending_media_url, url, sizeof(pending_media_url) - 1);
        pending_media_url[sizeof(pending_media_url) - 1] = '\0';
        strncpy(pending_media_name, name ? name : "", sizeof(pending_media_name) - 1);
        pending_media_name[sizeof(pending_media_name) - 1] = '\0';
        strncpy(pending_media_crc, crc ? crc : "", sizeof(pending_media_crc) - 1);
        pending_media_crc[sizeof(pending_media_crc) - 1] = '\0';
        pending_media_is_saver = is_saver;
        portEXIT_CRITICAL(&mux);
        registerNetActivity();
    }

    bool popPendingMedia(char* url_out, size_t u_len, char* name_out, size_t n_len, char* crc_out, size_t c_len, bool& is_saver_out) {
        bool has = false;
        portENTER_CRITICAL(&mux);
        if (strlen(pending_media_url) > 8) {
            strncpy(url_out, pending_media_url, u_len - 1); url_out[u_len - 1] = '\0';
            strncpy(name_out, pending_media_name, n_len - 1); name_out[n_len - 1] = '\0';
            strncpy(crc_out, pending_media_crc, c_len - 1); crc_out[c_len - 1] = '\0';
            is_saver_out = pending_media_is_saver;
            pending_media_url[0] = '\0';
            has = true;
        }
        portEXIT_CRITICAL(&mux);
        return has;
    }

    bool hasPendingMedia() const { return pending_media_url[0] != '\0'; }
    bool hasPendingOta() const { return pending_ota_url[0] != '\0'; }
    bool hasPendingAudio() const { return pending_audio_url[0] != '\0'; }

    void setNetworkInfo(const char* ssid, const char* ip) {
        portENTER_CRITICAL(&mux);
        strncpy(wifi_ssid, ssid, sizeof(wifi_ssid) - 1);
        wifi_ssid[sizeof(wifi_ssid) - 1] = '\0';
        strncpy(ip_address, ip, sizeof(ip_address) - 1);
        ip_address[sizeof(ip_address) - 1] = '\0';
        portEXIT_CRITICAL(&mux);
        ui_force_dirty = true;
    }

    void getNetworkInfo(char* ssid_out, size_t ssid_len, char* ip_out, size_t ip_len) {
        portENTER_CRITICAL(&mux);
        strncpy(ssid_out, wifi_ssid, ssid_len - 1);
        ssid_out[ssid_len - 1] = '\0';
        strncpy(ip_out, ip_address, ip_len - 1);
        ip_out[ip_len - 1] = '\0';
        portEXIT_CRITICAL(&mux);
    }

    void setOracleConfig(const char* url, const char* key) {
        portENTER_CRITICAL(&mux);
        if (url && strlen(url) > 0) {
            strncpy(oracle_url, url, sizeof(oracle_url) - 1);
            oracle_url[sizeof(oracle_url) - 1] = '\0';
        }
        if (key && strlen(key) > 0) {
            strncpy(oracle_key, key, sizeof(oracle_key) - 1);
            oracle_key[sizeof(oracle_key) - 1] = '\0';
        }
        portEXIT_CRITICAL(&mux);
    }

    void getOracleConfig(char* url_out, size_t u_len, char* key_out, size_t k_len) const {
        portENTER_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
        if (url_out && u_len > 0) {
            strncpy(url_out, oracle_url, u_len - 1);
            url_out[u_len - 1] = '\0';
        }
        if (key_out && k_len > 0) {
            strncpy(key_out, oracle_key, k_len - 1);
            key_out[k_len - 1] = '\0';
        }
        portEXIT_CRITICAL(const_cast<portMUX_TYPE*>(&mux));
    }

    void setTelegramData(const char* sender, const char* msg) {
        char clean_s[sizeof(inbox[0].sender)], clean_m[sizeof(inbox[0].text)];
        TextSanitizer::sanitize(sender ? sender : "", clean_s, sizeof(clean_s));
        TextSanitizer::sanitize(msg ? msg : "", clean_m, sizeof(clean_m));
        if (clean_m[0] == '\0') strncpy(clean_m, "Надсилає тобі емодзі", sizeof(clean_m));  // у тексті були лише знаки, яких немає у шрифті

        portENTER_CRITICAL(&mux);
        for (int i = INBOX_CAPACITY - 1; i > 0; i--) {
            inbox[i] = inbox[i - 1];
        }
        memcpy(inbox[0].sender, clean_s, sizeof(clean_s));
        memcpy(inbox[0].text, clean_m, sizeof(clean_m));
        strncpy(inbox[0].time_received, time_str, sizeof(inbox[0].time_received) - 1);
        inbox[0].time_received[sizeof(inbox[0].time_received) - 1] = '\0';

        if (inbox_count < INBOX_CAPACITY) inbox_count++;
        inbox_view_idx = 0;
        tg_unread = true;
        portEXIT_CRITICAL(&mux);
        registerActivity();
    }

    void getTelegramData(char* sender_out, size_t s_len, char* msg_out, size_t m_len, char* time_out = nullptr, size_t t_len = 0) {
        portENTER_CRITICAL(&mux);
        uint8_t idx = (inbox_view_idx < inbox_count) ? inbox_view_idx : 0;
        strncpy(sender_out, inbox[idx].sender, s_len - 1);
        sender_out[s_len - 1] = '\0';
        strncpy(msg_out, inbox[idx].text, m_len - 1);
        msg_out[m_len - 1] = '\0';
        if (time_out && t_len > 0) {
            strncpy(time_out, inbox[idx].time_received, t_len - 1);
            time_out[t_len - 1] = '\0';
        }
        portEXIT_CRITICAL(&mux);
    }

    void setDnd(bool active) {
        portENTER_CRITICAL(&mux);
        dnd_mode = active;
        ui_force_dirty = true;
        portEXIT_CRITICAL(&mux);
        registerActivity();
    }
};
