#pragma once
#include <LovyanGFX.hpp>
#include "ui/LampFontData.h"

/**
 * Шрифт Onest (ліцензія OFL, tools/fonts), згладжений: VLW, 8-біт альфа. Дані лежать у flash, а таблиці метрик
 * (~4 КБ на шрифт) завантажуються один раз у PSRAM. Малює лише Core 1.
 */
namespace LampFonts {
    struct Face {
        lgfx::PointerWrapper data;
        lgfx::VLWfont        font;

        explicit Face(const uint8_t* src, uint32_t len) : data(src, len) { font.loadFont(&data); }
        operator const lgfx::IFont*() const { return &font; }
    };

    inline const Face& small()  { static const Face f(LAMP_FONT_SMALL,  sizeof(LAMP_FONT_SMALL));  return f; } // 14 px: підписи
    inline const Face& body()   { static const Face f(LAMP_FONT_BODY,   sizeof(LAMP_FONT_BODY));   return f; } // 17 px: текст
    inline const Face& title()  { static const Face f(LAMP_FONT_TITLE,  sizeof(LAMP_FONT_TITLE));  return f; } // 21 px: заголовки
    inline const Face& metric() { static const Face f(LAMP_FONT_METRIC, sizeof(LAMP_FONT_METRIC)); return f; } // 25 px: показники
    inline const Face& clock()  { static const Face f(LAMP_FONT_CLOCK,  sizeof(LAMP_FONT_CLOCK));  return f; } // 68 px: час
}
