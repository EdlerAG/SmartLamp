#pragma once
#include "ui/DisplayDriver.h"
#include "ui/ScreenRenderer.h"
#include "ui/CoverArt.h"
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
    LGFX_Sprite bgSprite{&canvas};
    LGFX_Sprite slideSprite{&lcd};
    bool        slide_snapshot_taken = false;

    uint32_t last_frame_ms      = 0;
    uint32_t last_anim_tick_ms  = 0;
    uint32_t last_saver_tick_ms = 0;
    uint8_t  cur_anim_frame     = 0;
    uint8_t  cur_saver_frame    = 0;
    uint8_t  applied_lcd_brt    = 220;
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
            uint32_t delay_ms = 1000 / (fps > 0 ? fps : 12);
            if (now - last_tick_ms >= delay_ms) {
                last_tick_ms = now;
                cur_frame = (cur_frame + 1) % num_frames;
                advanced = true;
            }
        }
        if (cur_frame >= num_frames) cur_frame = 0;
        const uint8_t* frame_ptr = psram_buf + sizeof(MbxHeader) + ((size_t)cur_frame * Config::FRAME_BYTES_RGB565);
        memcpy(shared_canvas, frame_ptr, Config::FRAME_BYTES_RGB565);
        return advanced;
    }

    // Потокобезпечний буфер для передачі готового вінілу з Core 0 -> Core 1 (лише Core 1 пише у vinylSprite!)
    uint8_t*          vinyl_pending_buf = nullptr;
    std::atomic<bool> vinyl_pending_ready{false};

    bool              vinyl_is_default = true;

    CoverArt                   cover;
    ScreenRenderer::CoverStage cover_stage;

    // Обкладинка цієї пісні вже тут? Якщо ні, просимо Core 0 завантажити. Нову показуємо на весь екран один раз
    void updateCover(uint32_t now) {
        const bool visible = state.screen_mode == SCREEN_SMART_HUB && !state.tg_unread;
        if (cover.take() && visible) {
            cover_stage.introduce(now);
            state.ui_force_dirty = true;
        }
        const bool here = cover.isFor(state.spotify.track_id);
        cover_stage.full = here ? cover.full() : nullptr;
        cover_stage.half = here ? cover.half() : nullptr;
        state.spotify_cover_wanted = visible && !here && state.spotify.track_id[0] != '\0' &&
                                     (state.spotify.playing || state.spotify_view == 1);
    }

    uint32_t fps_since_ms = 0;
    uint8_t  fps_frames   = 0;

    static void smooth(volatile uint16_t& avg, uint32_t us) { avg = (uint16_t)((avg * 7U + min<uint32_t>(us / 10U, 60000U)) / 8U); }

    void countFrame(uint32_t now) {
        ++fps_frames;
        if (now - fps_since_ms >= 1000) {
            state.frame_fps = (uint8_t)min<uint32_t>(255, fps_frames * 1000UL / (now - fps_since_ms));
            fps_frames = 0;
            fps_since_ms = now;
        }
    }

    void applyPendingVinylOnCore1() {
        // Spotify від'єднали або музики немає: стара обкладинка на платівці не лишається
        if (!vinyl_is_default && state.spotify.track_id[0] == '\0' && state.spotify.title[0] == '\0') {
            ScreenRenderer::drawDefaultVinyl(vinylSprite);
            vinyl_is_default = true;
            state.ui_force_dirty = true;
        }
        if (!vinyl_pending_ready.load(std::memory_order_acquire)) return;
        const uint8_t* src = vinyl_pending_buf;
        if (src) {
            uint8_t* dst = (uint8_t*)vinylSprite.getBuffer();
            if (dst) {
                memcpy(dst, src, Config::VINYL_BYTES_RGB565);
                vinyl_is_default = false;
            }
            vinyl_angle = 0.0f;
            state.spotify.vinyl_ready = true;
            state.spotify_vinyl_needed = false;
            state.spotify_vinyl_loading = false;
            state.ui_force_dirty = true;
        }
        vinyl_pending_ready.store(false, std::memory_order_release);
    }

public:
    DisplayService(AppState& st) : state(st) {}

    CoverArt& getCover() { return cover; }

    bool stageVinylFromCore0(const uint8_t* src) {
        if (!vinyl_pending_buf) {
            vinyl_pending_buf = (uint8_t*)ps_malloc(Config::VINYL_BYTES_RGB565);
            if (!vinyl_pending_buf) return false;
        }
        if (vinyl_pending_ready.load(std::memory_order_acquire)) return false;
        memcpy(vinyl_pending_buf, src, Config::VINYL_BYTES_RGB565);
        vinyl_pending_ready.store(true, std::memory_order_release);
        state.ui_force_dirty = true;
        return true;
    }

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

    void init() override {
        lcd.init();
        lcd.setRotation(0);
        lcd.setBrightness(state.current_lcd_brt);
        lcd.setPivot(120, 120);

        // Головний 240x240 canvas у 80 MHz Octal OPI PSRAM (N16R8):
        // вивільняє +112.5 КБ внутрішньої DRAM для mbedTLS (wss:// + https:// OTA/Spotify)!
        canvas.setPsram(true);
        canvas.setColorDepth(16);
        if (!canvas.createSprite(240, 240)) {
            canvas.setPsram(false);
            canvas.createSprite(240, 240);
        }
        canvas.setTextDatum(textdatum_t::middle_center);
        canvas.setPivot(120, 120);

        state.shared_canvas_buf = (uint8_t*)canvas.getBuffer();

        // Розміщення QR-кешу та Spotify Vinyl у швидкісній Octal OPI PSRAM (80 MHz)
        // Це миттєво вивільняє +49 КБ внутрішньої SRAM для стабільності сокетів Wi-Fi та TLS!
        qr_cache.setPsram(true);
        qr_cache.setColorDepth(8);
        qr_cache.createSprite(110, 110);

        vinylSprite.setPsram(true);
        vinylSprite.setColorDepth(16);
        vinylSprite.createSprite(Config::VINYL_DIAMETER, Config::VINYL_DIAMETER);
        vinylSprite.setPivot(68, 68);

        bgSprite.setPsram(true);
        bgSprite.setColorDepth(16);
        bgSprite.createSprite(240, 240);
        bgSprite.fillScreen(0x0000);

        slideSprite.setPsram(true);
        slideSprite.setColorDepth(16);
        slideSprite.createSprite(240, 240);
        slideSprite.fillScreen(HallmarkTheme::BG_PRIMARY);

        ScreenRenderer::drawDefaultVinyl(vinylSprite);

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

    void applySoftwareDimming() {
        // GC9A01 без апаратного BL PWM: програмне нічне/DND затемнення (лише при <= 100, щоб вдень не витрачати CPU)
        if (applied_lcd_brt > 100 || applied_lcd_brt == 0) return;
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf) return;
        const uint32_t scale = (uint32_t)constrain((int)applied_lcd_brt + 25, 36, 130);
        for (int i = 0; i < 240 * 240; ++i) {
            uint16_t raw = buf[i];
            if (!raw) continue;
            uint16_t px = __builtin_bswap16(raw);
            uint32_t r = (((px >> 11) & 0x1F) * scale) >> 8;
            uint32_t g = (((px >> 5)  & 0x3F) * scale) >> 8;
            uint32_t b = ((px & 0x1F)         * scale) >> 8;
            buf[i] = __builtin_bswap16((uint16_t)((r << 11) | (g << 5) | b));
        }
    }

    void pushCanvas(bool apply_dim = true) {
        if (apply_dim) applySoftwareDimming();
        int16_t ang = state.screen_angle;
        ang = (ang % 360 + 360) % 360;

        // Визначаємо найближчу апаратну орієнтацію (0°, 90°, 180°, 270°)
        uint8_t hw_rot = ((ang + 45) / 90) % 4;
        int16_t residual = ang - (hw_rot * 90);
        if (residual < -180) residual += 360;
        if (residual > 180)  residual -= 360;

        // Апаратна фіксація на контролері GC9A01 (0..3):
        // Якщо кут кратний 90° або відхилення в межах +/- 10°, фіксуємо апаратний поворот матриці.
        // Це дає 100% кришталево чистий 1:1 рендеринг по SPI DMA без жодного програмного розмиття пікселів!
        if (abs(residual) <= 10) {
            if (lcd.getRotation() != hw_rot) {
                lcd.setRotation(hw_rot);
            }
            canvas.pushSprite(0, 0);
        } else {
            // Швидкий цілочисельний поворот замість надважкого 4-точкового плаваючого AA
            // Скорочує час кадру з 35 мс до 8 мс, усуваючи просідання FPS та ривки!
            if (lcd.getRotation() != 0) {
                lcd.setRotation(0);
            }
            canvas.pushRotated(&lcd, (float)ang);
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
               (state.screen_mode == SCREEN_SMART_HUB && (state.spotify.playing || state.tg_unread)) ||
               (now - state.last_screen_switch_ms < 350) ||
               (now - state.last_user_activity_ms < 3000) ||
               state.btn_l_pressed || state.btn_t_pressed || state.btn_r_pressed;
    }

    void renderCurrentScreen(uint32_t now) {
        canvas.fillScreen(HallmarkTheme::BG_PRIMARY);
        switch (state.screen_mode) {
            case SCREEN_CLIMATE:
                ScreenRenderer::drawClimate(canvas, state);
                break;

            case SCREEN_TIMER:
                ScreenRenderer::drawTimer(canvas, state, now);
                break;

            case SCREEN_LIVING_GIF:
                if (!state.canvas_loading) {
                    if (state.saver_loaded && state.saver_num_frames > 0) {
                        advanceAndCopyMbxFrame(state.psram_saver_buf, state.saver_num_frames, state.saver_fps,
                                               state.shared_canvas_buf, now, last_saver_tick_ms, cur_saver_frame);
                    } else if (state.anim_frames_count > 0) {
                        advanceAndCopyMbxFrame(state.psram_anim_buf, state.anim_frames_count, state.anim_fps,
                                               state.shared_canvas_buf, now, last_anim_tick_ms, cur_anim_frame);
                    }
                }
                ScreenRenderer::drawLivingGif(canvas, state, now);
                break;

            case SCREEN_SMART_HUB:
                ScreenRenderer::drawSmartHub(canvas, vinylSprite, bgSprite, state, vinyl_angle, now, cover_stage);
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
            else if (state.spotify.playing || state.spotify.isSwitchingOptimistic(now) || state.tonearm_moving || cover_stage.moving() || (now - state.last_user_activity_ms < 1500)) {
                int16_t ang = (state.screen_angle % 360 + 360) % 360;
                int16_t rem = ang % 90;
                bool rotated = (rem > 10 && rem < 80);
                target_fps = rotated ? 24 : 30;
            } else target_fps = 6;
        }

        uint32_t frame_interval = 1000 / target_fps;
        if ((now - last_frame_ms < frame_interval) && !state.ui_force_dirty && !state.slide_active) return;
        last_frame_ms = now;
        state.ui_force_dirty = false;

        // Плавний перехід між екранами (Slide Transition 60 FPS, 240 мс)
        if (state.slide_active) {
            uint32_t elapsed = now - state.slide_start_ms;
            if (elapsed >= AppState::SLIDE_DURATION_MS) {
                state.slide_active = false;
                slide_snapshot_taken = false;
            } else {
                if (!slide_snapshot_taken) {
                    memcpy(slideSprite.getBuffer(), canvas.getBuffer(), Config::FRAME_BYTES_RGB565);
                    slide_snapshot_taken = true;
                }

                renderCurrentScreen(now);
                ScreenRenderer::drawPageIndicator(canvas, state);
                applySoftwareDimming(); // Затемнюємо лише новий кадр, щоб не затемнювати двічі попередній slideSprite

                float p = (float)elapsed / (float)AppState::SLIDE_DURATION_MS;
                float ease = 1.0f - powf(1.0f - p, 3.0f); // Cubic ease out
                int16_t offset = (int16_t)(ease * 240.0f);
                if (offset < 0)   offset = 0;
                if (offset > 240) offset = 240;

                // Зшиваємо кадри зсуву прямо в canvas, щоб передати через pushCanvas()
                // Це гарантує 100% збереження кута повороту екрана (state.screen_angle, наприклад 294°)
                // без жодного смикання чи скидання на 0°!
                uint16_t* old_buf = (uint16_t*)slideSprite.getBuffer();
                uint16_t* new_buf = (uint16_t*)canvas.getBuffer();
                if (old_buf && new_buf && offset > 0 && offset < 240) {
                    if (state.slide_dir > 0) {
                        // Зсув вліво (новий екран насувається справа)
                        for (int y = 0; y < 240; ++y) {
                            uint16_t* n_row = new_buf + y * 240;
                            const uint16_t* o_row = old_buf + y * 240;
                            memmove(n_row + (240 - offset), n_row, offset * sizeof(uint16_t));
                            memcpy(n_row, o_row + offset, (240 - offset) * sizeof(uint16_t));
                        }
                    } else {
                        // Зсув вправо (новий екран насувається зліва)
                        for (int y = 0; y < 240; ++y) {
                            uint16_t* n_row = new_buf + y * 240;
                            const uint16_t* o_row = old_buf + y * 240;
                            memmove(n_row, n_row + (240 - offset), offset * sizeof(uint16_t));
                            memcpy(n_row + offset, o_row, (240 - offset) * sizeof(uint16_t));
                        }
                    }
                } else if (old_buf && new_buf && offset == 0) {
                    memcpy(new_buf, old_buf, Config::FRAME_BYTES_RGB565);
                }

                pushCanvas(false);
                return;
            }
        }

        const uint32_t started = micros();
        renderCurrentScreen(now);
        ScreenRenderer::drawPageIndicator(canvas, state);
        ScreenRenderer::drawHudToast(canvas, state, now);
        const uint32_t drawn = micros();
        pushCanvas();
        smooth(state.frame_render_us10, drawn - started);
        smooth(state.frame_push_us10, micros() - drawn);
        countFrame(now);
    }

    void update() override {
        uint32_t now = millis();

        // Атомарний забір нової обкладинки Spotify з PSRAM staging виключно на Core 1 (0% tearing/race)
        applyPendingVinylOnCore1();
        updateCover(now);

        state.updateTimer(now);

        uint8_t effective_lcd_brt = state.current_lcd_brt;
        // Нічний комфорт для очей (Night Eye Comfort без фоторезистора):
        // Якщо настала ніч (23:00..07:00), увімкнено тихі години або DND,
        // і користувач не взаємодіє з лампою понад 25 с — делікатно приглушуємо дисплей до 45 одиниць (~18%)
        bool is_night = state.isNightHours() || state.quiet_hours_active || state.dnd_mode;
        bool user_idle = (now - state.last_user_activity_ms > 25000UL) && !state.isHudActive(now);
        if (is_night && user_idle && effective_lcd_brt > 45) {
            effective_lcd_brt = 45;
        }

        if ((state.isHudActive(now) || state.portal_code_until_ms != 0) && effective_lcd_brt == 0) {
            effective_lcd_brt = 120;
        }

        if (applied_lcd_brt != effective_lcd_brt) {
            bool was_off = (applied_lcd_brt == 0);
            applied_lcd_brt = effective_lcd_brt;
            if (applied_lcd_brt == 0) {
                lcd.setBrightness(0);
                lcd.sleep();
            } else {
                if (was_off) lcd.wakeup();
                lcd.setBrightness(applied_lcd_brt);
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
            bool need_draw = state.ui_force_dirty || ((state.anim_frames_count > 1) && (now - last_anim_tick_ms >= (1000UL / fps)));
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
