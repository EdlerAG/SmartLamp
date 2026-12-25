#pragma once
#include <LovyanGFX.hpp>
#include <time.h>
#include "core/AppState.h"
#include "core/CommandRouter.h"
#include "ui/Gfx.h"
#include "ui/HallmarkTheme.h"
#include "ui/LampFonts.h"
#include "ui/ScreenPace.h"

/**
 * Екрани лампи (круглий GC9A01, 240×240).
 *
 * Усе важливе лежить усередині кола радіусом ~112 px: на висоті y доступна ширина
 * дорівнює 2·√(112² − (y − 120)²), тому підписи біля верху й низу короткі.
 * Подивитися всі екрани без лампи: tools/lamp_preview.
 */
namespace ScreenRenderer {
    namespace T = HallmarkTheme;

    // ======================================================================== Текст

    inline void text(LGFX_Sprite& canvas, const lgfx::IFont* font, const char* str, int x, int y, uint16_t color,
                     textdatum_t datum = textdatum_t::middle_center) {
        canvas.setFont(font);
        canvas.setTextDatum(datum);
        canvas.setTextColor(color);
        canvas.drawString(str, x, y);
    }

    inline size_t utf8Step(uint8_t c) { return (c < 0x80) ? 1 : ((c & 0xE0) == 0xC0 ? 2 : ((c & 0xF0) == 0xE0 ? 3 : 4)); }

    // Рядок, який за потреби скорочується до max_w трикрапкою (лише по межі літери)
    inline void textFit(LGFX_Sprite& canvas, const lgfx::IFont* font, const char* str, int x, int y, int max_w, uint16_t color) {
        canvas.setFont(font);
        if (canvas.textWidth(str) <= max_w) {
            text(canvas, font, str, x, y, color);
            return;
        }
        char buf[136];
        size_t len = min(strlen(str), sizeof(buf) - 4);
        memcpy(buf, str, len);
        while (len > 0) {
            while (len > 0 && ((uint8_t)buf[len - 1] & 0xC0) == 0x80) --len;
            if (len > 0) --len;
            while (len > 0 && buf[len - 1] == ' ') --len;
            memcpy(buf + len, "…", 4);
            if (canvas.textWidth(buf) <= max_w) break;
        }
        text(canvas, font, buf, x, y, color);
    }

    // Перенесення за реальною шириною слів у пікселях. Повертає кількість рядків.
    template <size_t LINES, size_t BYTES>
    inline uint8_t wrapText(LGFX_Sprite& canvas, const lgfx::IFont* font, const char* src, int max_w, char (&out)[LINES][BYTES]) {
        canvas.setFont(font);
        uint8_t n = 0;
        const char* p = src;
        while (*p && n < LINES) {
            while (*p == ' ' || *p == '\n') ++p;
            if (!*p) break;
            size_t len = 0, last_space = 0;
            while (p[len] && p[len] != '\n') {
                const size_t step = utf8Step((uint8_t)p[len]);
                if (len + step >= BYTES) break;
                if (p[len] == ' ') last_space = len;
                memcpy(out[n] + len, p + len, step);
                out[n][len + step] = '\0';
                if (canvas.textWidth(out[n]) > max_w) break;
                len += step;
            }
            if (p[len] && p[len] != '\n' && p[len] != ' ' && last_space > 0) len = last_space;
            if (len == 0) len = utf8Step((uint8_t)*p);
            out[n][len] = '\0';
            p += len;
            ++n;
        }
        return n;
    }

    // Напис, складений зі шрифту один раз: альфа літер лежить у PSRAM, а кадр лише підмішує колір
    class Strip {
        const lgfx::IFont* font = nullptr;
        char     str[sizeof(SpotifyTrackInfo::title)] = "";
        uint8_t* ink = nullptr;
        int      w = 0, room = 0;
    public:
        static constexpr int H = 28, PAD = 2;
        uint32_t since = 0;                                          // коли напис з'явився
        uint32_t version = 0;                                        // інший для кожного нового напису

        int width() const { return w; }
        bool holds(const lgfx::IFont* f, const char* s) const { return f == font && strncmp(s, str, sizeof(str) - 1) == 0; }

        void set(LGFX_Sprite& canvas, const lgfx::IFont* f, const char* s, uint32_t now) {
            static uint32_t s_version = 0;
            version = ++s_version;
            font = f;
            since = now;
            strncpy(str, s, sizeof(str) - 1);
            w = 0;
            if (!str[0]) return;
            canvas.setFont(font);
            const int need = canvas.textWidth(str), line = need + PAD * 2;
            LGFX_Sprite tmp(&canvas);
            tmp.setPsram(true);
            tmp.setColorDepth(16);
            if (line > room) {
                free(ink);
                ink = (uint8_t*)ps_malloc(line * H);
                room = ink ? line : 0;
            }
            if (!ink || !tmp.createSprite(line, H)) return;
            tmp.fillScreen(TFT_BLACK);
            text(tmp, font, str, PAD, H / 2, TFT_WHITE, textdatum_t::middle_left);
            const uint16_t* px = (const uint16_t*)tmp.getBuffer();
            for (int i = 0; i < line * H; ++i) ink[i] = (uint8_t)(((__builtin_bswap16(px[i]) >> 5) & 63) * 255 / 63);
            w = need;
        }

        // Початок напису в left16 (шістнадцяті пікселя), видно лише [from, to). Краї тануть настільки, наскільки сказано у fade_l і fade_r
        // row_a, row_b: малювати лише ці рядки екрана
        void draw(LGFX_Sprite& canvas, int left16, int y, int from, int to, uint16_t color, uint8_t alpha = 255, float fade_l = 0.0f, float fade_r = 0.0f,
                  int row_a = 0, int row_b = Gfx::W) const {
            constexpr int FADE = 14;
            uint16_t* buf = (uint16_t*)canvas.getBuffer();
            if (!buf || !ink || w == 0 || alpha == 0) return;
            const int line = w + PAD * 2;
            left16 -= PAD * 16;
            from = max(max(0, from), (left16 + 15) >> 4);
            to = min(min(Gfx::W, to), (left16 >> 4) + line - 1);
            uint8_t gain[Gfx::W];
            for (int x = from; x < to; ++x) gain[x] = alpha;
            if (fade_l > 0.0f || fade_r > 0.0f) for (int i = 0; i < FADE && from + i < to; ++i) {
                const float k = 1.0f - ((float)i + 0.5f) / FADE;
                gain[from + i] = (uint8_t)(alpha * (1.0f - k * fade_l));
                gain[to - 1 - i] = (uint8_t)(alpha * (1.0f - k * fade_r));
            }
            const int part = (-left16) & 15, top = y - H / 2;       // частка пікселя: рядок повзе без ривків
            const uint32_t paint = Gfx::wide(color);
            for (int r = max(0, row_a - top); r < min(H, row_b - top); ++r) {
                const uint8_t* src = ink + r * line + ((from * 16 - left16) >> 4);
                uint16_t* px = buf + (top + r) * Gfx::W + from;
                for (int x = from; x < to; ++x, ++src, ++px) {
                    uint32_t a = part ? (src[0] * (16 - part) + src[1] * part) >> 4 : src[0];
                    if (a == 0) continue;
                    a = (a * gain[x] / 255 + 4) >> 3;
                    if (a) *px = Gfx::store(Gfx::lerp(Gfx::load(*px), paint, a));
                }
            }
        }
    };

    // Де й як саме зараз стоїть напис. Два однакові Line дають однакові пікселі
    struct Line {
        const Strip* strip = nullptr;
        uint32_t version = 0;
        int      left16 = 0, y = 0, from = 0, to = 0;
        uint16_t color = 0;
        uint8_t  alpha = 0;
        float    fade_l = 0.0f, fade_r = 0.0f;

        Line() {}
        Line(const Strip& s, int left16_, int y_, int from_, int to_, uint16_t color_, uint8_t alpha_, float fade_l_ = 0.0f, float fade_r_ = 0.0f)
            : strip(&s), version(s.version), left16(left16_), y(y_), from(from_), to(to_), color(color_), alpha(alpha_), fade_l(fade_l_), fade_r(fade_r_) {}

        bool operator==(const Line& o) const {
            return strip == o.strip && version == o.version && left16 == o.left16 && y == o.y && from == o.from && to == o.to &&
                   color == o.color && alpha == o.alpha && fade_l == o.fade_l && fade_r == o.fade_r;
        }
        void draw(LGFX_Sprite& canvas, int row_a = 0, int row_b = Gfx::W) const {
            if (strip) strip->draw(canvas, left16, y, from, to, color, alpha, fade_l, fade_r, row_a, row_b);
        }
    };

    // Рядок, що плавно прокручується, якщо не вміщується. Новий напис проступає на місці попереднього.
    // rest: докрутитися до початку й завмерти. Малювати тоді досить раз на секунду
    inline Line smoothMarquee(LGFX_Sprite& canvas, const char* str, int center_x, int y, int max_w, uint16_t color,
                              const lgfx::IFont* font, uint32_t now, uint8_t slot, float px_per_sec = 28.0f, bool rest = false) {
        constexpr uint32_t PAUSE_START = 2200, PAUSE_END = 1500, OUT_MS = 140, IN_MS = 200;
        static Strip s_strips[2][2];
        static uint8_t s_new[2] = {0, 0};
        Strip* pair = s_strips[slot];
        if (!pair[s_new[slot]].holds(font, str)) {
            s_new[slot] ^= 1;
            pair[s_new[slot]].set(canvas, font, str, now);
        }

        auto place = [&](const Strip& strip, uint8_t alpha) -> Line {
            const int left = center_x - max_w / 2, overflow = strip.width() - max_w;
            if (overflow <= 0) return Line(strip, (center_x - (strip.width() >> 1)) * 16, y, 0, Gfx::W, color, alpha);
            const uint32_t scroll_ms = max(600UL, (unsigned long)((float)overflow / px_per_sec * 1000.0f));
            const uint32_t back_ms = max(400UL, (unsigned long)((float)overflow / 60.0f * 1000.0f));
            uint32_t t = (now - strip.since) % (PAUSE_START + scroll_ms + PAUSE_END + back_ms);
            float offset;
            if (t < PAUSE_START) offset = 0.0f;
            else if ((t -= PAUSE_START) < scroll_ms) offset = (float)t / (float)scroll_ms * (float)overflow;
            else if ((t -= scroll_ms) < PAUSE_END) offset = (float)overflow;
            else offset = (1.0f - (float)(t - PAUSE_END) / (float)back_ms) * (float)overflow;
            return Line(strip, left * 16 - (int)(offset * 16.0f), y, left, left + max_w, color, alpha,
                        min(1.0f, offset / 14.0f), min(1.0f, ((float)overflow - offset) / 14.0f));
        };
        Strip& fresh = pair[s_new[slot]];
        if (rest && now - fresh.since >= OUT_MS + IN_MS) {
            const Line line = place(fresh, 255);
            if (line.fade_l <= 0.0f) { fresh.since = now - (OUT_MS + IN_MS); return line; }
        }
        const uint32_t age = now - fresh.since;
        // Спершу гасне старий, потім проступає новий: два написи не накладаються
        if (age < OUT_MS) return place(pair[s_new[slot] ^ 1], (uint8_t)(255 - age * 255 / OUT_MS));
        return place(fresh, (uint8_t)min<uint32_t>(255, (age - OUT_MS) * 255 / IN_MS));
    }

    // ======================================================================== Спільні елементи

    // Безель: 60 рисок. sec >= 0 вмикає секундну мітку зі шлейфом.
    inline void drawBezel(LGFX_Sprite& canvas, int sec = -1, uint16_t accent = T::ACCENT_AMBER, uint8_t strength = 255) {
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        const Gfx::Mask& m = Gfx::bezelTicks();
        if (!buf || !m.px) return;
        constexpr int TRAIL = 12;
        uint16_t col[60];
        for (int i = 0; i < 60; ++i) {
            col[i] = (i % 5 == 0) ? T::TICK_MAJOR : T::TICK_NORMAL;
            if (sec < 0) continue;
            const int back = (sec - i + 60) % 60;
            if (back < TRAIL) col[i] = Gfx::mix(col[i], accent, (uint8_t)(255 * (TRAIL - back) / TRAIL));
        }
        for (uint16_t i = 0; i < m.count; ++i) {
            Gfx::blend(buf + m.px[i].idx, col[m.px[i].tag], (uint8_t)((m.px[i].alpha * strength) >> 8));
        }
        if (sec >= 0) {
            const float a = (float)sec * 0.10471976f;
            Gfx::disc(canvas, Gfx::CX + sinf(a) * 112.5f, Gfx::CY - cosf(a) * 112.5f, 3.4f, accent);
        }
    }

    inline int currentSecond(AppState& state) {
        if (!state.time_synced) return -1;
        const time_t t = time(nullptr);
        struct tm tm_info;
        localtime_r(&t, &tm_info);
        return tm_info.tm_sec;
    }

    // Стрілка-підказка: dir < 0 ліворуч, dir > 0 праворуч
    inline void chevron(LGFX_Sprite& canvas, float x, float y, int dir, uint16_t color) {
        Gfx::line(canvas, x - dir * 2.0f, y - 4.0f, x + dir * 2.0f, y, 2.0f, 2.0f, color);
        Gfx::line(canvas, x + dir * 2.0f, y, x - dir * 2.0f, y + 4.0f, 2.0f, 2.0f, color);
    }

    // Капсула над фізичною бічною кнопкою
    inline void sideButton(LGFX_Sprite& canvas, bool right, int y, int w, const char* label, uint16_t color) {
        const int x = right ? 124 : 116 - w;
        Gfx::pill(canvas, x, y - 13, w, 26, T::BG_SURFACE, Gfx::mix(T::BG_SURFACE, color, 120));
        chevron(canvas, right ? x + w - 13 : x + 12, (float)y, right ? 1 : -1, color);
        text(canvas, LampFonts::small(), label, x + w / 2 + (right ? -5 : 5), y - 1, color);
    }

    inline void check(LGFX_Sprite& canvas, float x, float y, uint16_t color) {
        Gfx::line(canvas, x - 4.0f, y, x - 1.0f, y + 3.5f, 2.2f, 2.2f, color);
        Gfx::line(canvas, x - 1.0f, y + 3.5f, x + 5.0f, y - 4.0f, 2.2f, 2.2f, color);
    }

    inline void moon(LGFX_Sprite& canvas, float x, float y, uint16_t color, uint16_t bg) {
        Gfx::disc(canvas, x, y, 6.0f, color);
        Gfx::disc(canvas, x + 3.2f, y - 2.2f, 5.2f, bg);
    }

    inline void hourglass(LGFX_Sprite& canvas, float x, float y, uint16_t color) {
        Gfx::circle(canvas, x, y, 5.5f, 1.6f, color);
        Gfx::line(canvas, x, y, x, y - 3.4f, 1.5f, 1.5f, color);
        Gfx::line(canvas, x, y, x + 2.6f, y + 1.2f, 1.5f, 1.5f, color);
    }

    enum class Sky : uint8_t { CLEAR, CLOUD, RAIN, SNOW, FOG, STORM };

    inline Sky skyFromText(const char* d) {
        auto has = [d](const char* a, const char* b) { return strstr(d, a) || strstr(d, b); };
        if (has("гроз", "Гроз")) return Sky::STORM;
        if (has("сніг", "Сніг") || has("крупа", "Крупа")) return Sky::SNOW;
        if (has("дощ", "Дощ") || has("злив", "Злив") || has("мряк", "Мряк")) return Sky::RAIN;
        if (has("туман", "Туман") || has("памороз", "Памороз")) return Sky::FOG;
        if (has("хмар", "Хмар")) return Sky::CLOUD;
        if (has("ясн", "Ясн") || has("сон", "Сон")) return Sky::CLEAR;
        return Sky::CLOUD;
    }

    inline const char* skyWord(Sky s) {
        switch (s) {
            case Sky::CLEAR: return "ясно";
            case Sky::RAIN:  return "дощ";
            case Sky::SNOW:  return "сніг";
            case Sky::FOG:   return "туман";
            case Sky::STORM: return "гроза";
            default:         return "хмарно";
        }
    }

    inline void skyIcon(LGFX_Sprite& canvas, Sky s, float x, float y) {
        if (s == Sky::CLEAR) {
            Gfx::disc(canvas, x, y, 4.2f, T::ACCENT_AMBER);
            for (int i = 0; i < 8; ++i) {
                const float a = (float)i * 0.7853982f, c = cosf(a), k = sinf(a);
                Gfx::line(canvas, x + c * 6.6f, y + k * 6.6f, x + c * 8.6f, y + k * 8.6f, 1.5f, 1.5f, T::ACCENT_AMBER);
            }
            return;
        }
        if (s == Sky::FOG) {
            for (int i = -1; i <= 1; ++i) {
                Gfx::line(canvas, x - 7.0f + (i == 0 ? 2 : 0), y + i * 4.5f, x + 7.0f - (i == 1 ? 3 : 0), y + i * 4.5f, 2.0f, 2.0f, T::TEXT_SECONDARY);
            }
            return;
        }
        const float cy = (s == Sky::CLOUD) ? y + 2.0f : y - 1.5f;
        const uint16_t c = T::TEXT_PRIMARY;
        Gfx::disc(canvas, x - 4.5f, cy, 3.6f, c);
        Gfx::disc(canvas, x + 0.5f, cy - 2.6f, 5.0f, c);
        Gfx::disc(canvas, x + 5.5f, cy + 0.2f, 3.4f, c);
        Gfx::roundRect(canvas, x - 7.5f, cy, 16.0f, 4.0f, 2.0f, c);
        if (s == Sky::RAIN) {
            for (int i = -1; i <= 1; ++i) Gfx::line(canvas, x + i * 4.5f + 1.0f, cy + 6.0f, x + i * 4.5f - 0.5f, cy + 9.5f, 1.6f, 1.6f, T::ACCENT_COOL);
        } else if (s == Sky::SNOW) {
            for (int i = -1; i <= 1; ++i) Gfx::disc(canvas, x + i * 4.5f, cy + 7.5f + (i == 0 ? 1.5f : 0.0f), 1.3f, T::ACCENT_COOL);
        } else if (s == Sky::STORM) {
            Gfx::line(canvas, x + 2.0f, cy + 3.5f, x - 1.5f, cy + 7.5f, 2.0f, 2.0f, T::ACCENT_AMBER);
            Gfx::line(canvas, x - 1.5f, cy + 7.5f, x + 1.5f, cy + 7.0f, 1.6f, 1.6f, T::ACCENT_AMBER);
            Gfx::line(canvas, x + 1.5f, cy + 7.0f, x - 1.0f, cy + 11.0f, 1.8f, 1.0f, T::ACCENT_AMBER);
        }
    }

    // Мінус зберігається і для −0.5, а «−0» не з'являється ніколи
    inline void formatTemp(char* out, size_t len, float t, bool tenth) {
        const int v = tenth ? (int)lroundf(t * 10.0f) : (int)lroundf(t);
        const char* sign = v < 0 ? "−" : "";
        const int a = abs(v);
        if (tenth) snprintf(out, len, "%s%d,%d°", sign, a / 10, a % 10);
        else       snprintf(out, len, "%s%d°", sign, a);
    }

    inline bool hasRoomClimate(const AppState& state) { return state.sensors_valid || state.sht_connected; }

    // Бейдж «ще N хв» для тимчасового медіа
    inline void drawMediaTimer(LGFX_Sprite& canvas, int y, uint16_t minutes) {
        char buf[24];
        snprintf(buf, sizeof(buf), "%u хв", (unsigned)minutes);
        Gfx::pill(canvas, 84, y - 11, 72, 22, T::BG_SURFACE, T::BORDER_HAIRLINE);
        hourglass(canvas, 99.0f, (float)y, T::ACCENT_WARM);
        text(canvas, LampFonts::small(), buf, 127, y - 1, T::TEXT_PRIMARY);
    }

    // ======================================================================== Системні вікна

    inline void drawBootSplash(LGFX_Sprite& canvas, uint32_t elapsed_ms, uint32_t total_ms) {
        const float p = total_ms > 0 ? constrain((float)elapsed_ms / (float)total_ms, 0.0f, 1.0f) : 1.0f;
        Gfx::aura(canvas, {52, 36, 27}, {4, 3, 3});
        drawBezel(canvas, (int)(p * 59.0f), T::ACCENT_WARM);
        text(canvas, LampFonts::title(), "MagicBox", 120, 112, T::TEXT_PRIMARY);
        text(canvas, LampFonts::small(), Config::FW_VERSION, 120, 138, T::TEXT_SECONDARY);
    }

    // QR на білій картці: чорні модулі прозорі, тож крізь них видно чорне тло екрана
    inline void drawQr(LGFX_Sprite& canvas, LGFX_Sprite& qr, char* cached, size_t cached_len, const char* payload, int y) {
        if (strcmp(payload, cached) != 0) {
            strncpy(cached, payload, cached_len - 1);
            cached[cached_len - 1] = '\0';
            qr.fillScreen(TFT_BLACK);
            qr.fillSmoothRoundRect(0, 0, 110, 110, 10, TFT_WHITE);
            qr.qrcode(payload, 5, 5, 100, 3);
        }
        qr.pushSprite(&canvas, 65, y, TFT_BLACK);
    }

    // Точка доступу лампи: спершу QR для Wi-Fi, а коли телефон підключився, QR сторінки
    /** Що пішло не так, коли пробували обраний Wi-Fi; nullptr, якщо все гаразд. */
    inline const char* joinError(const AppState& state) {
        switch (state.wifi_join.load()) {
            case WifiJoin::WRONG_PASSWORD: return "Пароль не підійшов";
            case WifiJoin::NOT_FOUND:      return "Не бачу цієї мережі";
            case WifiJoin::NO_ANSWER:      return "Роутер не відповів";
            default:                       return nullptr;
        }
    }

    inline void drawHotspot(LGFX_Sprite& canvas, LGFX_Sprite& qr_cache, char* cached_qr_str, size_t qr_len, AppState& state) {
        char line[96];
        const char* error = joinError(state);
        const uint16_t title = error ? T::ACCENT_DANGER : T::TEXT_PRIMARY;
        if (state.ap_clients > 0) {
            drawQr(canvas, qr_cache, cached_qr_str, qr_len, "http://192.168.4.1/", 30);
            text(canvas, LampFonts::body(), error ? error : "Обери Wi-Fi на телефоні", 120, 153, title);
            text(canvas, LampFonts::small(), error ? "Спробуй ще раз на телефоні" : "Сторінка: 192.168.4.1", 120, 172, T::TEXT_SECONDARY);
            return;
        }
        char ssid[48], ip[16];
        state.getNetworkInfo(ssid, sizeof(ssid), ip, sizeof(ip));
        snprintf(line, sizeof(line), "WIFI:T:WPA;S:%s;P:%s;;", ssid, state.ap_password);
        drawQr(canvas, qr_cache, cached_qr_str, qr_len, line, 30);
        text(canvas, LampFonts::body(), error ? error : "Наведи камеру телефона", 120, 153, title);
        snprintf(line, sizeof(line), "%s: %s", ssid, state.ap_password);
        textFit(canvas, LampFonts::small(), line, 120, 172, 212, T::TEXT_SECONDARY);
    }

    // Код, який просить сторінка лампи в домашній мережі
    inline void drawPortalCode(LGFX_Sprite& canvas, AppState& state, uint32_t now) {
        static const Gfx::Ring s_ring(Gfx::CX, Gfx::CY, 114.0f, 4.0f);
        const float left = constrain((float)(int32_t)(state.portal_code_until_ms - now) / 120000.0f, 0.0f, 1.0f);
        canvas.fillScreen(T::BG_PRIMARY);
        s_ring.fill(canvas, T::BG_SURFACE);
        s_ring.progress(canvas, left, T::ACCENT_AMBER);
        char half[4] = {0};
        text(canvas, LampFonts::small(), "Код для сторінки", 120, 42, T::TEXT_SECONDARY);
        memcpy(half, state.portal_code, 3);
        text(canvas, LampFonts::clock(), half, 120, 90, T::TEXT_PRIMARY);
        memcpy(half, state.portal_code + 3, 3);
        text(canvas, LampFonts::clock(), half, 120, 152, T::TEXT_PRIMARY);
        text(canvas, LampFonts::small(), "Це не ти? Не вводь", 120, 200, T::ACCENT_WARM);
    }

    inline void drawOnboardingWizard(LGFX_Sprite& canvas, LGFX_Sprite& qr_cache, char* cached_qr_str, size_t qr_len, AppState& state) {
        canvas.fillScreen(T::BG_PRIMARY);
        constexpr int BTN_Y = 197;

        switch (state.onboarding_step) {
            case OnboardingStep::WIZ_STEP_WELCOME_SOUND: {
                Gfx::aura(canvas, {58, 40, 29}, {4, 3, 3});
                drawBezel(canvas);
                text(canvas, LampFonts::title(), "Привіт!", 120, 46, T::TEXT_PRIMARY);

                // Динамік, від якого розходяться хвилі
                const float w = (sinf((float)millis() * 0.004f) + 1.0f) * 0.5f;
                Gfx::roundRect(canvas, 99, 80, 12, 16, 2.0f, T::ACCENT_AMBER);
                Gfx::triangle(canvas, 104, 88, 121, 73, 121, 103, T::ACCENT_AMBER);
                for (int i = 0; i < 2; ++i) {
                    const float r = 9.0f + i * 8.0f;
                    const uint8_t a = (uint8_t)(255.0f - 130.0f * fabsf(w - (float)i));
                    for (int k = -3; k < 3; ++k) {
                        const float a0 = k * 0.25f, a1 = (k + 1) * 0.25f;
                        Gfx::line(canvas, 122 + cosf(a0) * r, 88 + sinf(a0) * r, 122 + cosf(a1) * r, 88 + sinf(a1) * r, 2.6f, 2.6f, T::ACCENT_AMBER, a);
                    }
                }
                text(canvas, LampFonts::body(), "Увімкнути звуки?", 120, 130, T::TEXT_PRIMARY);
                text(canvas, LampFonts::small(), "Тихі кліки й теплі мелодії", 120, 152, T::TEXT_SECONDARY);
                sideButton(canvas, false, 190, 78, "Тиша", T::TEXT_SECONDARY);
                sideButton(canvas, true, 190, 78, "Звук", T::ACCENT_AMBER);
                break;
            }

            case OnboardingStep::WIZ_STEP_WIFI_AP: {
                text(canvas, LampFonts::small(), "Крок 1 з 2", 120, 17, T::ACCENT_AMBER);
                drawHotspot(canvas, qr_cache, cached_qr_str, qr_len, state);
                sideButton(canvas, false, BTN_Y + 2, 74, "Назад", T::TEXT_SECONDARY);
                sideButton(canvas, true, BTN_Y + 2, 82, "Пізніше", T::TEXT_SECONDARY);
                break;
            }

            case OnboardingStep::WIZ_STEP_TG_BOT: {
                char payload[160];
                snprintf(payload, sizeof(payload), "https://t.me/%s?start=c_%s", state.bot_name, state.claim_secret);
                text(canvas, LampFonts::small(), "Крок 2 з 2", 120, 17, T::ACCENT_AMBER);
                drawQr(canvas, qr_cache, cached_qr_str, qr_len, payload, 30);
                text(canvas, LampFonts::body(), "Прив'яжи Telegram", 120, 153, T::TEXT_PRIMARY);
                text(canvas, LampFonts::small(), "Наведи камеру, потім Start", 120, 172, T::TEXT_SECONDARY);
                sideButton(canvas, false, BTN_Y + 2, 74, "Wi-Fi", T::TEXT_SECONDARY);
                sideButton(canvas, true, BTN_Y + 2, 82, "Пізніше", T::TEXT_SECONDARY);
                break;
            }

            case OnboardingStep::WIZ_STEP_CONNECTING: {
                static const Gfx::Ring s_ring(119.5f, 88.0f, 34.0f, 4.0f);
                const bool wifi = state.wifi_connected;
                const bool silent = wifi && millis() - state.wifi_joined_ms > Config::SERVER_SILENT_MS;
                drawBezel(canvas);
                s_ring.fill(canvas, T::BORDER_HAIRLINE);
                if (!silent) s_ring.glow(canvas, (float)(millis() % 1400) / 1400.0f, 0.3f, T::ACCENT_AMBER);
                if (wifi) check(canvas, 119.0f, 88.0f, T::ACCENT_SUCCESS);
                text(canvas, LampFonts::body(), silent ? "Сервер мовчить" : wifi ? "Wi-Fi підключено" : "Підключаюсь до Wi-Fi", 120, 146, T::TEXT_PRIMARY);
                text(canvas, LampFonts::small(), silent ? "Лампа працює й без нього" : wifi ? "Знайомлюся із сервером…" : "Зазвичай до 20 секунд", 120, 168, T::TEXT_SECONDARY);
                sideButton(canvas, false, BTN_Y, 74, "Wi-Fi", T::TEXT_SECONDARY);
                if (silent) sideButton(canvas, true, BTN_Y, 74, "Далі", T::ACCENT_AMBER);
                break;
            }

            case OnboardingStep::WIZ_STEP_WAITING_CHECKLIST: {
                drawBezel(canvas);
                text(canvas, LampFonts::title(), "Лампа онлайн", 120, 43, T::TEXT_PRIMARY);
                const uint8_t su = state.setup_bitmask;
                const struct { const char* name; bool done; } items[5] = {
                    { "Wi-Fi",              (su & 0x01) || state.wifi_connected },
                    { "Telegram-бот",       (su & 0x02) != 0 },
                    { "Світло",             (su & 0x04) != 0 },
                    { "Музика Spotify",     (su & 0x08) || state.sp_linked },
                    { "Календар",           (su & 0x10) || state.cal_active },
                };
                for (int i = 0; i < 5; ++i) {
                    const int y = 72 + i * 23;
                    if (items[i].done) {
                        Gfx::disc(canvas, 62, y, 8.0f, Gfx::mix(T::BG_PRIMARY, T::ACCENT_SUCCESS, 70));
                        check(canvas, 61.5f, (float)y, T::ACCENT_SUCCESS);
                    } else {
                        Gfx::circle(canvas, 62, y, 7.0f, 1.6f, T::BORDER_ACTIVE);
                    }
                    text(canvas, LampFonts::body(), items[i].name, 80, y - 1, items[i].done ? T::TEXT_PRIMARY : T::TEXT_SECONDARY, textdatum_t::middle_left);
                }
                sideButton(canvas, true, BTN_Y, 82, "Пізніше", T::TEXT_SECONDARY);
                break;
            }

            case OnboardingStep::WIZ_STEP_DONE: {
                // Останній екран: що роблять кнопки. Далі лампа вже нічого не пояснює
                Gfx::aura(canvas, {58, 40, 29}, {4, 3, 3});
                drawBezel(canvas);
                text(canvas, LampFonts::title(), "Усе готово", 120, 42, T::TEXT_PRIMARY);
                static const struct { int8_t dx, dy; const char* what; const char* how; } HINTS[3] = {
                    { 0, -1, "Світло",            "Довго: вимкнути" },
                    {-1,  0, "Наступний екран",   "Довго: нічний режим" },
                    { 1,  0, "Яскравість",        "Довго: звук дотику" },
                };
                for (int i = 0; i < 3; ++i) {
                    const auto& h = HINTS[i];
                    const float x = 47.0f, y = 77.0f + i * 38.0f, s = 5.0f;
                    Gfx::disc(canvas, x, y, 13.0f, Gfx::mix(T::BG_PRIMARY, T::ACCENT_AMBER, 60));
                    if (h.dy) Gfx::triangle(canvas, x - s, y + 3, x, y - 5, x + s, y + 3, T::ACCENT_AMBER);
                    else Gfx::triangle(canvas, x - 3 * h.dx, y - s, x + 5 * h.dx, y, x - 3 * h.dx, y + s, T::ACCENT_AMBER);
                    text(canvas, LampFonts::body(), h.what, 68, (int)y - 8, T::TEXT_PRIMARY, textdatum_t::middle_left);
                    text(canvas, LampFonts::small(), h.how, 68, (int)y + 9, T::TEXT_SECONDARY, textdatum_t::middle_left);
                }
                sideButton(canvas, true, BTN_Y, 82, "Почати", T::ACCENT_SUCCESS);
                break;
            }
        }
    }

    inline void drawNetworkDiag(LGFX_Sprite& canvas, LGFX_Sprite& qr_cache, char* cached_qr_str, size_t qr_len, AppState& state) {
        canvas.fillScreen(T::BG_PRIMARY);
        char ssid[33], ip[20], buf[80];
        state.getNetworkInfo(ssid, sizeof(ssid), ip, sizeof(ip));

        if (state.ap_mode_active) {
            text(canvas, LampFonts::small(), "Точка доступу", 120, 17, T::ACCENT_AMBER);
            drawHotspot(canvas, qr_cache, cached_qr_str, qr_len, state);
            text(canvas, LampFonts::small(), "Дотик: вихід", 120, 206, T::ACCENT_WARM);
            return;
        }
        text(canvas, LampFonts::small(), state.oracle_online ? "Онлайн" : "Без сервера", 120, 17,
             state.oracle_online ? T::ACCENT_SUCCESS : T::ACCENT_AMBER);
        snprintf(buf, sizeof(buf), "http://%s/", ip);
        drawQr(canvas, qr_cache, cached_qr_str, qr_len, buf, 30);

        textFit(canvas, LampFonts::body(), ssid, 120, 153, 180, T::TEXT_PRIMARY);
        snprintf(buf, sizeof(buf), "%s, %d dBm", ip, (int)state.wifi_rssi);
        text(canvas, LampFonts::small(), buf, 120, 172, T::TEXT_SECONDARY);
        snprintf(buf, sizeof(buf), "%s, обривів: %u", Config::FW_VERSION, (unsigned)state.ws_reconnect_cnt);
        text(canvas, LampFonts::small(), buf, 120, 190, T::TEXT_SECONDARY);
        text(canvas, LampFonts::small(), "Дотик: вихід", 120, 211, T::ACCENT_WARM);
    }

    // Прошивка кілька разів поспіль не змогла запуститися: як її врятувати
    inline void drawRescue(LGFX_Sprite& canvas, LGFX_Sprite& qr_cache, char* cached_qr_str, size_t qr_len, AppState& state) {
        canvas.fillScreen(T::BG_PRIMARY);
        text(canvas, LampFonts::small(), "Порятунок", 120, 17, T::ACCENT_AMBER);
        if (state.ap_mode_active) {
            drawHotspot(canvas, qr_cache, cached_qr_str, qr_len, state);
            text(canvas, LampFonts::small(), "Або вимкни живлення", 120, 195, T::ACCENT_WARM);
            text(canvas, LampFonts::small(), "й увімкни знову", 120, 212, T::ACCENT_WARM);
            return;
        }
        text(canvas, LampFonts::title(), "Не можу", 120, 88, T::TEXT_PRIMARY);
        text(canvas, LampFonts::title(), "запуститися", 120, 114, T::TEXT_PRIMARY);
        text(canvas, LampFonts::small(), "Вимкни живлення", 120, 152, T::TEXT_SECONDARY);
        text(canvas, LampFonts::small(), "й увімкни знову", 120, 170, T::TEXT_SECONDARY);
    }

    inline void drawOta(LGFX_Sprite& canvas, AppState& state) {
        static const Gfx::Ring s_ring(Gfx::CX, Gfx::CY, 108.0f, 7.0f);
        const uint8_t pct = state.ota_progress.load();
        canvas.fillScreen(T::BG_PRIMARY);
        s_ring.fill(canvas, T::BG_SURFACE);
        s_ring.progress(canvas, pct / 100.0f, T::ACCENT_SUCCESS);

        char buf[8];
        snprintf(buf, sizeof(buf), "%u%%", (unsigned)pct);
        text(canvas, LampFonts::small(), "Оновлення", 120, 66, T::TEXT_SECONDARY);
        text(canvas, LampFonts::clock(), buf, 120, 116, T::TEXT_PRIMARY);
        text(canvas, LampFonts::small(), "Не вимикай живлення", 120, 168, T::ACCENT_AMBER);
    }

    // ======================================================================== Екран 1: час і клімат

    // Найближча подія займає місце показників: час великими цифрами й назва у два рядки
    inline void drawClimateEvent(LGFX_Sprite& canvas, const char* at, const char* name, bool soon) {
        const bool digits = at[0] >= '0' && at[0] <= '9';   // «весь день» пишемо текстовим шрифтом
        text(canvas, digits ? LampFonts::metric() : LampFonts::title(), at, 120, 142, soon ? T::ACCENT_AMBER : T::TEXT_PRIMARY);
        char lines[2][64];
        const uint8_t n = wrapText(canvas, LampFonts::body(), name, 170, lines);
        size_t shown = 0;
        for (uint8_t i = 0; i < n; ++i) shown += strlen(lines[i]) + 1;
        if (n == 1) {
            text(canvas, LampFonts::body(), lines[0], 120, 174, T::TEXT_PRIMARY);
            return;
        }
        text(canvas, LampFonts::body(), lines[0], 120, 168, T::TEXT_PRIMARY);
        if (shown < strlen(name)) strncat(lines[1], " …", sizeof(lines[1]) - strlen(lines[1]) - 1);
        textFit(canvas, LampFonts::body(), lines[1], 120, 190, 150, T::TEXT_PRIMARY);
    }

    // Нижній рядок показує по черзі все, що зараз має значення
    inline void drawClimateFooter(LGFX_Sprite& canvas, AppState& state, uint32_t now, uint16_t accent) {
        enum Item : uint8_t { WEATHER, SLEEP, OFFLINE, LIGHT };
        Item items[4];
        uint8_t n = 0;
        const uint16_t sleep_min = state.getSleepTimerRemainingMin();
        if (state.outdoor_temp < 900.0f && hasRoomClimate(state)) items[n++] = WEATHER;
        if (sleep_min > 0)                                        items[n++] = SLEEP;
        if (!state.oracle_online && state.onboarded)              items[n++] = OFFLINE;
        if (n == 0)                                               items[n++] = LIGHT;

        constexpr int Y = 194;
        char buf[96];
        switch (items[(now / 5000UL) % n]) {
            case WEATHER: {
                const Sky sky = skyFromText(state.outdoor_desc);
                char t[16];
                formatTemp(t, sizeof(t), state.outdoor_temp, false);
                snprintf(buf, sizeof(buf), "%s, %s", t, skyWord(sky));
                canvas.setFont(LampFonts::body());
                const int w = canvas.textWidth(buf);
                skyIcon(canvas, sky, 120.0f - w * 0.5f - 6.0f, (float)Y);
                text(canvas, LampFonts::body(), buf, 131, Y - 1, T::TEXT_PRIMARY);
                break;
            }
            case SLEEP:
                snprintf(buf, sizeof(buf), "Сон через %u хв", (unsigned)sleep_min);
                text(canvas, LampFonts::body(), buf, 120, Y - 1, accent);
                break;
            case OFFLINE:
                text(canvas, LampFonts::body(), state.wifi_connected ? "Немає сервера" : "Немає Wi-Fi", 120, Y - 1, T::ACCENT_AMBER);
                break;
            case LIGHT:
                text(canvas, LampFonts::body(), getLightModeName(state.light_mode), 120, Y - 1, T::TEXT_PRIMARY);
                break;
        }
    }

    // «Жива аура»: світіння дихає в тон музики або поточного медіа
    struct ClimateGlow { Gfx::Tone center, edge; uint16_t accent; };
    inline ClimateGlow climateGlow(const AppState& state, uint32_t now) {
        if (state.climate_bg_style != 1) return {{38, 32, 27}, {5, 4, 4}, T::ACCENT_AMBER};
        float r = state.ambi_r, g = state.ambi_g, b = state.ambi_b;
        if (r + g + b < 12.0f) { r = 54; g = 48; b = 44; }
        const float f = 0.40f + 0.07f * sinf((float)now * 0.0015f);
        return {{r * f, g * f, b * f}, {r * 0.07f, g * 0.07f, b * 0.07f},
                Gfx::pack((uint8_t)min(255.0f, r * 0.7f + 90.0f), (uint8_t)min(255.0f, g * 0.7f + 90.0f), (uint8_t)min(255.0f, b * 0.7f + 90.0f))};
    }

    // Усе, крім світіння й секунд
    inline void drawClimateText(LGFX_Sprite& canvas, AppState& state, uint32_t now, uint16_t accent) {
        // Дата
        char buf[48];
        if (state.time_synced) {
            static const char* const DAYS[7] = {"неділя", "понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота"};
            static const char* const MONTHS[12] = {"січня", "лютого", "березня", "квітня", "травня", "червня",
                                                   "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"};
            const time_t t = time(nullptr);
            struct tm tm_info;
            localtime_r(&t, &tm_info);
            snprintf(buf, sizeof(buf), "%s, %d %s", DAYS[constrain(tm_info.tm_wday, 0, 6)], tm_info.tm_mday, MONTHS[constrain(tm_info.tm_mon, 0, 11)]);
        } else {
            snprintf(buf, sizeof(buf), "%s", state.wifi_connected ? "синхронізую час" : "без мережі");
        }
        text(canvas, LampFonts::small(), buf, 120, 46, accent);
        if (state.dnd_mode) moon(canvas, 120.0f, 26.0f, T::TEXT_SECONDARY, Gfx::pack(12, 10, 9));

        // Час
        char t_buf[10];
        state.getTimeString(t_buf, sizeof(t_buf));
        text(canvas, LampFonts::clock(), state.time_synced ? t_buf : "--:--", 120, 90, T::TEXT_PRIMARY);

        // Подія: щоп'ятнадцять секунд на 5 с, а коли вже скоро, то постійно
        char ev_name[sizeof(state.cal_summary)], ev_time[sizeof(state.cal_time)];
        portENTER_CRITICAL(&state.mux);
        const bool has_event = state.cal_active, soon = state.cal_is_soon;
        memcpy(ev_name, state.cal_summary, sizeof(ev_name));
        memcpy(ev_time, state.cal_time, sizeof(ev_time));
        portEXIT_CRITICAL(&state.mux);
        if (has_event && (soon || (now / 5000UL) % 3 == 2)) {
            drawClimateEvent(canvas, ev_time, ev_name, soon);
            return;
        }

        // Показники: лише ті, що справді є
        struct Metric { char value[16]; const char* label; uint16_t color; };
        Metric m[3];
        uint8_t n = 0;
        if (hasRoomClimate(state)) {
            formatTemp(m[n].value, sizeof(m[n].value), state.temperature, true);
            m[n].label = "вдома";
            m[n++].color = T::TEXT_PRIMARY;
        } else if (state.outdoor_temp < 900.0f) {
            formatTemp(m[n].value, sizeof(m[n].value), state.outdoor_temp, false);
            m[n].label = "надворі";
            m[n++].color = T::TEXT_PRIMARY;
        }
        if (state.sht_connected) {
            snprintf(m[n].value, sizeof(m[n].value), "%.0f%%", (float)state.humidity);
            m[n].label = "вологість";
            m[n++].color = T::ACCENT_COOL;
        }
        if (state.pressure_valid) {
            snprintf(m[n].value, sizeof(m[n].value), "%.0f", (float)state.pressure);
            const float d = state.pressure_diff;
            m[n].label = d > 0.35f ? "мм ↑" : (d < -0.35f ? "мм ↓" : "мм");
            m[n++].color = d <= -0.5f ? T::ACCENT_WARM : (d >= 0.5f ? T::ACCENT_SUCCESS : T::TEXT_PRIMARY);
        }
        if (n == 0) {
            text(canvas, LampFonts::small(), "Датчики не відповідають", 120, 146, T::TEXT_SECONDARY);
        }
        // Однакові проміжки між стовпчиками, а не між їхніми центрами: ширина в них різна
        int w[3] = {0}, total = 0;
        for (uint8_t i = 0; i < n; ++i) {
            canvas.setFont(LampFonts::metric());
            w[i] = canvas.textWidth(m[i].value);
            canvas.setFont(LampFonts::small());
            w[i] = max(w[i], (int)canvas.textWidth(m[i].label));
            total += w[i];
        }
        const int gap = n == 3 ? 14 : 30;
        int x = 120 - (total + gap * (n - 1)) / 2;
        for (uint8_t i = 0; i < n; ++i) {
            text(canvas, LampFonts::metric(), m[i].value, x + w[i] / 2, 141, m[i].color);
            text(canvas, LampFonts::small(), m[i].label, x + w[i] / 2, 162, T::TEXT_SECONDARY);
            x += w[i] + gap;
        }

        drawClimateFooter(canvas, state, now, accent);
    }

    // glow_map запам'ятовує, де видно саме світіння: наступні кадри міняють лише його й секунди
    inline void drawClimate(LGFX_Sprite& canvas, AppState& state, uint32_t now, uint8_t* glow_map = nullptr) {
        const ClimateGlow glow = climateGlow(state, now);
        Gfx::aura(canvas, glow.center, glow.edge);
        drawClimateText(canvas, state, now, glow.accent);
        if (glow_map) Gfx::auraVisible((const uint16_t*)canvas.getBuffer(), glow_map);
        drawBezel(canvas, currentSecond(state), glow.accent);
    }

    // Нижній рядок і подія змінюють одне одного щоп'ять секунд; про решту скаже ui_force_dirty
    inline uint32_t climateTextKey(uint32_t now) { return now / 5000UL; }

    // ======================================================================== Екран 2: жива заставка

    // Аналоговий годинник, поки власної заставки ще немає
    inline void drawAnalogClock(LGFX_Sprite& canvas, AppState& state, uint32_t now) {
        Gfx::aura(canvas, {46, 36, 29}, {6, 5, 4});
        drawBezel(canvas);
        float h = 10.0f, m = 9.0f, s = (float)(now % 60000UL) / 1000.0f;
        if (state.time_synced) {
            const time_t t = time(nullptr);
            struct tm tm_info;
            localtime_r(&t, &tm_info);
            static int s_sec = -1;
            static uint32_t s_sec_ms = 0;
            if (tm_info.tm_sec != s_sec) { s_sec = tm_info.tm_sec; s_sec_ms = now; }
            s = (float)tm_info.tm_sec + min(0.99f, (float)(now - s_sec_ms) / 1000.0f);
            m = (float)tm_info.tm_min + s / 60.0f;
            h = (float)(tm_info.tm_hour % 12) + m / 60.0f;
        }
        auto hand = [&](float turns, float tail, float len, float w0, float w1, uint16_t col) {
            const float a = turns * 6.2831853f, c = sinf(a), k = -cosf(a);
            Gfx::line(canvas, Gfx::CX - c * tail + 1.5f, Gfx::CY - k * tail + 3.0f, Gfx::CX + c * len + 1.5f, Gfx::CY + k * len + 3.0f, w0, w1, T::BG_PRIMARY, 90);
            Gfx::line(canvas, Gfx::CX - c * tail, Gfx::CY - k * tail, Gfx::CX + c * len, Gfx::CY + k * len, w0, w1, col);
        };
        hand(h / 12.0f, 0.0f, 54.0f, 8.0f, 7.0f, T::TEXT_PRIMARY);
        hand(m / 60.0f, 0.0f, 86.0f, 6.0f, 5.0f, T::TEXT_PRIMARY);
        hand(s / 60.0f, 20.0f, 96.0f, 2.4f, 1.6f, T::ACCENT_WARM);
        Gfx::disc(canvas, Gfx::CX, Gfx::CY, 6.5f, T::ACCENT_WARM);
        Gfx::disc(canvas, Gfx::CX, Gfx::CY, 2.0f, T::BG_PRIMARY);
    }

    inline void drawLivingGif(LGFX_Sprite& canvas, AppState& state, uint32_t now, bool has_frames) {
        if (!has_frames) {
            drawAnalogClock(canvas, state, now);
            return;
        }

        if (state.saver_show_clock && state.saver_clock_mode < 2) {
            char t_str[10], buf[40];
            state.getTimeString(t_str, sizeof(t_str));
            if (state.saver_clock_mode == 0) {
                char deg[16] = "";
                if (hasRoomClimate(state))             formatTemp(deg, sizeof(deg), state.temperature, true);
                else if (state.outdoor_temp < 900.0f)  formatTemp(deg, sizeof(deg), state.outdoor_temp, false);
                snprintf(buf, sizeof(buf), deg[0] ? "%s   %s" : "%s", t_str, deg);
                Gfx::roundRect(canvas, 60, 19, 120, 26, 13.0f, T::BG_PRIMARY, 175);
                text(canvas, LampFonts::body(), buf, 120, 31, T::TEXT_PRIMARY);
            } else {
                Gfx::roundRect(canvas, 82, 187, 76, 26, 13.0f, T::BG_PRIMARY, 175);
                text(canvas, LampFonts::body(), t_str, 120, 199, T::TEXT_PRIMARY);
            }
        }

        const uint16_t rem = state.getMediaRemainingMin();
        if (rem > 0 && state.saver_clock_mode != 2) drawMediaTimer(canvas, state.saver_clock_mode == 1 ? 32 : 196, rem);
    }

    // ======================================================================== Екран 3: Telegram і Spotify

    inline void drawTelegram(LGFX_Sprite& canvas, AppState& state, uint32_t now) {
        static const Gfx::Ring s_ring(Gfx::CX, Gfx::CY, 116.0f, 4.0f);
        char sender[sizeof(InboxMessage::sender)], msg[sizeof(InboxMessage::text)], at[8];
        state.getTelegramData(sender, sizeof(sender), msg, sizeof(msg), at, sizeof(at));

        Gfx::aura(canvas, {50, 34, 27}, {5, 4, 3});
        s_ring.fill(canvas, T::ACCENT_WARM, (uint8_t)(70.0f + ScreenPace::pulse(state, now) * 185.0f));

        // Конверт
        Gfx::roundRect(canvas, 106, 24, 28, 20, 4.0f, T::ACCENT_WARM);
        Gfx::line(canvas, 109, 28, 119.5f, 36, 2.0f, 2.0f, T::BG_SURFACE);
        Gfx::line(canvas, 119.5f, 36, 130, 28, 2.0f, 2.0f, T::BG_SURFACE);

        char head[56];
        snprintf(head, sizeof(head), at[0] && at[0] != '-' ? "%s, %s" : "%s", sender, at);
        textFit(canvas, LampFonts::small(), head, 120, 61, 170, T::ACCENT_WARM);

        constexpr uint8_t PER_PAGE = 4;
        constexpr int STEP = 23;
        // Нове повідомлення завжди починається з першої сторінки. На рядки ділимо його один раз: це найдовша робота в кадрі
        static char lines[12][64];
        static uint8_t n = 0;
        static uint32_t s_hash = 0, s_start = 0;
        uint32_t h = 5381;
        for (const char* p = msg; *p; ++p) h = ((h << 5) + h) + (uint8_t)*p;
        if (h != s_hash) { s_hash = h; s_start = now; n = wrapText(canvas, LampFonts::body(), msg, 184, lines); }
        const uint8_t pages = n ? (n + PER_PAGE - 1) / PER_PAGE : 1;
        const uint8_t page = ((now - s_start) / 4000UL) % pages;
        const uint8_t first = page * PER_PAGE, count = min((int)PER_PAGE, (int)n - (int)first);
        const int top = 123 - ((int)count - 1) * STEP / 2;
        for (uint8_t i = 0; i < count; ++i) text(canvas, LampFonts::body(), lines[first + i], 120, top + i * STEP, T::TEXT_PRIMARY);

        if (pages > 1) for (uint8_t i = 0; i < pages; ++i) {
            Gfx::disc(canvas, 120.0f + ((float)i - (pages - 1) * 0.5f) * 10.0f, 177.0f, i == page ? 2.8f : 1.8f, i == page ? T::ACCENT_WARM : T::BORDER_ACTIVE);
        }
        text(canvas, LampFonts::small(), "Торкнись кришки", 120, 197, T::TEXT_SECONDARY);
    }

    // Платівка без обкладинки: темний диск і теракотове «яблуко»
    inline void drawDefaultVinyl(LGFX_Sprite& vinyl) {
        vinyl.fillScreen(TFT_BLACK);
        vinyl.fillCircle(68, 68, 67, Gfx::pack(20, 17, 15));
        for (int r = 32; r < 66; r += 3) vinyl.drawCircle(68, 68, r, (r % 9 == 2) ? Gfx::pack(52, 46, 41) : Gfx::pack(32, 28, 25));
        vinyl.fillSmoothCircle(68, 68, 27, T::ACCENT_WARM);
        vinyl.fillSmoothCircle(68, 68, 19, Gfx::pack(206, 108, 80));
        vinyl.fillSmoothRoundRect(76, 47, 14, 5, 2, T::TEXT_PRIMARY);     // мітка, за якою видно обертання
        vinyl.fillSmoothCircle(68, 68, 4, Gfx::pack(20, 17, 15));
    }

    constexpr float    LABEL_R = 54.0f;                              // наклейка з обкладинкою посеред диска
    constexpr uint16_t VINYL_BLACK = HallmarkTheme::rgb(14, 12, 11);

    // Кладе на диск платівку пісні або темну, якщо обкладинки немає; байти одразу в порядку, якого чекає spinDisc
    inline void putDisc(LGFX_Sprite& vinyl, const uint16_t* disc) {
        uint16_t* px = (uint16_t*)vinyl.getBuffer();
        if (!px) return;
        if (!disc) {
            drawDefaultVinyl(vinyl);
            disc = px;
        }
        constexpr int D = Config::VINYL_DIAMETER;
        const uint32_t dark = Gfx::wide(VINYL_BLACK);
        for (int y = 0, i = 0; y < D; ++y) for (int x = 0; x < D; ++x, ++i) {
            // Темний обідок наклейки одразу на диску: він однаковий під будь-яким кутом
            const float dx = (float)x - (D - 1) * 0.5f, dy = (float)y - (D - 1) * 0.5f, d2 = dx * dx + dy * dy;
            const uint16_t c = __builtin_bswap16(disc[i]);
            if (d2 < (LABEL_R - 3.0f) * (LABEL_R - 3.0f)) px[i] = c;
            else px[i] = __builtin_bswap16(Gfx::store(Gfx::lerp(Gfx::wide(c), dark, (uint32_t)(constrain(sqrtf(d2) - LABEL_R + 1.6f, 0.0f, 1.0f) * 32.0f))));
        }
    }

    constexpr float VINYL_X = 119.5f;
    constexpr float VINYL_Y = 82.0f;

    /**
     * Нерухоме під платівкою: чорний диск із канавками, відблиск і доріжка прогресу. Світло падає з одного боку,
     * тож відблиск стоїть, а крутиться лише наклейка. Лягає на тло один раз, а не в кожному кадрі.
     */
    inline const Gfx::Mask& vinylBase() {
        static Gfx::Mask m;
        constexpr float EDGE = 69.5f, TRACK = 72.0f, TRACK_HALF = 1.7f;
        if (!m.px) Gfx::buildMask(m, 9600, [](float x, float y, Gfx::MaskPx& q) {
            const float dx = x - VINYL_X, dy = y - VINYL_Y, d2 = dx * dx + dy * dy;
            if (d2 < (LABEL_R - 2.0f) * (LABEL_R - 2.0f) || d2 > (TRACK + 3.0f) * (TRACK + 3.0f)) return false;
            const float r = sqrtf(d2);
            q.alpha = Gfx::coverage(0.5f + EDGE - r);
            q.tag = VINYL_BLACK;
            if (q.alpha == 255 && r > LABEL_R + 1.0f && r < EDGE - 2.5f) {
                const float side = cosf(atan2f(dy, dx) + 0.72f), shine = side * side * side * side * side * side;
                const float groove = 0.5f + 0.5f * cosf((r - LABEL_R) * 1.75f);             // кілька доріжок
                const float v = 6.0f * groove + shine * (16.0f + 20.0f * groove);
                const int dither = (((int)x * 5 + (int)y * 3) & 7) - 3;
                q.tag = Gfx::pack((uint8_t)constrain(14.0f + v + dither, 0.0f, 255.0f), (uint8_t)constrain(12.0f + v * 0.95f + dither * 0.5f, 0.0f, 255.0f),
                                  (uint8_t)constrain(11.0f + v * 0.9f + dither, 0.0f, 255.0f));
            } else if (q.alpha < 255) {
                const uint8_t track = (uint8_t)((Gfx::coverage(0.5f + TRACK_HALF - fabsf(r - TRACK)) * 120) >> 8);
                if (track > q.alpha) { q.alpha = track; q.tag = T::BG_PRIMARY; }
            }
            return true;
        });
        return m;
    }

    struct CoverColors { float c[3][3]; };

    // Кольори обкладинки: goal належать цій пісні, now плавно до них ідуть
    struct CoverPaint { CoverColors now, goal; bool settled; };

    inline const CoverPaint& coverPaint(AppState& state, uint32_t now) {
        constexpr float FADE_MS = 700.0f;
        static const CoverColors GRAPHITE = {{{54, 48, 44}, {38, 34, 32}, {78, 66, 54}}};
        static CoverPaint s_paint = {GRAPHITE, GRAPHITE, true};
        static CoverColors s_from = GRAPHITE;
        static uint32_t s_since = 0;
        const SpotifyTrackInfo& sp = state.spotify;

        CoverColors goal = s_paint.goal;
        if (sp.ambi_r || sp.ambi_g || sp.ambi_b) {
            const float p[3] = {(float)sp.ambi_r, (float)sp.ambi_g, (float)sp.ambi_b};
            const float q[3] = {(float)sp.ambi2_r, (float)sp.ambi2_g, (float)sp.ambi2_b};
            const float a[3] = {(float)sp.ambi3_r, (float)sp.ambi3_g, (float)sp.ambi3_b};
            const bool has2 = q[0] + q[1] + q[2] > 0, has3 = a[0] + a[1] + a[2] > 0;
            for (int i = 0; i < 3; ++i) {
                goal.c[0][i] = p[i];
                goal.c[1][i] = has2 ? q[i] : p[i] * 0.7f;
                goal.c[2][i] = has3 ? a[i] : p[i] * 0.85f;
            }
        } else if (!sp.isSwitchingOptimistic(now) && sp.track_id[0] == '\0') {
            goal = GRAPHITE;
        }
        if (memcmp(&goal, &s_paint.goal, sizeof(goal)) != 0) {
            s_from = s_paint.now;
            s_paint.goal = goal;
            s_since = now;
        }
        const float t = constrain((float)(now - s_since) / FADE_MS, 0.0f, 1.0f), k = t * t * (3.0f - 2.0f * t);
        for (int c = 0; c < 3; ++c) for (int i = 0; i < 3; ++i) s_paint.now.c[c][i] = s_from.c[c][i] + (goal.c[c][i] - s_from.c[c][i]) * k;
        s_paint.settled = t >= 1.0f;
        return s_paint;
    }

    // Темна обкладинка не повинна робити індикатори невидимими
    inline uint16_t vivid(const float (&c)[3], float min_peak, float lift = 0.0f) {
        const float peak = max(1.0f, max(c[0], max(c[1], c[2])));
        const float k = max(1.0f, min_peak / peak);
        auto f = [&](float v) { v *= k; return (uint8_t)constrain(v + (255.0f - v) * lift, 0.0f, 255.0f); };
        return Gfx::pack(f(c[0]), f(c[1]), f(c[2]));
    }

    /**
     * Аура обкладинки: три кольори, розведені по полю з м'яким затемненням під текстом. Ваги рахуються один раз у PSRAM.
     * Новий фон малюється частинами за кілька кадрів і лише тоді плавно змінює попередній: жоден кадр не чекає на весь фон.
     */
    class CoverAura {
        struct Cell { uint8_t w1, w2, w3; int8_t dither; };
        static constexpr int ROWS = 48;                             // стільки рядків нового фону малюємо за кадр
        Cell*         lut = nullptr;
        Gfx::Backdrop picture;
        uint16_t*     work = nullptr;                               // буфер, у якому росте новий фон
        int           row = 0;
        uint16_t      base = 0;                                     // скільки пікселів vinylBase() уже лягло
        uint8_t       goal[9] = {0};

        void buildLut() {
            lut = (Cell*)ps_malloc(240 * 240 * sizeof(Cell));
            if (!lut) return;
            static const uint8_t BAYER[4][4] = {{0, 8, 2, 10}, {12, 4, 14, 6}, {3, 11, 1, 9}, {15, 7, 13, 5}};
            for (int y = 0; y < 240; ++y) for (int x = 0; x < 240; ++x) {
                Cell& c = lut[y * 240 + x];
                const float dx = (float)x - VINYL_X, dy = (float)y - VINYL_Y, sy = (float)y - Gfx::CY;
                if (dx * dx + sy * sy >= 14500.0f) { c = {0, 0, 0, 0}; continue; }
                const float fade = constrain((sqrtf(dx * dx + dy * dy) - 66.0f) / 88.0f, 0.0f, 1.0f);
                float halo = 0.84f - fade * 0.46f;
                if (y > 148) {                                      // тінь під назвою й виконавцем
                    const float ty = constrain((float)(y - 148) / 30.0f, 0.0f, 1.0f);
                    halo *= 1.0f - 0.52f * ty * ty * (3.0f - 2.0f * ty);
                }
                const float u = (float)x / 239.0f, v = (float)y / 239.0f * 0.45f;
                c.w1 = (uint8_t)((1.0f - u) * (1.0f - v) * halo * 255.0f);
                c.w2 = (uint8_t)(u * (1.0f - v) * halo * 255.0f);
                c.w3 = (uint8_t)(v * halo * 255.0f);
                c.dither = (int8_t)(((int)BAYER[y & 3][x & 3] - 8) >> 1);
            }
        }

        void paint(int from, int to) {
            for (int i = from * 240; i < to * 240; ++i) {
                const Cell& c = lut[i];
                if ((c.w1 | c.w2 | c.w3) == 0) { work[i] = 0; continue; }
                const int r = ((goal[0] * c.w1 + goal[3] * c.w2 + goal[6] * c.w3) >> 8) + c.dither;
                const int g = ((goal[1] * c.w1 + goal[4] * c.w2 + goal[7] * c.w3) >> 8) + (c.dither >> 1);
                const int b = ((goal[2] * c.w1 + goal[5] * c.w2 + goal[8] * c.w3) >> 8) + c.dither;
                work[i] = __builtin_bswap16(Gfx::pack((uint8_t)constrain(r, 0, 255), (uint8_t)constrain(g, 0, 255), (uint8_t)constrain(b, 0, 255)));
            }
            const Gfx::Mask& m = vinylBase();
            if (from == 0) base = 0;
            for (; base < m.count && m.px[base].idx < to * 240; ++base) Gfx::blend(work + m.px[base].idx, m.px[base].tag, m.px[base].alpha);
        }

    public:
        // Щокадру. covered: фон зараз закрито обкладинкою, тож новий стає на місце без переходу
        void prepare(const CoverColors& colors, uint32_t now, bool covered) {
            if (!lut) buildLut();
            if (!lut) return;
            uint8_t want[9];
            for (int i = 0; i < 9; ++i) want[i] = (uint8_t)constrain(colors.c[i / 3][i % 3], 0.0f, 255.0f);
            if ((picture.empty() && !work) || memcmp(want, goal, sizeof(want)) != 0) {
                memcpy(goal, want, sizeof(want));
                work = picture.begin(now);
                row = 0;
            }
            if (!work) return;
            const int to = picture.empty() ? 240 : min(240, row + ROWS);
            paint(row, to);
            row = to;
            if (row == 240) {
                work = nullptr;
                picture.show(now, covered ? 0 : 700);
            }
        }

        void draw(LGFX_Sprite& canvas, uint32_t now, const Gfx::Hole& hole, int rows = Gfx::W) {
            if (!picture.empty()) { picture.draw(canvas, now, hole, rows); return; }
            canvas.fillScreen(T::BG_PRIMARY);
            const Gfx::Mask& m = vinylBase();
            uint16_t* buf = (uint16_t*)canvas.getBuffer();
            for (uint16_t i = 0; buf && i < m.count; ++i) Gfx::blend(buf + m.px[i].idx, m.px[i].tag, m.px[i].alpha);
        }

        bool still() const { return !picture.empty() && !picture.fading(); }
        uint32_t version() const { return picture.version(); }
        bool settled() const { return !work && !picture.fading(); }          // новий фон не росте й не проступає
    };

    /**
     * Низ екрана музики: назва, виконавець і час. Змінюється раз на секунду, тож решту кадрів цих рядків не чіпаємо.
     * Буферів кадру два, тому для кожного пам'ятаємо, який саме низ у ньому лежить.
     */
    class Footer {
    public:
        static constexpr int TOP = 160;                             // нижче платівка й тонарм не сягають

        struct Look {
            uint32_t picture = 0;
            Line     lines[3];
            bool operator==(const Look& o) const { return picture == o.picture && lines[0] == o.lines[0] && lines[1] == o.lines[1] && lines[2] == o.lines[2]; }
        };

        // Новий вигляд цього кадру. true: у буфері вже лежить саме він
        bool begin(const void* buf, const Look& now, bool still) {
            const bool same = still && look == now;
            if (!same) { look = now; ++version; settled = false; }
            else settled = true;
            return same && held(buf) && under_version == version;
        }

        // Після написів, до «світлового моста»: запам'ятовує, що під ним. nullptr, поки низ ще змінюється
        const uint16_t* keep(uint16_t* buf, const Gfx::Mask& bridge) {
            if (!settled) return nullptr;
            if (!under) under = (uint16_t*)ps_malloc((size_t)bridge.count * 2);
            if (!under) return nullptr;
            if (under_version != version) {
                for (uint16_t i = 0; i < bridge.count; ++i) under[i] = buf[bridge.px[i].idx];
                under_version = version;
            }
            if (!held(buf)) {
                Page& p = pages()[pages()[0].buf == nullptr || pages()[0].buf == buf ? 0 : 1];
                p.buf = buf;
                p.version = version;
            }
            return under;
        }
        const uint16_t* kept() const { return under; }

        // У цьому буфері намальовано щось інше
        static void forget(const void* buf) { for (int i = 0; i < 2; ++i) if (pages()[i].buf == buf) pages()[i] = Page(); }

    private:
        struct Page { const void* buf = nullptr; uint32_t version = 0; };
        static Page* pages() { static Page s_pages[2]; return s_pages; }
        bool held(const void* buf) const {
            for (int i = 0; i < 2; ++i) if (pages()[i].buf == buf && pages()[i].version == version) return true;
            return false;
        }

        Look      look;
        uint16_t* under = nullptr;
        uint32_t  version = 1, under_version = 0;
        bool      settled = false;
    };

    // Промені еквалайзера навколо платівки. Унизу, де назва треку, їх немає.
    inline void drawEqualizer(LGFX_Sprite& canvas, const SpotifyTrackInfo& sp, uint16_t low, uint16_t high, uint32_t now) {
        constexpr int BARS = 60;
        constexpr float R0 = 77.0f, R1 = 90.0f;
        static Gfx::Mask s_mask;
        static float s_env[BARS];
        if (!s_mask.px) {
            Gfx::buildMask(s_mask, 4200, [](float x, float y, Gfx::MaskPx& q) {
                const float dx = x - VINYL_X, dy = y - VINYL_Y, d2 = dx * dx + dy * dy;
                if (d2 < (R0 - 1) * (R0 - 1) || d2 > (R1 + 1) * (R1 + 1)) return false;
                const float r = sqrtf(d2), a = Gfx::clockAngle(dx, dy) * BARS;
                const int i = (int)(a + 0.5f);
                q.alpha = Gfx::coverage(0.5f + 1.25f - fabsf(a - (float)i) * (6.2831853f / BARS) * r);
                q.tag = (uint16_t)(i % BARS);
                q.radial = (uint8_t)constrain((r - R0) * 16.0f, 0.0f, 255.0f);
                return true;
            });
            for (int i = 0; i < BARS; ++i) {
                const float off = fabsf((float)i / BARS - 0.5f);           // 0 = рівно внизу
                s_env[i] = constrain((off - 0.14f) / 0.10f, 0.0f, 1.0f);
            }
        }
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf || !s_mask.px) return;

        const float speed = (sp.bpm >= 60 && sp.bpm <= 200) ? sp.bpm / 120.0f : 1.0f;
        const float energy = sp.energy > 0 ? 0.55f + (float)sp.energy * 0.0055f : 0.85f;
        const float t = (float)(now % 6283185UL) * 0.001f;
        int16_t len[BARS];
        uint16_t col[BARS];
        for (int i = 0; i < BARS; ++i) {
            const float rad = (float)i * (6.2831853f / BARS);
            float v = 0.12f;
            if (sp.playing) {
                const float w = sinf(rad * 3.0f + t * 7.0f * speed) * 0.5f + sinf(rad * 7.0f - t * 4.3f * speed) * 0.3f + sinf(rad * 11.0f + t * 9.1f) * 0.2f;
                v = constrain((w + 1.0f) * 0.5f * energy, 0.1f, 1.0f);
            }
            len[i] = s_env[i] <= 0.0f ? -32 : (int16_t)(v * s_env[i] * (R1 - R0) * 16.0f);
            col[i] = Gfx::mix(low, high, (uint8_t)(v * 255.0f));
        }
        const uint8_t strength = sp.playing ? 255 : 110;
        for (uint16_t i = 0; i < s_mask.count; ++i) {
            const Gfx::MaskPx& q = s_mask.px[i];
            const int k = constrain((int)len[q.tag] - (int)q.radial + 8, 0, 16);
            if (k) Gfx::blend(buf + q.idx, col[q.tag], (uint8_t)((q.alpha * k * strength) >> 12));
        }
    }

    constexpr float ARM_X = 197.0f, ARM_Y = 45.0f, ARM_LEN = 77.0f;

    // Тонарм справді обертається навколо своєї осі: кут рахується з радіуса доріжки
    inline float tonearmAngle(float engaged, float track_frac) {
        constexpr float DX = VINYL_X - ARM_X, DY = VINYL_Y - ARM_Y, LEN = ARM_LEN;
        const float dist2 = DX * DX + DY * DY;
        const float to_center = atan2f(DY, DX);
        const float groove = 65.0f - track_frac * 11.0f;   // доріжки між краєм диска й обкладинкою
        const float on = to_center - acosf(constrain((dist2 + LEN * LEN - groove * groove) / (2.0f * sqrtf(dist2) * LEN), -1.0f, 1.0f));
        constexpr float PARKED = 1.47f;
        return PARKED + (on - PARKED) * engaged;
    }

    inline void drawTonearm(LGFX_Sprite& canvas, float a, uint16_t accent) {
        constexpr float PX = ARM_X, PY = ARM_Y, LEN = ARM_LEN;
        const float c = cosf(a), s = sinf(a);
        const float hx = PX + c * (LEN - 13.0f), hy = PY + s * (LEN - 13.0f);
        const float nx = hx + cosf(a + 0.42f) * 13.0f, ny = hy + sinf(a + 0.42f) * 13.0f;
        const uint16_t steel = Gfx::pack(214, 206, 196), dark = Gfx::pack(38, 34, 31);

        Gfx::line(canvas, PX + 2, PY + 4, hx + 2, hy + 4, 3.0f, 3.0f, T::BG_PRIMARY, 90);
        Gfx::line(canvas, PX, PY, PX - c * 15.0f, PY - s * 15.0f, 7.0f, 9.0f, dark);
        Gfx::line(canvas, PX, PY, hx, hy, 3.2f, 2.6f, steel);
        Gfx::line(canvas, hx, hy, nx, ny, 5.0f, 7.0f, accent);
        Gfx::disc(canvas, PX, PY, 8.5f, dark);
        Gfx::circle(canvas, PX, PY, 7.5f, 1.6f, steel);
        Gfx::disc(canvas, PX, PY, 2.4f, steel);
    }

    // Поки грає пісня, тонарм іде за доріжкою так повільно, що перемальовувати його в кожному кадрі немає сенсу
    class Tonearm {
        static constexpr float STEP = 0.002f;                       // десята частка пікселя на кінці голки
        Gfx::Decal decals[2] = {{118, 14, 226, 142, 3200}, {118, 14, 226, 142, 3200}};
        uint8_t  shown = 0, phase = 0;
        float    angle[2] = {-9.0f, -9.0f};
        uint16_t color[2] = {0, 0}, last_accent = 0;

    public:
        // Готує наступний малюнок у ще порожньому кадрі. scratch: чи можна зараз псувати верх буфера
        void prepare(LGFX_Sprite& canvas, float a, uint16_t accent, bool scratch) {
            uint16_t* buf = (uint16_t*)canvas.getBuffer();
            const bool steady = accent == last_accent;
            last_accent = accent;
            if (!scratch || !steady || !buf || !decals[0].ready() || !decals[1].ready()) { phase = 0; return; }
            const uint8_t next = shown ^ 1;
            if (phase == 1 && color[next] == accent) {
                decals[next].onBlack(buf, [&] { drawTonearm(canvas, angle[next], accent); });
                shown = next;
                phase = 0;
            } else if (color[shown] != accent || fabsf(angle[shown] - a) > STEP) {
                angle[next] = a;
                color[next] = accent;
                decals[next].onWhite(buf, [&] { drawTonearm(canvas, a, accent); });
                phase = 1;
            }
        }

        void draw(LGFX_Sprite& canvas, float a, uint16_t accent) const {
            if (color[shown] == accent && fabsf(angle[shown] - a) < STEP * 2.0f) decals[shown].draw((uint16_t*)canvas.getBuffer());
            else drawTonearm(canvas, a, accent);
        }

        bool settled(float a, uint16_t accent) const {
            return !decals[0].ready() || !decals[1].ready() || (phase == 0 && color[shown] == accent && fabsf(angle[shown] - a) <= STEP);
        }
    };

    /**
     * Перехід між обкладинкою на весь екран і платівкою.
     * Нова пісня: обкладинка виростає із середини диска, кілька секунд тримається і лягає на нього наклейкою.
     * Доки вона не закриє все, під нею крутиться попередня платівка. У вигляді «Обкладинка» лишається відкритою.
     */
    struct CoverStage {
        static constexpr uint32_t HOLD_MS = 4300, OPEN_MS = 620, CLOSE_MS = 820;
        static constexpr float LABEL_R = ScreenRenderer::LABEL_R, FULL_R = 120.0f;
        const uint16_t* full = nullptr;      // 240×240; nullptr, поки обкладинки цієї пісні немає
        const uint16_t* half = nullptr;      // 120×120
        uint32_t version = 0;                // змінюється разом з обкладинкою
        uint32_t intro_ms = 0;               // коли почали показувати нову пісню
        float    open = 0.0f;                // 0: платівка, 1: обкладинка на весь екран
        float    r = 0.0f;                   // радіус обкладинки, поки вона рухається

        void introduce(uint32_t now) { intro_ms = now ? now : 1; }

        void step(uint32_t now, bool stay_open, bool playing) {
            const bool intro = intro_ms && playing && now - intro_ms < HOLD_MS;
            if (!intro) intro_ms = 0;
            const bool want = full && (stay_open || intro);
            if (want != target) {
                target = want;
                from = open;
                from_r = open > 0.0f ? r : 0.0f;
                moved_ms = now;
            }
            if (!full) { open = 0.0f; return; }
            const float t = constrain((float)(now - moved_ms) / (float)(target ? OPEN_MS : CLOSE_MS), 0.0f, 1.0f);
            const float k = t < 0.5f ? 4.0f * t * t * t : 1.0f - powf(2.0f - 2.0f * t, 3.0f) * 0.5f;
            open = from + ((target ? 1.0f : 0.0f) - from) * k;
            r = from_r + ((target ? FULL_R : LABEL_R) - from_r) * k;
        }

        bool moving() const { return open > 0.0f && open < 1.0f; }
        bool opening() const { return target && open < 1.0f; }
        bool settled() const { return !full || open == (target ? 1.0f : 0.0f); }
        // Чи можна непомітно покласти на диск нову платівку
        bool discFree() const { return open >= 1.0f || (!intro_ms && !opening()); }
        float cy() const { return VINYL_Y + (Gfx::CY - VINYL_Y) * open; }
        // Що обкладинка точно закриває: малювати там інше немає сенсу
        Gfx::Hole hole() const { return moving() ? Gfx::Hole{VINYL_X, cy(), r * 0.99f - 2.0f} : Gfx::Hole{}; }

    private:
        bool     target = false;
        float    from = 0.0f, from_r = 0.0f;
        uint32_t moved_ms = 0;
    };

    // Тінь під назвою: колір самої обкладинки, а не сіра плашка
    inline void shadeCover(uint16_t* buf, const CoverColors& col, float strength) {
        static const uint8_t BAYER[4][4] = {{0, 4, 1, 5}, {6, 2, 7, 3}, {1, 5, 0, 4}, {7, 3, 6, 2}};
        if (!buf) return;
        const float (&c)[3] = col.c[0];
        const uint32_t tint = Gfx::wide(Gfx::pack((uint8_t)(c[0] * 0.15f), (uint8_t)(c[1] * 0.15f), (uint8_t)(c[2] * 0.15f)));
        for (int y = 92; y < Gfx::W; ++y) {
            const float t = constrain((float)(y - 92) / 78.0f, 0.0f, 1.0f);
            const int a = (int)(t * t * (3.0f - 2.0f * t) * strength * 226.0f);
            const int dy = y - 120, chord = (int)sqrtf(max(0.0f, 14400.0f - (float)(dy * dy)));
            uint32_t k[4];
            for (int i = 0; i < 4; ++i) k[i] = (uint32_t)(max(0, a - 4 + BAYER[y & 3][i]) + 4) >> 3;
            if (!(k[0] | k[1] | k[2] | k[3])) continue;
            uint16_t* row = buf + y * Gfx::W;
            for (int x = max(0, 120 - chord); x < min(Gfx::W, 120 + chord); ++x) row[x] = Gfx::store(Gfx::lerp(Gfx::load(row[x]), tint, k[x & 3]));
        }
    }

    // Обкладинка в русі: виростає із середини диска або лягає на нього
    inline void drawMovingCover(LGFX_Sprite& canvas, const CoverStage& stage, const CoverColors& col) {
        const float r = stage.r, cy = stage.cy();
        Gfx::circle(canvas, VINYL_X, cy + 2.0f, r + 1.5f, 5.0f, T::BG_PRIMARY, 110);
        if (r > 84.0f) Gfx::scaleDisc(canvas, stage.full, 240, VINYL_X, cy, r);
        else Gfx::scaleDisc(canvas, stage.half, 120, VINYL_X, cy, r);
        shadeCover((uint16_t*)canvas.getBuffer(), col, stage.open);
    }

    // Відкрита обкладинка разом із тінню складається один раз. Наступна пісня й пауза плавно її змінюють. true: вона вже не змінюється
    inline bool drawOpenCover(LGFX_Sprite& canvas, const CoverStage& stage, const CoverColors& col, bool dimmed, uint32_t now) {
        static Gfx::Backdrop s_picture;
        static CoverColors s_col;
        static uint32_t s_version = 0, s_seen_ms = 0;
        static bool s_dimmed = false;
        const bool arrived = now - s_seen_ms > 250;                  // щойно розкрилася: плавно змінювати нічого
        s_seen_ms = now;
        if (s_picture.empty() || s_version != stage.version || s_dimmed != dimmed || memcmp(&s_col, &col, sizeof(col)) != 0) {
            uint16_t* px = s_picture.begin(now);
            if (!px) px = (uint16_t*)canvas.getBuffer();
            memcpy(px, stage.full, (size_t)Gfx::W * Gfx::W * 2);
            shadeCover(px, col, 1.0f);
            if (dimmed) Gfx::dim(px, 17);
            if (px == (uint16_t*)canvas.getBuffer()) return true;
            s_version = stage.version;
            s_dimmed = dimmed;
            s_col = col;
            s_picture.show(now, arrived ? 0 : 380);
        }
        s_picture.draw(canvas, now);
        return !s_picture.fading();
    }

    inline void drawPauseMark(LGFX_Sprite& canvas, float cy) {
        Gfx::disc(canvas, VINYL_X, cy, 21.0f, T::BG_PRIMARY, 175);
        Gfx::roundRect(canvas, 111, cy - 9.0f, 6, 19, 2.0f, T::TEXT_PRIMARY);
        Gfx::roundRect(canvas, 123, cy - 9.0f, 6, 19, 2.0f, T::TEXT_PRIMARY);
    }

    inline void drawVinylDeck(LGFX_Sprite& canvas, LGFX_Sprite& vinylSprite, AppState& state, float& vinyl_angle, uint32_t now, CoverStage& stage) {
        static const Gfx::Ring s_progress(VINYL_X, VINYL_Y, 72.0f, 3.4f);
        static const Gfx::Ring s_bridge(Gfx::CX, Gfx::CY, 116.5f, 4.5f, (float)Footer::TOP);
        static const Gfx::Ring s_rim(Gfx::CX, Gfx::CY, 117.0f, 3.4f);
        static CoverAura s_aura;
        static Footer s_footer;
        static Tonearm s_tonearm;
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf) return;

        const SpotifyTrackInfo& sp = state.spotify;
        stage.step(now, state.spotify_view == 1, sp.playing);
        const bool covered = stage.open >= 1.0f;
        const bool playing = sp.playing && stage.open <= 0.0f;      // голка чекає, поки платівка ляже на диск
        const bool switching = sp.isSwitchingOptimistic(now);
        const bool has_track = sp.track_id[0] != '\0' || sp.title[0] != '\0';

        const CoverPaint& paint = coverPaint(state, now);
        const CoverColors& col = paint.now;
        const uint16_t accent = vivid(col.c[0], 205.0f, 0.12f);
        const uint16_t accent2 = vivid(col.c[1], 215.0f, 0.2f);
        const uint16_t pastel = vivid(col.c[0], 190.0f, 0.48f);

        const uint32_t pos = state.getLocalSpotifyProgressMs();
        const float frac = sp.duration_ms > 0 ? constrain((float)pos / (float)sp.duration_ms, 0.0f, 1.0f) : 0.0f;

        // Тонарм опускається за 420 мс і паркується за 360 мс
        static float s_arm = 0.0f, s_arm_from = 0.0f;
        static uint32_t s_arm_ms = 0;
        static bool s_arm_target = false;
        if (s_arm_target != playing) {
            s_arm_target = playing;
            s_arm_from = s_arm;
            s_arm_ms = now;
        }
        const float at = constrain((float)(now - s_arm_ms) / (playing ? 420.0f : 360.0f), 0.0f, 1.0f);
        s_arm = s_arm_from + ((playing ? 1.0f : 0.0f) - s_arm_from) * at * at * (3.0f - 2.0f * at);
        state.tonearm_moving = at < 1.0f;
        const float arm = tonearmAngle(s_arm, frac);
        s_tonearm.prepare(canvas, arm, accent, stage.open <= 0.0f && at >= 1.0f);

        // Назва, виконавець, час
        char title[sizeof(sp.title)], artist[sizeof(sp.artist)];
        portENTER_CRITICAL(&state.mux);
        memcpy(title, state.spotify.title, sizeof(title));
        memcpy(artist, state.spotify.artist, sizeof(artist));
        portEXIT_CRITICAL(&state.mux);
        title[sizeof(title) - 1] = artist[sizeof(artist) - 1] = '\0';

        const char *line1 = title, *line2 = artist;
        if (switching) { line1 = "Наступний трек…"; line2 = ""; }
        else if (!has_track) {
            line1 = state.sp_linked ? "Зараз тихо" : "Додай музику";
            line2 = state.sp_linked ? "Торкнись кришки: Play" : "Spotify у веб-студії";
        }
        const bool rest = !sp.playing && !switching;                 // на паузі завмирає все, і назва теж
        Footer::Look low;
        low.lines[0] = smoothMarquee(canvas, line1, 120, 172, 196, T::TEXT_PRIMARY, LampFonts::title(), now, 0, 30.0f, rest);
        low.lines[1] = smoothMarquee(canvas, line2, 120, 193, 176, pastel, LampFonts::small(), now, 1, 26.0f, rest);
        if (has_track && !switching) {
            static Strip s_time;
            char tm[24];
            const uint32_t p = pos / 1000UL, d = sp.duration_ms / 1000UL;
            snprintf(tm, sizeof(tm), "%u:%02u / %u:%02u", (unsigned)(p / 60), (unsigned)(p % 60), (unsigned)(d / 60), (unsigned)(d % 60));
            if (!s_time.holds(LampFonts::small(), tm)) s_time.set(canvas, LampFonts::small(), tm, now);
            low.lines[2] = Line(s_time, (120 - (s_time.width() >> 1)) * 16, 210, 0, Gfx::W, T::TEXT_SECONDARY, 255);
        }

        // Того, що закриє диск або обкладинка, не малюємо
        const Gfx::Hole hole = stage.hole();
        const bool disc_hidden = covered || hole.hides(VINYL_X, VINYL_Y, LABEL_R);
        if (!stage.opening()) s_aura.prepare(paint.goal, now, covered);   // нова обкладинка росте на старому тлі
        low.picture = s_aura.version();
        const bool low_ready = s_footer.begin(buf, low, s_aura.still() && stage.open <= 0.0f);
        if (!covered) {
            s_aura.draw(canvas, now, hole.r > LABEL_R - 1.0f ? hole : Gfx::Hole{VINYL_X, VINYL_Y, LABEL_R - 1.0f}, low_ready ? Footer::TOP : Gfx::W);
            drawEqualizer(canvas, sp, accent, accent2, now);
        }

        // Платівка: обертання за реальним часом, без ривків при пропуску кадрів
        static uint32_t s_last_rot_ms = 0;
        const uint32_t shown = state.frame_ms ? state.frame_ms : now;
        uint32_t dt = s_last_rot_ms ? shown - s_last_rot_ms : 33;
        s_last_rot_ms = shown;
        if (dt > 100) dt = 33;
        if (sp.playing && (playing || stage.opening())) vinyl_angle = fmodf(vinyl_angle + (switching ? 320.0f : 108.0f) * (float)dt / 1000.0f, 360.0f);
        else if (stage.open > 0.0f && !stage.opening()) vinyl_angle = 0.0f;             // обкладинка лягає рівно

        if (!disc_hidden) {
            Gfx::spinDisc(canvas, (const uint16_t*)vinylSprite.getBuffer(), Config::VINYL_DIAMETER, VINYL_X, VINYL_Y, 68.0f, vinyl_angle, hole, LABEL_R);
        }

        // Прогрес треку
        const bool ring_hidden = covered || hole.hides(VINYL_X, VINYL_Y, 78.0f);
        if (!ring_hidden && has_track && frac > 0.0f) {
            s_progress.progress(canvas, frac, accent);
            float x, y;
            s_progress.point(frac, x, y);
            Gfx::disc(canvas, x, y, 4.6f, accent);
            Gfx::disc(canvas, x, y, 2.4f, T::TEXT_PRIMARY);
        }

        if (!covered) s_tonearm.draw(canvas, arm, accent);

        bool cover_still = true;
        if (covered) {
            cover_still = drawOpenCover(canvas, stage, paint.goal, !sp.playing || switching, now);
            s_rim.fill(canvas, T::BG_PRIMARY, 110);
            s_rim.progress(canvas, frac, accent);
        } else if (stage.open > 0.0f) {
            drawMovingCover(canvas, stage, paint.goal);
        }
        if (has_track && !sp.playing) drawPauseMark(canvas, VINYL_Y);

        for (const Line& line : low.lines) line.draw(canvas, 0, low_ready ? Footer::TOP : Gfx::W);

        auto resting = [](const Line& line) { return line.alpha == 255 && line.fade_l <= 0.0f; };
        state.deck_still = rest && resting(low.lines[0]) && resting(low.lines[1]) && paint.settled && stage.settled() && at >= 1.0f && s_aura.settled() &&
                           (covered ? cover_still : s_tonearm.settled(arm, accent));

        // «Світловий міст»: нижня кромка ніби переливається у стрічку під лампою
        if (covered) return;
        const uint16_t* under = low_ready ? s_footer.kept() : (s_footer.keep(buf, s_bridge.pixels()), nullptr);
        const float bass = playing ? 0.72f + 0.28f * sinf((float)now * 0.008f * ((sp.bpm >= 60 && sp.bpm <= 200) ? sp.bpm / 120.0f : 1.0f)) : 0.35f;
        s_bridge.glow(canvas, 0.5f, 0.17f, accent, (uint8_t)(bass * 255.0f), under);
    }

    inline void drawSmartHub(LGFX_Sprite& canvas, LGFX_Sprite& vinylSprite, AppState& state, float& vinyl_angle, uint32_t now, CoverStage& stage) {
        if (state.tg_unread) { Footer::forget(canvas.getBuffer()); drawTelegram(canvas, state, now); }
        else drawVinylDeck(canvas, vinylSprite, state, vinyl_angle, now, stage);
    }

    // ======================================================================== Таймер

    inline void drawTimer(LGFX_Sprite& canvas, AppState& state, uint32_t now) {
        static const Gfx::Ring s_ring(Gfx::CX, Gfx::CY, 110.0f, 7.0f);
        const uint16_t accent = T::ACCENT_WARM;

        if (state.timer_done) {
            const float pulse = (sinf((float)now * 0.004f) + 1.0f) * 0.5f;
            Gfx::aura(canvas, {52 + 40 * pulse, 34 + 22 * pulse, 25 + 14 * pulse}, {6, 5, 4});
            s_ring.fill(canvas, accent, (uint8_t)(130 + 125 * pulse));
            char buf[24];
            snprintf(buf, sizeof(buf), "%u хв минуло", (unsigned)(state.timer_total_ms / 60000UL));
            text(canvas, LampFonts::title(), "Готово!", 120, 104, T::TEXT_PRIMARY);
            text(canvas, LampFonts::body(), buf, 120, 134, T::ACCENT_AMBER);
            text(canvas, LampFonts::small(), "Торкнись, щоб закрити", 120, 168, T::TEXT_SECONDARY);
            return;
        }

        const bool active = state.timer_active, paused = active && state.timer_paused;
        const uint32_t left = active ? state.timerLeftSeconds() : state.timer_min * 60UL;   // до запуску видно обрану тривалість

        const float part = active ? (float)state.timerLeftMs() / (float)state.timer_total_ms : 1.0f;

        Gfx::aura(canvas, {46, 30, 23}, {5, 4, 3});
        s_ring.fill(canvas, T::BORDER_HAIRLINE, 150);
        const uint8_t blink = paused ? (uint8_t)(120 + 100 * ScreenPace::pulse(state, now)) : 255;
        s_ring.progress(canvas, part, Gfx::mix(T::BORDER_HAIRLINE, accent, blink));
        text(canvas, LampFonts::body(), paused ? "Пауза" : (left >= 6000 ? "Таймер, год:хв" : "Таймер"), 120, 56, active ? accent : T::TEXT_SECONDARY);

        char buf[12];
        if (left >= 6000) {      // сто хвилин і більше: години й хвилини
            snprintf(buf, sizeof(buf), "%u:%02u", (unsigned)(left / 3600), (unsigned)(left / 60 % 60));
            text(canvas, LampFonts::clock(), buf, 120, 99, T::TEXT_PRIMARY);
        } else {
            // Двокрапка стоїть на місці, хвилини притиснуті до неї справа, секунди зліва: відлік не «ходить»
            canvas.setFont(LampFonts::clock());
            const int colon = canvas.textWidth(":") / 2;
            text(canvas, LampFonts::clock(), ":", 120, 99, T::TEXT_PRIMARY);
            snprintf(buf, sizeof(buf), "%02u", (unsigned)(left / 60));
            text(canvas, LampFonts::clock(), buf, 120 - colon, 99, T::TEXT_PRIMARY, textdatum_t::middle_right);
            snprintf(buf, sizeof(buf), "%02u", (unsigned)(left % 60));
            text(canvas, LampFonts::clock(), buf, 120 + colon, 99, T::TEXT_PRIMARY, textdatum_t::middle_left);
        }

        // Три підказки відповідають трьом фізичним кнопкам
        chevron(canvas, 36.0f, 150.0f, -1, T::TEXT_SECONDARY);
        text(canvas, LampFonts::small(), active ? "−1 хв" : "−5 хв", 62, 149, T::TEXT_SECONDARY);
        Gfx::pill(canvas, 88, 136, 64, 28, accent, accent);
        text(canvas, LampFonts::small(), !active ? "Старт" : (paused ? "Далі" : "Пауза"), 120, 149, Gfx::pack(34, 20, 14));
        text(canvas, LampFonts::small(), active ? "+1 хв" : "+5 хв", 178, 149, T::TEXT_SECONDARY);
        chevron(canvas, 204.0f, 150.0f, 1, T::TEXT_SECONDARY);

        text(canvas, LampFonts::small(), "Утримуй ліву: вихід", 120, 188, T::TEXT_SECONDARY);
    }

    // ======================================================================== Привітання

    inline void drawBirthdayCelebrate(LGFX_Sprite& canvas, AppState& state, uint32_t now) {
        Gfx::aura(canvas, {74, 44, 30}, {8, 5, 4});
        // Конфеті повільно падає по колу; позиції детерміновані, тож пам'ять не потрібна
        static const uint16_t COLORS[5] = {T::ACCENT_AMBER, T::ACCENT_WARM, T::ACCENT_COOL, T::ACCENT_SUCCESS, T::TEXT_PRIMARY};
        for (uint32_t i = 0; i < 34; ++i) {
            const uint32_t h = i * 2654435761UL;
            const float x = (float)(h % 236) + sinf((float)now * 0.0015f + (float)i) * 7.0f;
            const float y = (float)(((h >> 9) + now / (22 + (h >> 5) % 14)) % 260) - 10.0f;
            const float a = (float)now * 0.003f + (float)i;
            const float in_text = (y > 84.0f && y < 176.0f && x > 34.0f && x < 206.0f) ? 0.22f : 1.0f;
            Gfx::line(canvas, x - cosf(a) * 3.2f, y - sinf(a) * 3.2f, x + cosf(a) * 3.2f, y + sinf(a) * 3.2f, 3.0f, 3.0f, COLORS[i % 5], (uint8_t)(230.0f * in_text));
        }
        char name[sizeof(state.birthday_name) + 1];
        snprintf(name, sizeof(name), "%s!", state.birthday_name);
        text(canvas, LampFonts::body(), state.birthday_name[0] ? "З днем народження," : "З днем", 120, 88, T::TEXT_PRIMARY);
        text(canvas, LampFonts::title(), state.birthday_name[0] ? name : "народження!", 120, 118, T::ACCENT_AMBER);
        text(canvas, LampFonts::small(), "Тепла, затишку й усмішок", 120, 148, T::TEXT_PRIMARY);
        text(canvas, LampFonts::small(), "Торкнись, щоб закрити", 120, 192, T::TEXT_SECONDARY);
    }

    // ======================================================================== Оверлеї

    inline void drawPageIndicator(LGFX_Sprite& canvas, AppState& state) {
        if (state.screen_mode >= MAIN_SCREEN_COUNT) return;
        // Крапки потрібні лише одразу після перемикання; далі екран чистий
        if (millis() - state.last_screen_switch_ms > 2500UL) return;
        Footer::forget(canvas.getBuffer());
        for (int i = 0; i < MAIN_SCREEN_COUNT; ++i) {
            const float x = 119.5f + (i - 1) * 14.0f;
            if (state.screen_mode == i) Gfx::line(canvas, x - 3.0f, 226.0f, x + 3.0f, 226.0f, 4.4f, 4.4f, T::TEXT_PRIMARY);
            else Gfx::disc(canvas, x, 226.0f, 2.2f, T::TEXT_PRIMARY, 110);
        }
    }

    // Лише плашка: вікно під нею притлумлює withHud
    inline void drawHudToast(LGFX_Sprite& canvas, AppState& state, uint32_t now) {
        if (!state.isHudActive(now)) return;
        Footer::forget(canvas.getBuffer());
        const int32_t rem = (int32_t)(state.hud_until_ms - now);
        const int out = (int)ScreenPace::HUD_OUT_MS, y = 93 + (rem < out ? (out - rem) / 6 : 0);

        char title[sizeof(state.hud_title)], sub[sizeof(state.hud_subtitle)];
        portENTER_CRITICAL(&state.mux);
        memcpy(title, state.hud_title, sizeof(title));
        memcpy(sub, state.hud_subtitle, sizeof(sub));
        portEXIT_CRITICAL(&state.mux);

        Gfx::roundRect(canvas, 25, y - 1, 190, 56, 19.0f, T::BORDER_HAIRLINE);
        Gfx::roundRect(canvas, 26, y, 188, 54, 18.0f, T::BG_SURFACE);
        if (sub[0]) {
            textFit(canvas, LampFonts::small(), title, 120, y + 16, 164, T::TEXT_SECONDARY);
            textFit(canvas, LampFonts::body(), sub, 120, y + 36, 168, T::TEXT_PRIMARY);
        } else {
            textFit(canvas, LampFonts::body(), title, 120, y + 26, 168, T::TEXT_PRIMARY);
        }
    }

    // Вікно разом із підказкою. Де в кадрі сам текст, притлумлене вікно лишаємо у store й далі рухаємо лише плашку.
    // stored: у store вже лежить те, що треба. Повертає, чи можна взяти його і для наступного кадру
    template <typename F>
    inline bool withHud(LGFX_Sprite& canvas, AppState& state, uint32_t now, uint16_t* store, bool stored, F window) {
        const bool hud = state.isHudActive(now), keep = hud && store && ScreenPace::wordy(state);
        if (keep && stored) {
            memcpy(canvas.getBuffer(), store, Config::FRAME_BYTES_RGB565);
        } else {
            window();
            if (hud) Gfx::dim(canvas, 12);
            if (keep) memcpy(store, canvas.getBuffer(), Config::FRAME_BYTES_RGB565);
        }
        drawHudToast(canvas, state, now);
        return keep;
    }
}
