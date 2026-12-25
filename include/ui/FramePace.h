#pragma once
#include <stdint.h>

/**
 * Яскравість картинки 0..256. Нова настає плавно: гасне повільно, а прокидається швидко, щойно лампи торкнулися.
 */
class LightFade {
    uint16_t from = 256, to = 256;
    uint32_t since = 0, span = 0;                                   // span 0: уже така, як треба
public:
    static constexpr uint32_t DOWN_MS = 900, UP_MS = 220;

    // GC9A01 не має власного притлумлення: темніші рівні домножуємо самі, усе вище за 100 показуємо як є
    static uint16_t forLevel(uint8_t level) {
        if (level == 0 || level > 100) return 256;
        const int v = (int)level + 25;
        return (uint16_t)(v < 36 ? 36 : v);
    }

    void jump(uint16_t light) { from = to = light; span = 0; }
    void aim(uint16_t light, uint32_t now) {
        if (light == to) return;
        from = at(now);
        to = light;
        since = now;
        span = to > from ? UP_MS : DOWN_MS;
    }
    bool fading(uint32_t now) const { return span && now - since < span; }
    uint16_t at(uint32_t now) const {
        if (!fading(now)) return to;
        const float t = (float)(now - since) / (float)span, k = t * t * (3.0f - 2.0f * t);
        return (uint16_t)((float)from + ((float)to - (float)from) * k + 0.5f);
    }
};

/**
 * Чи передавати на екран кадр, який нічим не відрізняється від попереднього. Дисплей і сам тримає картинку,
 * а рідкі ривки навантаження (шість кадрів за секунду) видно оком: нерухомий екран ніби підморгує.
 */
class StillPicture {
    uint32_t sent_ms = 0;
    uint8_t  repeats = 0;
public:
    static constexpr uint32_t REFRESH_MS = 60000;                   // зрідка все ж оновлюємо: раптом у дисплеї щось збилося

    // Другий раз ту саму картинку передаємо завжди: якщо в першій щось зіпсувалося дорогою, це не лишиться на екрані
    bool canSkip(uint32_t now) const { return repeats > 0 && now - sent_ms < REFRESH_MS; }
    void sent(bool same, uint32_t now) { repeats = same ? 1 : 0; sent_ms = now; }
};
