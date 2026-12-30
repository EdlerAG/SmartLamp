#pragma once
#include <math.h>
#include <stdint.h>

/**
 * Температура й вологість кімнати за датчиком, який стоїть у теплому корпусі.
 *
 * Плата нагріває датчик поступово: після холодного запуску показ росте близько двох годин. Тому віднімаємо не стале
 * число, а накопичене тепло. Воно тягнеться до частки від різниці «процесор мінус датчик» зі сталою часу корпусу.
 * Числа HEAT_SHARE і WARM_S підібрано за трьома холодними запусками лампи (грудень 2026), похибка до 0,3°.
 */
class RoomClimate {
public:
    static constexpr float HEAT_SHARE = 0.041f;                     // 1,24° на 30° різниці
    static constexpr float WARM_S     = 2400.0f;                    // стала часу нагрівання, секунди
    static constexpr float CALM_S     = 45.0f;                      // згладжування показу
    static constexpr float USUAL_GAP  = 27.0f;                      // різниця, поки температури процесора ще не знаємо

    // Після перезапуску плата вже тепла: heat зберігся; після ввімкнення з розетки починаємо з нуля
    void begin(float heat_) { heat = heat_; fresh = true; }
    void beginWarm(float sensor, float chip) { begin(goal(sensor, chip)); }

    // Лампу вимикали ненадовго, і тепло ще не розійшлося: saved було off_s секунд до ввімкнення, відтоді минуло up_s
    void recall(float saved, float off_s, float up_s) {
        if (saved <= 0.0f || off_s < 0.0f) return;
        heat += saved * expf(-(off_s + up_s) / WARM_S);
        fresh = true;
    }

    // Черговий замір. true: число на екрані змінилося
    bool feed(float sensor, float rh, float chip, float dt_s, float trim, float rh_trim) {
        heat += (goal(sensor, chip) - heat) * (1.0f - expf(-dt_s / WARM_S));
        const float room = sensor - heat + trim;
        // Водяної пари в повітрі стільки ж, але біля теплого датчика відносна вологість нижча, ніж у кімнаті
        const float hum = fminf(100.0f, fmaxf(0.0f, rh * expf(magnus(sensor) - magnus(room)) + rh_trim));
        const float k = fresh || fabsf(room - calm_t) > 5.0f ? 1.0f : 1.0f - expf(-dt_s / CALM_S);
        calm_t += (room - calm_t) * k;
        calm_h += (hum - calm_h) * k;
        const bool first = fresh;
        fresh = false;
        // Цифра міняється, лише коли справді перейшла далі половини кроку: на межі не блимає туди-сюди
        bool changed = false;
        if (first || fabsf(calm_t - shown_t) >= 0.08f) { const float v = roundf(calm_t * 10.0f) / 10.0f; changed |= v != shown_t; shown_t = v; }
        if (first || fabsf(calm_h - shown_h) >= 0.8f)  { const float v = roundf(calm_h); changed |= v != shown_h; shown_h = v; }
        return changed || first;
    }

    // Поправку змінили руками: показати одразу, без повільного переходу
    void hurry() { fresh = true; }

    float temperature() const { return shown_t; }
    float humidity() const { return shown_h; }
    float warmth() const { return heat; }

private:
    float heat = 0.0f, calm_t = 0.0f, calm_h = 0.0f, shown_t = 0.0f, shown_h = 0.0f;
    bool  fresh = true;

    static float magnus(float t) { return 17.62f * t / (243.12f + t); }
    static float goal(float sensor, float chip) {
        const float gap = chip > 1.0f ? chip - sensor : USUAL_GAP;
        return HEAT_SHARE * fminf(60.0f, fmaxf(0.0f, gap));
    }
};
