#pragma once
#include "ui/DisplayDriver.h"
#include "ui/FramePace.h"
#include "ui/FramePusher.h"
#include "ui/GifReel.h"
#include "ui/ScreenRenderer.h"
#include "ui/SongArt.h"
#include "ui/SongSwitch.h"
#include "core/IService.h"
#include "core/AppState.h"
#include "core/StorageService.h"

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

    ScreenPace pace;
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
    uint8_t  was_busy           = 0;              // біти: підказка, зміна яскравості, крапки перемикання
    bool     was_deck           = false;
    uint8_t* glow_map           = nullptr;        // де у вікні годинника видно світіння, а де текст
    bool     glow_ready         = false;          // на екрані саме воно, тож текст можна взяти готовим
    bool     backdrop           = false;          // у slide_to лежить притлумлене вікно, поверх якого стоїть підказка
    char     cached_qr_str[160] = "";
    float    vinyl_angle        = 0.0f;

    // Наступний кадр гіфки чи світіння готується між кадрами, по кілька рядків: без ривка навантаження щоразу, як настає його час
    struct Ahead {
        GifReel::Picture pic;                                       // кадр гіфки
        bool glow = false;                                          // або світіння годинника
        int  rows = 0;                                              // стільки рядків уже на полотні
    } ahead;
    uint32_t glow_text = 0;                                         // який текст стоїть поверх світіння

    bool preparing() const { return (ahead.pic || ahead.glow) && ahead.rows < Gfx::W; }

    void prepareAhead(int rows) {
        uint16_t* px = (uint16_t*)canvas.getBuffer();
        if (!px || !preparing()) return;
        const int to = min(Gfx::W, ahead.rows + rows);
        if (ahead.glow) Gfx::auraUnder(px, lastPage(), glow_map, ahead.rows, to);
        else memcpy(px + ahead.rows * Gfx::W, ahead.pic.px + ahead.rows * Gfx::W, (size_t)(to - ahead.rows) * Gfx::W * 2);
        ahead.rows = to;
    }

    GifReel          reel;
    GifReel::Picture gif_next;                                      // кадр гіфки, який піде наступним
    uint32_t         gif_seen_ms = 0;                               // коли гіфку востаннє малювали
    uint8_t          gif_step_ms = 66;

    // Кладе на полотно кадр гіфки, який має йти зараз. Повертає наступний, щоб готувати його заздалегідь
    GifReel::Picture playGif(const uint8_t* buf, uint32_t now, uint32_t& tick, uint8_t& cur) {
        if (!buf || !canvas.getBuffer()) return {};
        const MbxFile film(buf);
        const uint8_t frames = film.frames();
        if (frames == 0) return {};                                 // файл саме почали переписувати
        gif_step_ms = film.stepMs();
        gif_seen_ms = now;
        if (cur >= frames) cur = 0;
        const uint8_t next = (cur + 1) % frames;
        // Запис у флеш щоразу спиняє обидва ядра. Нова гіфка дві секунди чекає на першому кадрі, а не рушає ривками
        const uint32_t saving = state.saver_saving_ms;
        if (saving && AppState::ago(now, saving) < 3000) tick = now;
        else if (frames > 1) {
            // Рахуємо від розкладу, а не від цього кадру: інакше запізнення на мілісекунду пропускало кадр гіфки
            const int32_t step = gif_step_ms, waited = (int32_t)(now - tick);
            if (waited + 4 >= step) {
                if (reel.await(buf, next, 12)) {
                    tick = waited < 2 * step ? tick + step : now;
                    cur = next;
                } else if (reel.late < 65535) {
                    reel.late = reel.late + 1;                      // не встигли розпакувати: ще один крок стоїть попередній
                }
            }
        }
        GifReel::Picture pic = reel.want(buf, cur);
        if (!pic) pic = reel.await(buf, cur, 150);                  // найперший кадр
        if (!pic) {
            memcpy(canvas.getBuffer(), lastPage(), Config::FRAME_BYTES_RGB565);
            return {};
        }
        if (!(ahead.pic == pic) || pace.wasForced()) {              // готували не той кадр або гіфку щойно замінили
            ahead = Ahead();
            ahead.pic = pic;
        }
        prepareAhead(Gfx::W);
        return frames > 1 ? reel.look(buf, (cur + 1) % frames) : GifReel::Picture();
    }

    // Чи замала для гіфки спокійна частота процесора
    bool gifNeedsSpeed() const { return AppState::ago(millis(), gif_seen_ms) < 1000 && reel.mhzFor(gif_step_ms) > 160; }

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
        state.gif_decode_us10 = (uint16_t)min<uint32_t>(reel.decodeUs() / 10U, 60000U);
        state.gif_late = reel.late;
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
    uint32_t drawStackFree() const { return reel.stackFree() ? min(pusher.stackFree(), reel.stackFree()) : pusher.stackFree(); }

    const char* getName() const override { return "Display"; }

    // Поки файл гіфки переписують, розпаковка його не чіпає
    void closeGif(const uint8_t* file) { reel.close(file); }
    void admitGif() { reel.admit(); }

    void resetAnimationFrames() {
        cur_anim_frame = 0;
        cur_saver_frame = 0;
        last_anim_tick_ms = millis();
        last_saver_tick_ms = millis();
    }

    void loadScreensaverFromFs(StorageService& storage) {
        if (!state.psram_saver_buf) return;
        const size_t len = storage.loadSaverFile(state.psram_saver_buf, Config::MBX_MAX_BYTES);
        const MbxFile film(state.psram_saver_buf);
        const bool ok = film.valid(len);
        state.saver_num_frames = ok ? film.frames() : 0;
        if (ok) {
            state.saver_step_ms  = film.stepMs();
            state.saver_crc      = film.head().crc32;
            state.saver_buf_size = len;
        }
        state.saver_loaded = ok;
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
        glow_map   = (uint8_t*)ps_malloc(Gfx::W * Gfx::W);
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
    // Повертає, чи на екрані тепер саме цей кадр
    bool pushCanvas(bool deck = false, uint32_t due_ms = 0) {
        glow_ready = false;
        ahead = Ahead();
        if (!canvas.getBuffer()) return false;
        if (!deck) ScreenRenderer::Footer::forget(canvas.getBuffer());
        page_deck[page] = deck;

        FramePusher::Frame f;
        f.px     = (const uint16_t*)canvas.getBuffer();
        f.angle  = (state.screen_angle % 360 + 360) % 360;
        const uint32_t now = millis();
        f.light  = light.at(now);
        f.due_ms = due_ms;
        // Щойно лампи торкнулися, кадр іде одразу; решту часу навантаження рівне
        if (!deck && pace.every() >= 33 && !state.isActiveWithin(now, 1000)) f.spread_ms = (uint8_t)min<uint32_t>(pace.every() * 4 / 5, 80);
        // Коли на екрані мало що рухається, такий самий кадр удруге не передаємо
        const bool same = pace.every() >= 66 && pusher.async() && f.light == sent_light && f.angle == sent_angle && samePicture();
        if (same && still.canSkip(now)) { rested = true; return true; }
        f.rested = rested;
        if (!pusher.push(f)) return false;
        still.sent(same, now);
        rested = false;
        sent_light = f.light;
        sent_angle = f.angle;
        if (!pusher.async()) return true;
        page ^= 1;
        canvas.setBuffer(pages[page], 240, 240, 16);                // цей буфер уже показано: push() дочекався
        state.shared_canvas_buf = (uint8_t*)pages[page];
        return true;
    }

    uint16_t* lastPage() const { return pages[pusher.async() ? page ^ 1 : page]; }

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
        memcpy(slide_from, lastPage(), Config::FRAME_BYTES_RGB565);
        if (page_deck[pusher.async() ? page ^ 1 : page]) Gfx::clearCorners(slide_from);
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

    // Повна частота потрібна, коли екран справді рухається або лампи щойно торкнулися. Поки він спить, грати може що завгодно
    bool isHighFpsNeeded() const {
        if (state.btn_l_pressed || state.btn_t_pressed || state.btn_r_pressed || state.ota_in_progress) return true;
        return applied_lcd_brt != 0 && (pace.moving() || state.slide_active || gifNeedsSpeed() || state.isActiveWithin(millis(), 3000));
    }

    // Скільки можна відпочити до наступного кадру. Кнопки не чекають довше за 15 мс
    uint32_t restMs() const {
        if (applied_lcd_brt == 0) return 15;
        const int32_t left = pace.left(millis()), most = preparing() ? 3 : isHighFpsNeeded() ? 4 : 15;
        return left < 1 ? 1 : (uint32_t)min(left, most);
    }

    // Крок вікна; поки яскравість міняється, кадри йдуть частіше, щоб вона текла, а не стрибала
    bool due(uint32_t now, uint32_t every, uint32_t tick = 0) {
        return pace.due(state, now, light.fading(now) ? min<uint32_t>(every, 33) : every, tick);
    }

    // Вікно разом із підказкою. Текст під нею перемальовуємо, лише коли він змінився: плашка тоді їде вниз плавно
    void renderWithHud(uint32_t now) {
        backdrop = ScreenRenderer::withHud(canvas, state, now, slide_to, backdrop && !pace.wasForced() && !pace.wasTicked(), [&] {
            renderCurrentScreen(now);
            ScreenRenderer::drawPageIndicator(canvas, state);
        });
    }

    void renderCurrentScreen(uint32_t now) {
        // Кожен екран сам замальовує весь кадр
        switch (state.screen_mode) {
            case SCREEN_CLIMATE:
                ScreenRenderer::drawClimate(canvas, state, now, glow_map);
                break;

            case SCREEN_TIMER:
                ScreenRenderer::drawTimer(canvas, state, now);
                break;

            case SCREEN_LIVING_GIF: {
                // Поки нова гіфка завантажується у psram_anim_buf, далі грає збережена
                const bool saver = state.saver_loaded && state.saver_num_frames > 0;
                const bool anim  = !saver && !state.canvas_loading && state.anim_frames_count > 0;
                if (saver)     gif_next = playGif(state.psram_saver_buf, now, last_saver_tick_ms, cur_saver_frame);
                else if (anim) gif_next = playGif(state.psram_anim_buf, now, last_anim_tick_ms, cur_anim_frame);
                ScreenRenderer::drawLivingGif(canvas, state, now, saver || anim);
                break;
            }

            case SCREEN_SMART_HUB:
                ScreenRenderer::drawSmartHub(canvas, vinylSprite, state, vinyl_angle, now, cover_stage);
                break;

            default:
                ScreenRenderer::drawClimate(canvas, state, now, glow_map);
                break;
        }
    }

    void renderNormalScreens(uint32_t now) {
        const uint32_t every = ScreenPace::normal(state, now, cover_stage.moving());
        if (!due(now, every, ScreenPace::tick(state))) {
            prepareAhead(max<int>(10, 240 * 4 / every + 1));        // цикл заходить сюди кожні 3 мс: до свого часу кадр готовий
            return;
        }
        gif_next = {};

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
                backdrop = false;
                return;
            }
            state.slide_active = false;
            slide_seen_ms = 0;
        }

        // Платівка крутиться рівно, якщо рівний крок між кадрами: показуємо за розкладом, а не коли встигли намалювати
        const bool deck = deckOnScreen(), spinning = deck && state.spotify.playing && !cover_stage.moving();
        state.frame_ms = spinning ? pace.lastMs() : 0;

        const uint32_t started = micros();
        // Під текстом годинника міняються лише світіння й секунди: сам текст малюємо раз на п'ять секунд або коли він став інший
        const bool climate = glow_map && state.screen_mode == SCREEN_CLIMATE && !was_busy;
        const uint32_t text = ScreenRenderer::climateTextKey(now);
        if (climate && glow_ready && ahead.glow && text == glow_text && !pace.wasForced()) {
            prepareAhead(Gfx::W);
            ScreenRenderer::drawBezel(canvas, ScreenRenderer::currentSecond(state), ScreenRenderer::climateGlow(state, now).accent);
        } else {
            renderWithHud(now);
            glow_text = text;
        }
        smooth(state.frame_render_us10, micros() - started);
        const bool shown = pushCanvas(deck, spinning ? pace.lastMs() + min<uint32_t>(pace.every(), 24) : 0);
        glow_ready = climate && shown;
        if (glow_ready) {
            const ScreenRenderer::ClimateGlow glow = ScreenRenderer::climateGlow(state, now + every);
            Gfx::auraMix(glow.center, glow.edge);
            ahead.glow = true;
        } else if (gif_next && shown) {
            ahead.pic = gif_next;
        }
        countFrames(now);
    }

    void update() override {
        uint32_t now = millis();

        updateSong(now);

        state.updateTimer(now);

        uint8_t effective_lcd_brt = state.current_lcd_brt;
        // Нічний комфорт для очей (Night Eye Comfort без фоторезистора):
        // Якщо ввімкнено нічний режим і настала ніч (23:00..07:00), тихі години або DND,
        // і користувач не взаємодіє з лампою понад 25 с — делікатно приглушуємо дисплей до 45 одиниць (~18%).
        bool is_night = state.night_dim && (state.isNightHours() || state.dnd_mode);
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
                if (was_off) {
                    lcd.wakeup();
                    still = StillPicture();                         // після сну картинку передаємо наново, хоч би й ту саму
                    state.ui_force_dirty = true;
                }
                lcd.setBrightness(applied_lcd_brt);
                if (was_off) light.jump(LightFade::forLevel(applied_lcd_brt));
                else light.aim(LightFade::forLevel(applied_lcd_brt), now);
            }
        }

        // ⚡️ Енергозбереження: якщо дисплей спить — не рендеримо SPI DMA, але НЕ блокуємо loop() (зберігаємо 12 мс реакцію кнопок!)
        if (applied_lcd_brt == 0) {
            return;
        }

        // Щойно зникла підказка, крапки перемикання чи повідомлення: екран має змінитися зараз, а не з наступним рідким кадром
        const uint8_t busy = (state.isHudActive(now) ? 1 : 0) | (light.fading(now) ? 2 : 0) | (AppState::ago(now, state.last_screen_switch_ms) <= 2500UL ? 4 : 0);
        const bool deck = deckOnScreen();
        if ((was_busy & ~busy) || (deck && !was_deck)) state.ui_force_dirty = true;
        was_busy = busy;
        was_deck = deck;

        // ====================================================================
        // РІВЕНЬ А: СИСТЕМНІ СТАНИ ЗАПУСКУ ТА ДІАГНОСТИКИ
        // ====================================================================
        if (state.sys_ui_state == SystemUiState::SYS_BOOT_SPLASH) {
            uint32_t elapsed = now - state.boot_splash_start_ms;
            if (elapsed < Config::BOOT_SPLASH_MS) {
                if (due(now, 16)) {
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

            if (due(now, ScreenPace::wizard(state, now))) {
                ScreenRenderer::drawOnboardingWizard(canvas, qr_cache, cached_qr_str, sizeof(cached_qr_str), state);
                pushCanvas();
            }
            return;
        }

        if (state.sys_ui_state == SystemUiState::SYS_NETWORK_DIAG) {
            if (due(now, 500)) {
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
                if (due(now, 33)) {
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

        // 1. Пріоритет: OTA оновлення
        if (state.ota_in_progress) {
            if (due(now, 500, state.ota_progress + 1U)) {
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
                if (due(now, 100)) {
                    ScreenRenderer::drawPortalCode(canvas, state, now);
                    pushCanvas();
                }
                return;
            }
        }

        // 2. Пріоритет: Тимчасове спливаюче медіа з Telegram
        // (ТІЛЬКИ коли діє активний таймер показу media_expire_ms > 0 і ми НЕ на екрані заставки SCREEN_LIVING_GIF)
        if (state.isCustomFrameActive(now) && state.media_expire_ms > 0 && state.screen_mode != SCREEN_LIVING_GIF) {
            const uint32_t every = ScreenPace::media(state, now);
            if (!due(now, every)) {
                prepareAhead(max<int>(10, 240 * 4 / every + 1));
            } else {
                gif_next = playGif(state.psram_anim_buf, now, last_anim_tick_ms, cur_anim_frame);

                static const Gfx::Ring s_media_ring(Gfx::CX, Gfx::CY, 118.0f, 3.0f);
                s_media_ring.fill(canvas, Gfx::pack(state.ambi_r, state.ambi_g, state.ambi_b));

                const uint16_t rem_med = state.getMediaRemainingMin();
                if (rem_med > 0) ScreenRenderer::drawMediaTimer(canvas, 196, rem_med);
                if (state.isHudActive(now)) Gfx::dim(canvas, 12);
                ScreenRenderer::drawHudToast(canvas, state, now);

                if (pushCanvas()) ahead.pic = gif_next;
            }
            return;
        } else if (state.anim_frames_count > 0 && !state.canvas_loading && state.media_expire_ms > 0 && (int32_t)(now - state.media_expire_ms) >= 0) {
            // Час дії таймера сплив — скидаємо активне тимчасове медіа
            state.stopActiveMedia();
        }

        renderNormalScreens(now);
    }
};
