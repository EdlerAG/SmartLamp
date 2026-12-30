#pragma once
#include <math.h>
#include "core/AppState.h"

/**
 * Коли малювати наступний кадр. Кожне вікно має свій крок: музика рухається весь час, годинник раз на секунду,
 * а QR-код не міняється взагалі. Процесор, пам'ять і екран працюють лише тоді, коли є що показати.
 */
class ScreenPace {
    uint32_t last_ms = 0, every_ms = 33, shown_tick = 0;
    bool     forced = false, ticked = false, tick_waits = false;
public:
    static constexpr uint32_t STILL_MS = 2000;                      // вікно саме скаже, коли зміниться: tick або ui_force_dirty
    static constexpr uint32_t PULSE_MS = 60000;                     // пульсування кличе хвилину, далі світить рівно
    static constexpr uint32_t HUD_OUT_MS = 200;                     // за скільки до кінця підказка починає їхати вниз

    uint32_t every() const { return every_ms; }
    uint32_t lastMs() const { return last_ms; }
    bool     wasForced() const { return forced; }                   // кадр малюють, бо щось змінилося, а не за розкладом
    bool     wasTicked() const { return ticked; }                   // або бо настала нова секунда
    bool     moving() const { return every_ms <= 34; }
    int32_t  left(uint32_t now) const { return (int32_t)(last_ms + every_ms - now); }

    // tick: те, що видно на екрані й міняється саме (секунда, відсоток). Щойно інше, малюємо одразу
    bool due(AppState& s, uint32_t now, uint32_t every, uint32_t tick = 0) {
        if (tick != shown_tick) { shown_tick = tick; tick_waits = true; }
        every_ms = every;
        const uint32_t waited = now - last_ms;
        // Коли кадри й так ідуть часто, позачерговий лише збив би крок
        if (waited < every && ((!s.ui_force_dirty && !tick_waits) || every <= 34)) return false;
        // Кадр, що почався трохи пізніше, не зсуває наступні: крок лишається рівним
        last_ms = (waited >= every && waited < 2 * every) ? last_ms + every : now;
        forced = s.ui_force_dirty;
        ticked = tick_waits;
        s.ui_force_dirty = tick_waits = false;
        return true;
    }

    // Вікна, де майже весь час іде на текст. Під підказкою їх досить намалювати раз на секунду
    static bool wordy(const AppState& s) {
        return s.screen_mode == SCREEN_CLIMATE || s.screen_mode == SCREEN_TIMER || (s.screen_mode == SCREEN_SMART_HUB && s.tg_unread);
    }

    static uint32_t hudEvery(const AppState& s, uint32_t now, bool wordy_below) {
        if (!wordy_below) return 33;
        return s.hud_until_ms - now <= HUD_OUT_MS ? 16 : 200;
    }

    // Сила пульсування 0..1: через хвилину після дотику чи новини плавно стає рівним світлом
    static float pulse(const AppState& s, uint32_t now) {
        const uint32_t age = AppState::ago(now, s.last_user_activity_ms);
        const float left = age >= PULSE_MS ? 0.0f : fminf(1.0f, (float)(PULSE_MS - age) / 1000.0f);
        return 1.0f - (1.0f - sinf((float)now * 0.004f)) * 0.5f * left;
    }
    static bool pulsing(const AppState& s, uint32_t now) { return s.isActiveWithin(now, PULSE_MS + 100); }

    // Кадр музики передають 11-15 мс на тому ж ядрі, що й зв'язок. На 60 кадрах перевірка сертифіката не встигала
    // за 20 с, і лампа перезапускалася, тож поки з'єднання встановлюється, досить 30
    static uint32_t musicEvery(const AppState& s) { return s.tls_in_flight && s.music_fps > 30 ? 33 : 1000 / s.music_fps; }

    // Основні вікна
    static uint32_t normal(const AppState& s, uint32_t now, bool cover_moves) {
        if (s.slide_active) return 16;
        if (s.isHudActive(now)) return hudEvery(s, now, wordy(s));
        switch (s.screen_mode) {
            case SCREEN_TIMER: {
                if (s.timer_done) return 50;
                if (!s.timer_active) return STILL_MS;
                if (s.timer_paused) return pulsing(s, now) ? 66 : STILL_MS;
                // Кільце має 691 піксель: короткий таймер тече плавно, а довгому вистачає кроку раз на секунду
                const uint32_t step = s.timer_total_ms / 691;
                return step >= 1000 ? STILL_MS : step < 50 ? 50 : step;
            }
            case SCREEN_LIVING_GIF: {
                const bool saver = s.saver_loaded && s.saver_num_frames > 0;
                const uint8_t frames = saver ? s.saver_num_frames : s.anim_frames_count;
                if (frames == 0) return 50;                         // годинник зі стрілками: секундна пливе
                return frames == 1 ? 1000 : saver ? s.saver_step_ms : s.anim_step_ms;
            }
            case SCREEN_SMART_HUB:
                if (s.tg_unread) return pulsing(s, now) ? 50 : 500;
                if (cover_moves) return 16;
                if (s.spotify.playing || s.spotify.isSwitchingOptimistic(now) || !s.deck_still || s.isActiveWithin(now, 1500)) return musicEvery(s);
                return 1000;                                        // пауза, усе завмерло
            default:
                return s.climate_bg_style == 1 ? 100 : STILL_MS;
        }
    }

    static uint32_t tick(const AppState& s) {
        if (s.screen_mode == SCREEN_CLIMATE) return s.climate_bg_style == 1 ? 0 : (uint32_t)time(nullptr);
        if (s.screen_mode == SCREEN_TIMER)   return s.timer_active ? s.timerLeftSeconds() + 1U : 0;
        return 0;
    }

    // Перший запуск: рухаються лише хвилі динаміка й кільце підключення
    static uint32_t wizard(const AppState& s, uint32_t now) {
        if (s.onboarding_step == OnboardingStep::WIZ_STEP_WELCOME_SOUND) return 50;
        if (s.onboarding_step == OnboardingStep::WIZ_STEP_CONNECTING)
            return s.wifi_connected && now - s.wifi_joined_ms > Config::SERVER_SILENT_MS ? 250 : 33;
        return 250;
    }

    // Фото чи гіфка з Telegram
    static uint32_t media(const AppState& s, uint32_t now) {
        if (s.isHudActive(now)) return 33;
        return s.anim_frames_count > 1 ? s.anim_step_ms : 1000;
    }
};
