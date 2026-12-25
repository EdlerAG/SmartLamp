#pragma once
#include <Arduino.h>

/**
 * Готує чужий UTF-8 текст (Telegram, Spotify, календар) до показу на лампі.
 *
 * Лишає все, що є у шрифтах лампи (tools/gen_lamp_fonts.py): ASCII, європейську
 * латиницю, кирилицю, лапки, тире, стрілки. Серця, усмішки й ноти замінює на ♥ ☺ ♪,
 * решту емодзі прибирає разом із зайвими пробілами. Задовгий текст закінчує трикрапкою.
 */
namespace TextSanitizer {
    inline uint32_t nextCodepoint(const uint8_t*& p) {
        const uint8_t c = *p++;
        if (c < 0x80) return c;
        uint8_t extra;
        uint32_t cp;
        if ((c & 0xE0) == 0xC0)      { extra = 1; cp = c & 0x1F; }
        else if ((c & 0xF0) == 0xE0) { extra = 2; cp = c & 0x0F; }
        else if ((c & 0xF8) == 0xF0) { extra = 3; cp = c & 0x07; }
        else return 0;
        while (extra--) {
            if ((*p & 0xC0) != 0x80) return 0;   // обірвана послідовність: *p ще не спожито
            cp = (cp << 6) | (*p++ & 0x3F);
        }
        return cp;
    }

    inline uint32_t mapCodepoint(uint32_t cp) {
        if (cp == '`') return '\'';
        if (cp == '\n' || cp == '\r' || cp == '\t') return ' ';
        if (cp < 0x20 || cp == 0x7F) return 0;
        if (cp < 0x7F) return cp;
        if (cp >= 0xC0 && cp <= 0x17F) return cp;                          // європейська латиниця
        if ((cp >= 0x400 && cp <= 0x45F) || cp == 0x490 || cp == 0x491) return cp;   // кирилиця
        if (cp == 0xA0 || (cp >= 0x2000 && cp <= 0x200A) || cp == 0x202F || cp == 0x3000) return ' ';
        switch (cp) {
            case 0xAB: case 0xBB: case 0xB0: case 0xB7: case 0x2013: case 0x2014: case 0x2018: case 0x2019:
            case 0x201C: case 0x201D: case 0x201E: case 0x2022: case 0x2026: case 0x2116: case 0x2212:
            case 0x2190: case 0x2191: case 0x2192: case 0x2193: case 0x263A: case 0x2665: case 0x266A:
                return cp;
            case 0x2010: case 0x2011: return '-';
            case 0x2015:              return 0x2014;
            case 0x02BC: case 0x2032: return 0x2019;                       // апостроф
            case 0x266B: case 0x266C: case 0x1F3B5: case 0x1F3B6: return 0x266A;
            case 0x2764: case 0x2763: case 0x1F5A4: case 0x1F90D: case 0x1F90E: case 0x1F9E1: case 0x1FA77:
            case 0x1F60D: case 0x1F618: case 0x1F970: case 0x1F48B:
                return 0x2665;
            default: break;
        }
        if (cp >= 0x1F493 && cp <= 0x1F49F) return 0x2665;
        if ((cp >= 0x1F600 && cp <= 0x1F60E) || cp == 0x1F642 || cp == 0x1F643 || cp == 0x1F917 || cp == 0x1F929) return 0x263A;
        return 0;
    }

    inline void sanitize(const char* src, char* dst, size_t max_len) {
        if (!dst || max_len == 0) return;
        size_t d = 0;
        bool space = false;                                                // пробіл пишемо лише перед наступним знаком
        const uint8_t* p = (const uint8_t*)(src ? src : "");
        while (*p) {
            const uint32_t cp = mapCodepoint(nextCodepoint(p));
            if (cp == 0) continue;
            if (cp == ' ') { space = d > 0; continue; }
            uint8_t enc[4];
            size_t n;
            if (cp < 0x80)       { enc[0] = cp; n = 1; }
            else if (cp < 0x800) { enc[0] = 0xC0 | (cp >> 6); enc[1] = 0x80 | (cp & 0x3F); n = 2; }
            else                 { enc[0] = 0xE0 | (cp >> 12); enc[1] = 0x80 | ((cp >> 6) & 0x3F); enc[2] = 0x80 | (cp & 0x3F); n = 3; }
            if (d + n + (space ? 1 : 0) >= max_len) {
                if (max_len < 8) break;
                while (d + 3 >= max_len || (d > 0 && dst[d - 1] == ' ')) {      // звільняємо місце цілими літерами
                    while (((uint8_t)dst[d - 1] & 0xC0) == 0x80) --d;
                    --d;
                }
                memcpy(dst + d, "…", 3);
                d += 3;
                break;
            }
            if (space) { dst[d++] = ' '; space = false; }
            memcpy(dst + d, enc, n);
            d += n;
        }
        dst[d] = '\0';
    }
}
