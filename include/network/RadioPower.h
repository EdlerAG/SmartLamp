#pragma once
#include <stdint.h>

/**
 * Потужність Wi-Fi у чвертях дБм (так її задає ESP-IDF). Поруч із роутером повна не потрібна:
 * тихіший передавач менше гріє корпус і не смикає живлення екрана.
 */
namespace RadioPower {
    constexpr int8_t FULL = 78, MIDDLE = 60, LOW_NEAR = 44;         // 19.5, 15 і 11 дБм

    // Тихішаємо лише з запасом у 5 дБ, а гучнішаємо одразу, щойно сигнал слабшає: рівень не стрибає туди-сюди
    inline int8_t pick(int rssi, int8_t now) {
        if (rssi >= 0 || rssi < -62) return FULL;                   // 0: рівень ще невідомий
        if (rssi >= -45) return LOW_NEAR;
        if (rssi >= -50) return now == LOW_NEAR ? LOW_NEAR : MIDDLE;
        if (rssi >= -57) return MIDDLE;
        return now == FULL ? FULL : MIDDLE;
    }
}
