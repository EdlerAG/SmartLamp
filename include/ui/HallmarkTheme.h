#pragma once
#include <stdint.h>

/**
 * Палітра екрана лампи: теплий графіт, кремовий текст, теракота й бурштин.
 * Нейтральні тони мають той самий теплий відтінок, що й світло лампи, тож екран
 * не виглядає холодною «дірою» на її фоні.
 */
namespace HallmarkTheme {
    constexpr uint16_t rgb(uint8_t r, uint8_t g, uint8_t b) {
        return ((uint16_t)(r & 0xF8) << 8) | ((uint16_t)(g & 0xFC) << 3) | (b >> 3);
    }

    constexpr uint16_t BG_PRIMARY      = rgb(0, 0, 0);
    constexpr uint16_t BG_SURFACE      = rgb(34, 30, 27);
    constexpr uint16_t BORDER_HAIRLINE = rgb(66, 59, 53);
    constexpr uint16_t BORDER_ACTIVE   = rgb(120, 106, 93);
    constexpr uint16_t TICK_NORMAL     = rgb(82, 74, 66);
    constexpr uint16_t TICK_MAJOR      = rgb(158, 146, 132);
    constexpr uint16_t TEXT_PRIMARY    = rgb(250, 244, 234);
    constexpr uint16_t TEXT_SECONDARY  = rgb(176, 165, 152);
    constexpr uint16_t ACCENT_WARM     = rgb(236, 136, 104);  // теракота
    constexpr uint16_t ACCENT_COOL     = rgb(146, 202, 220);  // туманний блакитний
    constexpr uint16_t ACCENT_SUCCESS  = rgb(134, 200, 152);  // шавлія
    constexpr uint16_t ACCENT_DANGER   = rgb(238, 100, 88);   // корал
    constexpr uint16_t ACCENT_AMBER    = rgb(250, 184, 84);   // бурштин
}
