#pragma once
#include "ui/DisplayDriver.h"
#include "ui/FramePace.h"
#include "ui/FramePusher.h"
#include "ui/ScreenRenderer.h"
#include "ui/SongArt.h"
#include "ui/SongSwitch.h"
#include "core/IService.h"
#include "core/AppState.h"
#include "core/StorageService.h"
#include "utils/Crc32.h"

class DisplayService : public IService {
private:
    AppState& state;
    LGFX_GC9A01 lcd;
    LGFX_Sprite canvas{&lcd};
    LGFX_Sprite qr_cache{&canvas};
    LGFX_Sprite vinylSprite{&canvas};
    FramePusher pusher{lcd};

    // Два буфери кадру: один передається на екран, в іншому малюється наступний. Третій і четвертий: екрани, між якими їдемо
    uint16_t* pages[2]    = {nullptr, nullptr};
    uint8_t   page        = 0;
    bool      page_deck[2] = {false, false};      // у буфері лежить екран музики: його кути не чорні, а просто старі
    uint16_t* slide_from  = nullptr;
    uint16_t* slide_to    = nullptr;
    uint32_t  slide_seen_ms = 0;                  // який саме перехід зараз триває; 0: жодного

    uint32_t last_frame_ms      = 0;
    uint32_t frame_interval     = 33;
    uint32_t last_anim_tick_ms  = 0;
    uint32_t last_saver_tick_ms = 0;
    uint8_t  cur_anim_frame     = 0;
    uint8_t  cur_saver_frame    = 0;
    uint8_t  applied_lcd_brt    = 220;
    LightFade    light;                           // те саме, але вже таке, яким його видно на екрані
    StillPicture still;
    uint16_t sent_light         = 0;              // з чим пішов останній кадр
    int16_t  sent_angle         = 0;
    bool     rested             = false;          // після нього були кадри, яких не передавали
    bool     was_busy           = false, was_deck = false;
    char     cached_qr_str[160] = "";
    float    vinyl_angle        = 0.0f;

    static bool advanceAndCopyMbxFrame(
        const uint8_t* psram_buf,
        uint8_t num_frames,
        uint8_t fps,
        uint8_t* shared_canvas,
        uint32_t now,
        uint32_t& last_tick_ms,
        uint8_t& cur_frame
    ) {
        if (!psram_buf || num_frames == 0 || !shared_canvas) return false;
        bool advanced = false;
        if (num_frames > 1) {
            // Рахуємо від розкладу, а не від цього кадру: інакше запізнення на мілісекунду пропускало кадр гіфки
            const int32_t delay_ms = 1000 / (fps > 0 ? fps : 12), waited = (int32_t)(now - last_tick_ms);
            if (waited + 4 >= delay_ms) {
                last_tick_ms = waited < 2 * delay_ms ? last_tick_ms + delay_ms : now;
                cur_frame = (cur_frame + 1) % num_frames;
                advanced = true;
            }
        }
        if (cur_frame >= num_frames) cur_frame = 0;
        const uint8_t* frame_ptr = psram_buf + sizeof(MbxHeader) + ((size_t)cur_frame * Config::FRAME_BYTES_RGB565);
        memcpy(shared_canvas, frame_ptr, Config::FRAME_BYTES_RGB565);
        return advanced;
    }

    SongArt                    song_art;
    ScreenRenderer::CoverStage cover_stage;
    bool                       disc_waits = false;      // на диску ще попередня пісня

    // Перемикає пісню, коли для неї все є. Нова обкладинка один раз розкривається на весь екран,
    // а платівку міняємо, поки її не видно
    void updateSong(uint32_t now) {
        const bool visible = state.screen_mode == SCREEN_SMART_HUB && !state.tg_unread;
        const SongSwitch::Change change = SongSwitch::step(state, song_art, visible, now);
        const bool here = song_art.shows(state.spotify.track_id);
        cover_stage.full = here ? song_art.full() : nullptr;
        cover_stage.half = here ? song_art.half() : nullptr;
        cover_stage.version = song_art.version();
        if (change.art && here && visible) cover_stage.introduce(now);
        if (!visible) cover_stage.intro_ms = 0;
        if (change.song || change.art) disc_waits = state.ui_force_dirty = true;
        if (disc_waits && (!here || cover_stage.discFree())) {
            disc_waits = false;
            ScreenRenderer::putDisc(vinylSprite, here ? song_art.disc() : nullptr);
            state.ui_force_dirty = true;
        }
    }

    uint32_t fps_since_ms = 0, fps_from = 0;

    static void smooth(volatile uint16_t& avg, uint32_t us) { avg = (uint16_t)((avg * 7U + min<uint32_t>(us / 10U, 60000U)) / 8U); }

    void countFrames(uint32_t now) {
        if (now - fps_since_ms < 1000) return;
        state.frame_fps = (uint8_t)min<uint32_t>(255, (pusher.frames - fps_from) * 1000UL / (now - fps_since_ms));
        fps_from = pusher.frames;
        fps_since_ms = now;
        state.frame_push_us10 = (uint16_t)min<uint32_t>(pusher.push_us / 10U, 60000U);
        state.frame_gap_ms = max((uint32_t)state.frame_gap_ms, pusher.takeWorstGapMs());
        state.frame_stalls = pusher.stalls;
    }

    static uint16_t* newPage() {
        uint16_t* px = (uint16_t*)heap_caps_aligned_alloc(32, Config::FRAME_BYTES_RGB565, MALLOC_CAP_SPIRAM);
        if (px) memset(px, 0, Config::FRAME_BYTES_RGB565);
        return px;
    }

    bool initCanvas() {
        pages[0] = newPage();
        if (!pages[0]) return false;
        canvas.setBuffer(pages[0], 240, 240, 16);
        canvas.setTextDatum(textdatum_t::middle_center);
        state.shared_canvas_buf = (uint8_t*)pages[0];

        qr_cache.setPsram(true);
        qr_cache.setColorDepth(8);
        qr_cache.createSprite(110, 110);
        return true;
    }

public:
    DisplayService(AppState& st) : state(st) {}

    SongArt& songArt() { return song_art; }
    uint32_t pusherStackFree() const { return pusher.stackFree(); }

    const char* getName() const override { return "Display"; }

    void resetAnimationFrames() {
        cur_anim_frame = 0;
        cur_saver_frame = 0;
        last_anim_tick_ms = millis();
        last_saver_tick_ms = millis();
    }

    void loadScreensaverFromFs(StorageService& storage) {
        if (!state.psram_saver_buf) return;
        size_t bytes_read = storage.loadSaverFile(state.psram_saver_buf, sizeof(MbxHeader) + 18 * Config::FRAME_BYTES_RGB565);
        if (bytes_read >= sizeof(MbxHeader)) {
            MbxHeader* hdr = (MbxHeader*)state.psram_saver_buf;
            size_t required_bytes = sizeof(MbxHeader) + ((size_t)hdr->num_frames * Config::FRAME_BYTES_RGB565);
            if (memcmp(hdr->magic, "MBX5", 4) == 0 && hdr->num_frames > 0 && hdr->num_frames <= 18 && bytes_read >= required_bytes) {
                // Перевірка цілісності CRC32 збереженої заставки у LittleFS
                if (hdr->crc32 != 0 && bytes_read > sizeof(MbxHeader)) {
                    uint32_t calc_crc = Crc32::calculate(state.psram_saver_buf + sizeof(MbxHeader), bytes_read - sizeof(MbxHeader));
                    if (calc_crc != hdr->crc32) {
                        state.saver_loaded = false;
                        state.saver_num_frames = 0;
                        return;
                    }
                }
                state.saver_num_frames = hdr->num_frames;
                state.saver_fps        = hdr->fps > 0 ? hdr->fps : 12;
                state.saver_crc        = hdr->crc32;
                state.saver_buf_size   = bytes_read;
                state.saver_loaded     = true;
                return;
            }
        }
        state.saver_loaded = false;
        state.saver_num_frames = 0;
    }

    // Режим порятунку: лише те, без чого не показати кілька рядків. Решту сервісів у ньому не запущено
    void initRescue() {
        lcd.init();
        lcd.setRotation(0);
        if (initCanvas()) drawRescue();
    }

    void drawRescue() {
        if (!canvas.getBuffer()) return;
        ScreenRenderer::drawRescue(canvas, qr_cache, cached_qr_str, sizeof(cached_qr_str), state);
        pushCanvas();
    }

    void init() override {
        lcd.init();
        lcd.setRotation(0);
        lcd.setBrightness(state.current_lcd_brt);
        lcd.setPivot(120, 120);

        // Усі буфери кадру в PSRAM: внутрішня пам'ять потрібна Wi-Fi й шифруванню
        initCanvas();
        pages[1]   = newPage();
        slide_from = newPage();
        slide_to   = newPage();
        if (pages[1]) pusher.begin();

        vinylSprite.setPsram(true);
        vinylSprite.setColorDepth(16);
        vinylSprite.createSprite(Config::VINYL_DIAMETER, Config::VINYL_DIAMETER);
        vinylSprite.setPivot(68, 68);

        ScreenRenderer::putDisc(vinylSprite, nullptr);

        // Вітальний екран
        if (state.onboarded && !state.ap_mode_active) {
            state.sys_ui_state = SystemUiState::SYS_NORMAL;
            state.ui_force_dirty = true;
        } else {
            state.boot_splash_start_ms = millis();
            ScreenRenderer::drawBootSplash(canvas, 0, Config::BOOT_SPLASH_MS);
            pushCanvas();
        }
    }

    bool deckOnScreen() const { return state.screen_mode == SCREEN_SMART_HUB && !state.tg_unread; }

    // Віддає намальований кадр на екран і дає для наступного інший буфер.
    // deck: це екран музики, він сам пам'ятає, що в якому буфері лежить; due_ms: коли показати, 0: одразу
    // calm: на екрані мало що рухається, тож такий самий кадр удруге можна не передавати
    void pushCanvas(bool deck = false, uint32_t due_ms = 0, bool calm = false) {
        if (!canvas.getBuffer()) return;
        if (!deck) ScreenRenderer::Footer::forget(canvas.getBuffer());
        page_deck[page] = deck;

        FramePusher::Frame f;
        f.px     = (const uint16_t*)canvas.getBuffer();
        f.angle  = (state.screen_angle % 360 + 360) % 360;
        const uint32_t now = millis();
        f.light  = light.at(now);
        f.due_ms = due_ms;
        const bool same = calm && pusher.async() && f.light == sent_light && f.angle == sent_angle && samePicture();
        if (same && still.canSkip(now)) { rested = true; return; }
        f.rested = rested;
        if (!pusher.push(f)) return;
        still.sent(same, now);
        rested = false;
        sent_light = f.light;
        sent_angle = f.angle;
        if (!pusher.async()) return;
        page ^= 1;
        canvas.setBuffer(pages[page], 240, 240, 16);                // цей буфер уже показано: push() дочекався
        state.shared_canvas_buf = (uint8_t*)pages[page];
    }

    // Чи намальовано те саме, що вже на екрані. Кути поза круглим склом не рахуються: екран музики їх не чистить
    bool samePicture() const {
        const uint16_t *now = pages[page], *shown = pages[page ^ 1];
        for (int y = 0; y < Gfx::W; ++y) {
            int a, b;
            Gfx::seenChord(y, a, b);
            if (memcmp(now + y * Gfx::W + a, shown + y * Gfx::W + a, (size_t)(b - a) * 2) != 0) return false;
        }
        return true;
    }

    // Готує перехід: що на екрані зараз і який екран приїде. Далі кожен кадр лише складає їх поруч
    void beginSlide(uint32_t now) {
        const uint8_t last = pusher.async() ? page ^ 1 : page;
        memcpy(slide_from, pages[last], Config::FRAME_BYTES_RGB565);
        if (page_deck[last]) Gfx::clearCorners(slide_from);
        renderCurrentScreen(now);
        ScreenRenderer::drawPageIndicator(canvas, state);
        ScreenRenderer::Footer::forget(canvas.getBuffer());
        memcpy(slide_to, canvas.getBuffer(), Config::FRAME_BYTES_RGB565);
        if (deckOnScreen()) Gfx::clearCorners(slide_to);
        slide_seen_ms = state.slide_start_ms = millis();            // відлік, коли все готове: перший крок не стрибає
    }

    void drawSlide(uint32_t elapsed) {
        const float p = (float)elapsed / (float)AppState::SLIDE_DURATION_MS;
        const int offset = constrain((int)((1.0f - powf(1.0f - p, 3.0f)) * 240.0f), 0, 240);
        uint16_t* out = (uint16_t*)canvas.getBuffer();
        for (int y = 0; y < 240; ++y, out += 240) {
            const uint16_t *was = slide_from + y * 240, *next = slide_to + y * 240;
            if (state.slide_dir > 0) {                              // новий екран насувається справа
                memcpy(out, was + offset, (240 - offset) * sizeof(uint16_t));
                memcpy(out + 240 - offset, next, offset * sizeof(uint16_t));
            } else {                                                // новий екран насувається зліва
                memcpy(out, next + 240 - offset, offset * sizeof(uint16_t));
                memcpy(out + offset, was, (240 - offset) * sizeof(uint16_t));
            }
        }
    }

    bool isHighFpsNeeded() const {
        uint32_t now = millis();
        return state.slide_active ||
               state.sys_ui_state != SystemUiState::SYS_NORMAL ||
               state.ota_in_progress ||
               state.isCustomFrameActive(now) ||
               state.isHudActive(now) ||
               (state.screen_mode == SCREEN_TIMER && (state.timer_done || (state.timer_active && !state.timer_paused))) ||
               (state.screen_mode == SCREEN_LIVING_GIF && (state.saver_loaded || state.anim_frames_count > 0)) ||
               (state.screen_mode == SCREEN_SMART_HUB && (state.spotify.playing || state.tg_unread || (applied_lcd_brt && !state.deck_still))) ||
               light.fading(now) ||
               (now - state.last_screen_switch_ms < 350) ||
               (now - state.last_user_activity_ms < 3000) ||
               state.btn_l_pressed || state.btn_t_pressed || state.btn_r_pressed;
    }

    // Скільки можна відпочити до наступного кадру: 1..4 мс, щоб кнопки й світло не чекали
    uint32_t restMs() const {
        const int32_t left = (int32_t)(last_frame_ms + frame_interval - millis());
        return left < 1 ? 1 : left > 4 ? 4 : (uint32_t)left;
    }

    void renderCurrentScreen(uint32_t now) {
        // Кожен екран сам замальовує весь кадр
        switch (state.screen_mode) {
            case SCREEN_CLIMATE:
                ScreenRenderer::drawClimate(canvas, state);
                break;

            case SCREEN_TIMER:
                ScreenRenderer::drawTimer(canvas, state, now);
                break;

            case SCREEN_LIVING_GIF: {
                // Поки нова гіфка завантажується у psram_anim_buf, далі грає збережена
                const bool saver = state.saver_loaded && state.saver_num_frames > 0;
                const bool anim  = !saver && !state.canvas_loading && state.anim_frames_count > 0;
                if (saver) {
                    advanceAndCopyMbxFrame(state.psram_saver_buf, state.saver_num_frames, state.saver_fps,
                                           state.shared_canvas_buf, now, last_saver_tick_ms, cur_saver_frame);
                } else if (anim) {
                    advanceAndCopyMbxFrame(state.psram_anim_buf, state.anim_frames_count, state.anim_fps,
                                           state.shared_canvas_buf, now, last_anim_tick_ms, cur_anim_frame);
                }
                ScreenRenderer::drawLivingGif(canvas, state, now, saver || anim);
                break;
            }

            case SCREEN_SMART_HUB:
                ScreenRenderer::drawSmartHub(canvas, vinylSprite, state, vinyl_angle, now, cover_stage);
                break;

            default:
                ScreenRenderer::drawClimate(canvas, state);
                break;
        }
    }

    void renderNormalScreens(uint32_t now) {
        // Динамічний розрахунок FPS для 4 основних вікон
        uint32_t target_fps = 10;
        if (state.slide_active) {
            target_fps = 60; // 60 FPS для ідеально плавного переходу Slide
        } else if (state.isHudActive(now) || (now - state.last_screen_switch_ms < 250)) {
            target_fps = 30; // 30 FPS для плавного відображення преміального HUD-тосту
        } else if (state.screen_mode == SCREEN_TIMER) {
            target_fps = state.timer_done ? 20 : 10;
        } else if (state.screen_mode == SCREEN_LIVING_GIF) {
            uint8_t fps = 25;
            if (state.saver_loaded && state.saver_fps > 0) fps = state.saver_fps;
            else if (state.anim_frames_count > 0 && state.anim_fps > 0) fps = state.anim_fps;
            target_fps = fps;
        } else if (state.screen_mode == SCREEN_SMART_HUB) {
            if (state.tg_unread) target_fps = 15;
            else if (cover_stage.moving()) target_fps = 60;
            else if (state.spotify.playing || state.spotify.isSwitchingOptimistic(now) || !state.deck_still || state.isActiveWithin(now, 1500)) target_fps = state.music_fps;
            else target_fps = 1;                                    // пауза, усе завмерло: лише стежимо, чи нічого не змінилося
        }
        if (light.fading(now)) target_fps = max(target_fps, (uint32_t)30);

        // Щойно зникла підказка, крапки перемикання чи повідомлення: екран має змінитися зараз, а не з наступним рідким кадром
        const bool busy = state.isHudActive(now) || light.fading(now) || AppState::ago(now, state.last_screen_switch_ms) <= 2500UL;
        const bool deck = deckOnScreen();
        if ((was_busy && !busy) || (deck && !was_deck)) state.ui_force_dirty = true;
        was_busy = busy;
        was_deck = deck;

        frame_interval = 1000 / target_fps;
        const uint32_t waited = now - last_frame_ms;
        // Коли кадри й так ідуть часто, позачерговий лише збив би крок
        if ((waited < frame_interval) && (!state.ui_force_dirty || frame_interval <= 34)) return;
        // Кадр, що почався трохи пізніше, не зсуває наступні: крок лишається рівним
        last_frame_ms = (waited >= frame_interval && waited < 2 * frame_interval) ? last_frame_ms + frame_interval : now;
        state.ui_force_dirty = false;

        // Плавний перехід між екранами
        if (state.slide_active) {
            if (slide_from && slide_to && slide_seen_ms != state.slide_start_ms) {
                beginSlide(now);
                now = millis();
            }
            const uint32_t elapsed = now - state.slide_start_ms;
            if (slide_from && slide_to && elapsed < AppState::SLIDE_DURATION_MS) {
                drawSlide(elapsed);
                pushCanvas();
                return;
            }
            state.slide_active = false;
            slide_seen_ms = 0;
        }

        // Платівка крутиться рівно, якщо рівний крок між кадрами: показуємо за розкладом, а не коли встигли намалювати
        const bool spinning = deck && state.spotify.playing && !cover_stage.moving();
        state.frame_ms = spinning ? last_frame_ms : 0;

        const uint32_t started = micros();
        renderCurrentScreen(now);
        ScreenRenderer::drawPageIndicator(canvas, state);
        ScreenRenderer::drawHudToast(canvas, state, now);
        smooth(state.frame_render_us10, micros() - started);
        pushCanvas(deck, spinning ? last_frame_ms + min<uint32_t>(frame_interval, 24) : 0, target_fps <= 10);
        countFrames(now);
    }

    void update() override {
        uint32_t now = millis();

        updateSong(now);

        state.updateTimer(now);

        uint8_t effective_lcd_brt = state.current_lcd_brt;
        // Нічний комфорт для очей (Night Eye Comfort без фоторезистора):
        // Якщо настала ніч (23:00..07:00), увімкнено тихі години або DND,
        // і користувач не взаємодіє з лампою понад 25 с — делікатно приглушуємо дисплей до 45 одиниць (~18%).
        bool is_night = state.isNightHours() || state.quiet_hours_active || state.dnd_mode;
        bool user_idle = !state.isActiveWithin(now, 25000UL) && !state.isHudActive(now) && !state.isMusicOn(now);
        if (is_night && user_idle && effective_lcd_brt > 45) {
            effective_lcd_brt = 45;
        }

        if ((state.isHudActive(now) || state.portal_code_until_ms != 0) && effective_lcd_brt == 0) {
            effective_lcd_brt = 120;
        }

        if (applied_lcd_brt != effective_lcd_brt && pusher.waitIdle()) {   // дисплеєм керує лише одне ядро водночас
            bool was_off = (applied_lcd_brt == 0);
            applied_lcd_brt = effective_lcd_brt;
            if (applied_lcd_brt == 0) {
                lcd.setBrightness(0);
                lcd.sleep();
            } else {
                if (was_off) lcd.wakeup();
                lcd.setBrightness(applied_lcd_brt);
                if (was_off) light.jump(LightFade::forLevel(applied_lcd_brt));
                else light.aim(LightFade::forLevel(applied_lcd_brt), now);
            }
        }

        // ⚡️ Енергозбереження: якщо дисплей спить — не рендеримо SPI DMA, але НЕ блокуємо loop() (зберігаємо 12 мс реакцію кнопок!)
        if (applied_lcd_brt == 0) {
            return;
        }

        // ====================================================================
        // РІВЕНЬ А: СИСТЕМНІ СТАНИ ЗАПУСКУ ТА ДІАГНОСТИКИ
        // ====================================================================
        if (state.sys_ui_state == SystemUiState::SYS_BOOT_SPLASH) {
            uint32_t elapsed = now - state.boot_splash_start_ms;
            if (elapsed < Config::BOOT_SPLASH_MS) {
                if (now - last_frame_ms >= 16) {
                    last_frame_ms = now;
                    ScreenRenderer::drawBootSplash(canvas, elapsed, Config::BOOT_SPLASH_MS);
                    pushCanvas();
                }
                return;
            } else {
                if (!state.onboarded || state.ap_mode_active) {
                    state.sys_ui_state = SystemUiState::SYS_ONBOARDING_WIZARD;
                } else {
                    state.sys_ui_state = SystemUiState::SYS_NORMAL;
                }
                state.ui_force_dirty = true;
            }
        }

        if (state.sys_ui_state == SystemUiState::SYS_ONBOARDING_WIZARD) {
            // Автоматичні переходи: Звук -> Wi-Fi AP -> Підключення -> Telegram QR -> Чекліст -> Готово
            if (state.onboarding_step == OnboardingStep::WIZ_STEP_WIFI_AP && state.wifi_connected) {
                state.onboarding_step = OnboardingStep::WIZ_STEP_CONNECTING;
                state.ui_force_dirty = true;
            }
            if (state.onboarding_step == OnboardingStep::WIZ_STEP_CONNECTING && state.oracle_online) {
                // Друга лампа в тому самому домі вже знає власника, а сервер без бота його й не питає
                state.onboarding_step = (state.setup_bitmask & 0x02) || state.bot_name[0] == '\0'
                    ? OnboardingStep::WIZ_STEP_WAITING_CHECKLIST
                    : OnboardingStep::WIZ_STEP_TG_BOT;
                state.ui_force_dirty = true;
            }
            if (state.onboarding_step == OnboardingStep::WIZ_STEP_TG_BOT && (state.setup_bitmask & 0x02)) {
                state.onboarding_step = OnboardingStep::WIZ_STEP_WAITING_CHECKLIST;
                state.trig_notify_bell = true;
                state.ui_force_dirty = true;
            }
            if (state.onboarding_step == OnboardingStep::WIZ_STEP_WAITING_CHECKLIST) {
                if ((state.setup_bitmask & 0x07) == 0x07 || state.bot_name[0] == '\0') {
                    state.onboarding_step = OnboardingStep::WIZ_STEP_DONE;
                    state.trig_boot_chord = true;
                    state.ui_force_dirty = true;
                }
            }
            if (state.onboarding_step == OnboardingStep::WIZ_STEP_DONE) {
                if (state.onboarding_ready_ms == 0) {
                    state.onboarding_ready_ms = now;
                } else if (now - state.onboarding_ready_ms >= 60000) {
                    state.onboarded = true;
                    state.cmd_mark_onboarded = true; // Гарантоване збереження onboarded=true в NVS!
                    state.sys_ui_state = SystemUiState::SYS_NORMAL;
                    state.screen_mode = SCREEN_CLIMATE;
                    state.ui_force_dirty = true;
                    return;
                }
            }

            if (now - last_frame_ms >= 100 || state.ui_force_dirty) {
                last_frame_ms = now;
                state.ui_force_dirty = false;
                ScreenRenderer::drawOnboardingWizard(canvas, qr_cache, cached_qr_str, sizeof(cached_qr_str), state);
                pushCanvas();
            }
            return;
        }

        if (state.sys_ui_state == SystemUiState::SYS_NETWORK_DIAG) {
            if (now - last_frame_ms >= 250 || state.ui_force_dirty) {
                last_frame_ms = now;
                state.ui_force_dirty = false;
                ScreenRenderer::drawNetworkDiag(canvas, qr_cache, cached_qr_str, sizeof(cached_qr_str), state);
                pushCanvas();
            }
            return;
        }

        if (state.sys_ui_state == SystemUiState::SYS_BIRTHDAY_CELEBRATE) {
            if ((int32_t)(now - state.birthday_celebrate_end_ms) >= 0) {
                state.sys_ui_state = SystemUiState::SYS_NORMAL;
                state.ui_force_dirty = true;
            } else {
                if (now - last_frame_ms >= 40 || state.ui_force_dirty) {
                    last_frame_ms = now;
                    state.ui_force_dirty = false;
                    canvas.fillScreen(HallmarkTheme::BG_PRIMARY);
                    ScreenRenderer::drawBirthdayCelebrate(canvas, state, now);
                    pushCanvas();
                }
                return;
            }
        }

        // ====================================================================
        // РІВЕНЬ Б: ОСНОВНІ 4 ВІКНА-ЗАСТАВКИ
        // ====================================================================

        // 1. Пріоритет: OTA оновлення (оновлюємо лише при зміні відсотка або >=500мс, щоб не забивати шину SPI)
        if (state.ota_in_progress) {
            static uint8_t s_last_rendered_ota_pct = 255;
            if (s_last_rendered_ota_pct != state.ota_progress || (now - last_frame_ms >= 500)) {
                s_last_rendered_ota_pct = state.ota_progress;
                last_frame_ms = now;
                ScreenRenderer::drawOta(canvas, state);
                pushCanvas();
            }
            return;
        }

        // Код для сторінки лампи важливіший за будь-який екран: на нього саме зараз дивляться
        if (state.portal_code_until_ms != 0) {
            if ((int32_t)(state.portal_code_until_ms - now) <= 0) {
                state.portal_code_until_ms = 0;
                state.ui_force_dirty = true;
            } else {
                if (now - last_frame_ms >= 250 || state.ui_force_dirty) {
                    last_frame_ms = now;
                    state.ui_force_dirty = false;
                    ScreenRenderer::drawPortalCode(canvas, state, now);
                    pushCanvas();
                }
                return;
            }
        }

        // 2. Пріоритет: Тимчасове спливаюче медіа з Telegram
        // (ТІЛЬКИ коли діє активний таймер показу media_expire_ms > 0 і ми НЕ на екрані заставки SCREEN_LIVING_GIF)
        if (state.isCustomFrameActive(now) && state.media_expire_ms > 0 && state.screen_mode != SCREEN_LIVING_GIF) {
            uint8_t fps = state.anim_fps > 0 ? state.anim_fps : 1;
            bool need_draw = state.ui_force_dirty || ((state.anim_frames_count > 1) && ((int32_t)(now - last_anim_tick_ms) + 4 >= (int32_t)(1000 / fps)));
            if (need_draw) {
                state.ui_force_dirty = false;
                advanceAndCopyMbxFrame(state.psram_anim_buf, state.anim_frames_count, fps,
                                       state.shared_canvas_buf, now, last_anim_tick_ms, cur_anim_frame);

                static const Gfx::Ring s_media_ring(Gfx::CX, Gfx::CY, 118.0f, 3.0f);
                s_media_ring.fill(canvas, Gfx::pack(state.ambi_r, state.ambi_g, state.ambi_b));

                const uint16_t rem_med = state.getMediaRemainingMin();
                if (rem_med > 0) ScreenRenderer::drawMediaTimer(canvas, 196, rem_med);

                pushCanvas();
            }
            return;
        } else if (state.anim_frames_count > 0 && !state.canvas_loading && state.media_expire_ms > 0 && (int32_t)(now - state.media_expire_ms) >= 0) {
            // Час дії таймера сплив — скидаємо активне тимчасове медіа
            state.stopActiveMedia();
        }

        renderNormalScreens(now);
    }
};
