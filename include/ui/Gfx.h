#pragma once
#include "Config.h"
#include <LovyanGFX.hpp>
#include <math.h>
#include <string.h>
#include "ui/HallmarkTheme.h"

/**
 * Згладжені (anti-aliased) примітиви для круглого екрана 240×240.
 *
 * LovyanGFX у спрайті малює дуги й кола без згладжування, а drawArc дає лише контур.
 * Тут форми рахуються через відстань до краю, а важкі (кільця, риски безеля, промені
 * еквалайзера) один раз розкладаються у списки пікселів у PSRAM: кадр коштує кілька
 * тисяч цілочисельних змішувань і жодного sqrtf.
 */
namespace Gfx {
    constexpr int   W  = 240;
    constexpr float CX = 119.5f;
    constexpr float CY = 119.5f;

    struct Rgb { uint8_t r, g, b; };

    inline Rgb rgb(uint16_t c) {
        return { (uint8_t)(((c >> 11) & 0x1F) * 255 / 31), (uint8_t)(((c >> 5) & 0x3F) * 255 / 63), (uint8_t)((c & 0x1F) * 255 / 31) };
    }
    inline uint16_t pack(uint8_t r, uint8_t g, uint8_t b) { return HallmarkTheme::rgb(r, g, b); }

    // t: 0 → a, 255 → b
    inline uint16_t mix(uint16_t a, uint16_t b, uint8_t t) {
        const Rgb x = rgb(a), y = rgb(b);
        return pack(x.r + ((int)y.r - x.r) * t / 255, x.g + ((int)y.g - x.g) * t / 255, x.b + ((int)y.b - x.b) * t / 255);
    }

    // Спрайт зберігає RGB565 у big-endian. Розсунуті канали змішуються одним множенням, коефіцієнт 0..32
    constexpr uint32_t WIDE = 0x07E0F81F;
    inline uint32_t wide(uint32_t c) { return (c | (c << 16)) & WIDE; }
    inline uint32_t load(uint16_t be) { return wide(__builtin_bswap16(be)); }
    inline uint16_t store(uint32_t w) { return __builtin_bswap16((uint16_t)(w | (w >> 16))); }
    inline uint32_t lerp(uint32_t a, uint32_t b, uint32_t k) { return (a + (((b - a) * k) >> 5)) & WIDE; }

    inline void blend(uint16_t* px, uint16_t color, uint8_t alpha) {
        const uint32_t a = (alpha + 4) >> 3;
        if (a == 0) return;
        if (a >= 32) { *px = __builtin_bswap16(color); return; }
        *px = store(lerp(load(*px), wide(color), a));
    }

    // Круг, який потім усе одно щось закриє: під ним нічого не малюємо. r <= 0: такого немає
    struct Hole {
        float cx, cy, r;

        // Частина рядка y, схована під кругом: [a, b)
        bool row(int y, int& a, int& b) const {
            const float dy = (float)y - cy;
            if (r <= 0.0f || fabsf(dy) >= r) return false;
            const float chord = sqrtf(r * r - dy * dy);
            a = max(0, (int)ceilf(cx - chord));
            b = min(W, (int)floorf(cx + chord) + 1);
            return a < b;
        }
        // Чи сховає цілий круг радіуса rr з центром у (x, y)
        bool hides(float x, float y, float rr) const { return r > 0.0f && sqrtf((x - cx) * (x - cx) + (y - cy) * (y - cy)) + rr <= r; }
    };

    // Піксель між чотирма сусідніми: u, v у форматі 16.16. Порядок байтів джерела процесорний
    inline uint16_t between(const uint16_t* src, int stride, int32_t u, int32_t v) {
        const uint16_t* p = src + (v >> 16) * stride + (u >> 16);
        const uint32_t fx = (u >> 11) & 31, fy = (v >> 11) & 31;
        return store(lerp(lerp(wide(p[0]), wide(p[1]), fx), lerp(wide(p[stride]), wide(p[stride + 1]), fx), fy));
    }

    // Квадратне зображення size×size, вписане в коло радіуса r і повернуте на deg. Рухається й крутиться
    // з точністю до частки пікселя, тому обертання не «кроками», як у pushRotateZoom. Це найдорожче в кадрі музики,
    // тому src зберігають одразу в процесорному порядку байтів (ScreenRenderer::putDisc)
    // upto: малювати лише до цього радіуса, решту диска вже намальовано на тлі
    inline void spinDisc(LGFX_Sprite& canvas, const uint16_t* src, int size, float cx, float cy, float r, float deg, const Hole& hole = {}, float upto = 1e9f) {
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf || !src || r < 1.0f) return;
        const float half = (float)size * 0.5f, zoom = half / r, a = deg * 0.017453293f;
        const float dc = cosf(a) * zoom, ds = sinf(a) * zoom;
        const float lim = min(upto, r * (half - 1.02f) / half);      // щоб сусід праворуч і знизу завжди існував
        const int32_t du = (int32_t)(dc * 65536.0f), dv = (int32_t)(-ds * 65536.0f);
        for (int y = max(0, (int)ceilf(cy - lim)); y <= min(W - 1, (int)floorf(cy + lim)); ++y) {
            const float dy = (float)y - cy, chord = sqrtf(max(0.0f, lim * lim - dy * dy));
            const int xa = max(0, (int)ceilf(cx - chord)), xb = min(W - 1, (int)floorf(cx + chord));
            if (xa > xb) continue;
            const float dx = (float)xa - cx;
            const int32_t u = (int32_t)((dx * dc + dy * ds + half - 0.5f) * 65536.0f);
            const int32_t v = (int32_t)((dy * dc - dx * ds + half - 0.5f) * 65536.0f);
            auto span = [&](int from, int to) {
                int32_t pu = u + du * (from - xa), pv = v + dv * (from - xa);
                for (uint16_t *px = buf + y * W + from, *end = buf + y * W + to; px < end; ++px, pu += du, pv += dv) *px = between(src, size, pu, pv);
            };
            int ha, hb;
            if (hole.row(y, ha, hb)) {
                span(xa, min(ha, xb + 1));
                span(max(hb, xa), xb + 1);
            } else span(xa, xb + 1);
        }
    }

    // Те саме без повороту, для великої обкладинки в русі. Рядок джерела стискається по горизонталі один раз
    // і служить двом сусіднім рядкам екрана, тому це вдвічі дешевше за spinDisc
    inline void scaleDisc(LGFX_Sprite& canvas, const uint16_t* src, int size, float cx, float cy, float r) {
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf || !src || r < 1.0f) return;
        static uint32_t s_row[2][W];
        int have[2] = {-1, -1};
        const float half = (float)size * 0.5f, zoom = half / r, lim = r * (half - 1.02f) / half;
        const int32_t du = (int32_t)(zoom * 65536.0f);
        const int left = max(0, (int)ceilf(cx - lim)), right = min(W - 1, (int)floorf(cx + lim));
        const int32_t u0 = (int32_t)((((float)left - cx) * zoom + half - 0.5f) * 65536.0f);
        auto squeezed = [&](int sy) -> const uint32_t* {
            uint32_t* out = s_row[sy & 1];
            if (have[sy & 1] != sy) {
                have[sy & 1] = sy;
                const uint16_t* p = src + sy * size;
                int32_t u = u0;
                for (int x = left; x <= right; ++x, u += du) out[x] = lerp(load(p[u >> 16]), load(p[(u >> 16) + 1]), (u >> 11) & 31);
            }
            return out;
        };
        for (int y = max(0, (int)ceilf(cy - lim)); y <= min(W - 1, (int)floorf(cy + lim)); ++y) {
            const float dy = (float)y - cy, chord = sqrtf(max(0.0f, lim * lim - dy * dy));
            const int xa = max(left, (int)ceilf(cx - chord)), xb = min(right, (int)floorf(cx + chord));
            const int32_t v = (int32_t)((dy * zoom + half - 0.5f) * 65536.0f);
            const uint32_t *a = squeezed(v >> 16), *b = squeezed((v >> 16) + 1), fy = (v >> 11) & 31;
            uint16_t* px = buf + y * W;
            // Останній піксель по колу змішуємо з тим, що під ним: край рівний, без сходинок
            const float in = (lim - 1.0f) * (lim - 1.0f) - dy * dy, solid = in > 0.0f ? sqrtf(in) : 0.0f;
            const int ia = in > 0.0f ? min(xb + 1, max(xa, (int)ceilf(cx - solid))) : xb + 1;
            const int ib = max(ia, min(xb + 1, (int)floorf(cx + solid) + 1));
            auto rim = [&](int from, int to) {
                for (int x = from; x < to; ++x) {
                    const float dx = (float)x - cx;
                    const uint32_t k = (uint32_t)(constrain(lim - sqrtf(dx * dx + dy * dy), 0.0f, 1.0f) * 31.0f);
                    px[x] = store(lerp(load(px[x]), lerp(a[x], b[x], fy), k));
                }
            };
            rim(xa, ia);
            for (int x = ia; x < ib; ++x) px[x] = store(lerp(a[x], b[x], fy));
            rim(ib, xb + 1);
        }
    }

    // Видима частина рядка y круглого екрана: [a, b)
    inline void screenChord(int y, int& a, int& b) {
        const float dy = (float)y - CY, chord = sqrtf(max(0.0f, 119.9f * 119.9f - dy * dy));
        a = max(0, (int)ceilf(CX - chord));
        b = min(W, (int)floorf(CX + chord) + 1);
    }

    // Те саме із запасом: поворот округлює координати й може зачепити сусідній піксель
    inline void seenChord(int y, int& a, int& b) {
        const float dy = (float)y - CY, chord = sqrtf(max(0.0f, 121.5f * 121.5f - dy * dy));
        a = max(0, (int)ceilf(CX - chord));
        b = min(W, (int)floorf(CX + chord) + 1);
    }

    // Чорні кути поза круглим екраном: потрібні, коли кадр їде вбік і кут потрапляє на видиме місце
    inline void clearCorners(uint16_t* px) {
        for (int y = 0; px && y < W; ++y) {
            int a, b;
            seenChord(y, a, b);
            memset(px + y * W, 0, (size_t)a * 2);
            memset(px + y * W + b, 0, (size_t)(W - b) * 2);
        }
    }

    // Упорядкований дизеринг 4x4: шістнадцять порогів, рівно розкладених по площі
    constexpr uint8_t BAYER[4][4] = {{0, 8, 2, 10}, {12, 4, 14, 6}, {3, 11, 1, 9}, {15, 7, 13, 5}};

    // Пороги 0..255 для притлумлення. На темному екрані відтінків лишається один-два, тож проміжні складаються з сусідніх
    // пікселів, інакше повільне світіння стрибало б сходинками. Візерунок не збігається з BAYER, яким уже намальовано вікна
    inline const uint8_t (*dimThresholds())[8] {
        static uint8_t t[8][8];
        static bool ready = false;
        if (!ready) {
            for (int y = 0; y < 8; ++y) for (int x = 0; x < 8; ++x) {
                const int hx = ((x >> 2) ^ (x >> 1) ^ y) & 1, hy = ((y >> 2) ^ (y >> 1) ^ x) & 1;
                t[y][x] = (uint8_t)((hx ^ hy) * 128 + hy * 64 + (15 - BAYER[y & 3][x & 3]) * 4 + 2);
            }
            ready = true;
        }
        return t;
    }

    // Рядок y екрана, на якому кадр повернуто на кут (c, s): пікселі [xa, xb), поза кругом чорні. light: яскравість 0..256
    inline void turnRow(uint16_t* out, const uint16_t* src, int y, int xa, int xb, float c, float s, uint32_t light) {
        int a, b;
        screenChord(y, a, b);
        a = max(a, xa);
        b = min(b, xb);
        for (int x = xa; x < a; ++x) *out++ = 0;
        const float dx = (float)a - CX, dy = (float)y - CY;
        int32_t u = (int32_t)((dx * c + dy * s + CX + 0.5f) * 65536.0f), v = (int32_t)((dy * c - dx * s + CY + 0.5f) * 65536.0f);
        const int32_t du = (int32_t)(c * 65536.0f), dv = (int32_t)(-s * 65536.0f);
        if (light >= 256) {
            for (int x = a; x < b; ++x, u += du, v += dv) *out++ = src[(v >> 16) * W + (u >> 16)];
        } else {
            const uint8_t* t = dimThresholds()[y & 7];
            for (int x = a; x < b; ++x, u += du, v += dv) {
                const uint32_t p = __builtin_bswap16(src[(v >> 16) * W + (u >> 16)]), k = t[x & 7];
                *out++ = __builtin_bswap16((uint16_t)((((p >> 11) * light + k) >> 8) << 11 | ((((p >> 5) & 63) * light + k) >> 8) << 5 | (((p & 31) * light + k) >> 8)));
            }
        }
        for (int x = b; x < xb; ++x) *out++ = 0;
    }

    /**
     * Повноекранна картинка в PSRAM, яка плавно переходить у наступну.
     * Нова малюється в запасному буфері (хоч і частинами, за кілька кадрів), а перехід між двома готовими коштує майже як копіювання.
     */
    class Backdrop {
        uint16_t* shown = nullptr;
        uint16_t* spare = nullptr;
        uint32_t  since = 0, span = 0;      // span: скільки триває перехід зі spare у shown; 0: його немає
        uint32_t  count = 0;

        uint32_t blendAt(uint32_t now) const {
            const float t = constrain((float)(now - since) / (float)span, 0.0f, 1.0f);
            return (uint32_t)(t * t * (3.0f - 2.0f * t) * 32.0f + 0.5f);
        }
        static void mixRow(uint16_t* out, const uint16_t* a, const uint16_t* b, int n, uint32_t k) {
            for (int i = 0; i < n; ++i) out[i] = store(lerp(load(a[i]), load(b[i]), k));
        }
    public:
        bool empty() const { return !shown; }
        bool fading() const { return span != 0; }
        uint32_t version() const { return count; }              // нова з кожною показаною картинкою

        // Буфер для наступної картинки (nullptr, якщо забракло пам'яті). Доки не викличемо show(), видно попередню
        uint16_t* begin(uint32_t now) {
            if (!spare) spare = (uint16_t*)ps_malloc(W * W * 2);
            if (spare && span) mixRow(shown, spare, shown, W * W, blendAt(now));
            span = 0;
            return spare;
        }

        void show(uint32_t now, uint32_t fade_ms) {
            std::swap(shown, spare);
            ++count;
            since = now;
            span = spare ? fade_ms : 0;
        }

        // Лише те, що видно на круглому екрані, з запасом у піксель для повороту; rows: до якого рядка
        void draw(LGFX_Sprite& canvas, uint32_t now, const Hole& hole = {}, int rows = W) {
            uint16_t* buf = (uint16_t*)canvas.getBuffer();
            if (!buf || !shown) return;
            if (span && now - since >= span) span = 0;
            const uint32_t k = span ? blendAt(now) : 32;
            for (int y = 0; y < rows; ++y) {
                int left, right;
                seenChord(y, left, right);
                auto part = [&](int a, int b) {
                    if (a >= b) return;
                    const int i = y * W + a;
                    if (k >= 32) memcpy(buf + i, shown + i, (size_t)(b - a) * 2);
                    else mixRow(buf + i, spare + i, shown + i, b - a, k);
                };
                int a, b;
                if (hole.row(y, a, b)) { part(left, min(a, right)); part(max(b, left), right); }
                else part(left, right);
            }
        }
    };

    inline uint8_t coverage(float d) { return d <= 0.0f ? 0 : (d >= 1.0f ? 255 : (uint8_t)(d * 255.0f)); }

    template <typename Dist>
    inline void shadeRow(uint16_t* row, int y, int xa, int xb, uint16_t color, uint8_t alpha, const Dist& dist) {
        for (int x = xa; x <= xb; ++x) {
            const uint8_t c = coverage(0.5f - dist((float)x, (float)y));
            if (c) blend(row + x, color, alpha == 255 ? c : (uint8_t)((c * alpha) >> 8));
        }
    }

    template <typename Dist>
    inline void shade(LGFX_Sprite& canvas, float x0, float y0, float x1, float y1, uint16_t color, uint8_t alpha, Dist dist) {
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf) return;
        const int xa = max(0, (int)floorf(x0 - 1.0f)), xb = min(W - 1, (int)ceilf(x1 + 1.0f));
        const int ya = max(0, (int)floorf(y0 - 1.0f)), yb = min(W - 1, (int)ceilf(y1 + 1.0f));
        for (int y = ya; y <= yb; ++y) shadeRow(buf + y * W, y, xa, xb, color, alpha, dist);
    }

    // Рівномірно притлумлює весь кадр (тло під сповіщенням); keep: 0..32
    inline void dim(uint16_t* px, uint8_t keep) {
        if (!px) return;
        for (int i = 0; i < W * W; ++i) {
            const uint32_t c = __builtin_bswap16(px[i]);
            const uint32_t rb = ((c & 0xF81F) * keep >> 5) & 0xF81F, g = ((c & 0x07E0) * keep >> 5) & 0x07E0;
            px[i] = __builtin_bswap16((uint16_t)(rb | g));
        }
    }

    inline void dim(LGFX_Sprite& canvas, uint8_t keep) { dim((uint16_t*)canvas.getBuffer(), keep); }

    inline void disc(LGFX_Sprite& canvas, float cx, float cy, float r, uint16_t color, uint8_t alpha = 255) {
        shade(canvas, cx - r, cy - r, cx + r, cy + r, color, alpha, [=](float x, float y) {
            return sqrtf((x - cx) * (x - cx) + (y - cy) * (y - cy)) - r;
        });
    }

    inline void circle(LGFX_Sprite& canvas, float cx, float cy, float r, float width, uint16_t color, uint8_t alpha = 255) {
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf) return;
        const float h = width * 0.5f, out = r + h + 1.0f;
        const Hole inside{cx, cy, r - h - 1.0f};                    // середину кола не перебираємо
        auto dist = [=](float x, float y) { return fabsf(sqrtf((x - cx) * (x - cx) + (y - cy) * (y - cy)) - r) - h; };
        for (int y = max(0, (int)floorf(cy - out)); y <= min(W - 1, (int)ceilf(cy + out)); ++y) {
            const float dy = (float)y - cy, chord = sqrtf(max(0.0f, out * out - dy * dy));
            const int xa = max(0, (int)floorf(cx - chord)), xb = min(W - 1, (int)ceilf(cx + chord));
            int a, b;
            if (inside.row(y, a, b)) {
                shadeRow(buf + y * W, y, xa, a - 1, color, alpha, dist);
                shadeRow(buf + y * W, y, b, xb, color, alpha, dist);
            } else shadeRow(buf + y * W, y, xa, xb, color, alpha, dist);
        }
    }

    inline void ellipse(LGFX_Sprite& canvas, float cx, float cy, float rx, float ry, uint16_t color, uint8_t alpha = 255) {
        shade(canvas, cx - rx, cy - ry, cx + rx, cy + ry, color, alpha, [=](float x, float y) {
            const float nx = (x - cx) / rx, ny = (y - cy) / ry;
            return (sqrtf(nx * nx + ny * ny) - 1.0f) * min(rx, ry);
        });
    }

    // Відрізок зі скругленими кінцями; товщина може плавно змінюватися від w0 до w1
    inline void line(LGFX_Sprite& canvas, float x0, float y0, float x1, float y1, float w0, float w1, uint16_t color, uint8_t alpha = 255) {
        const float dx = x1 - x0, dy = y1 - y0;
        const float inv = 1.0f / max(0.0001f, dx * dx + dy * dy);
        const float r = max(w0, w1) * 0.5f;
        auto dist = [=](float x, float y) {
            const float px = x - x0, py = y - y0;
            const float t = constrain((px * dx + py * dy) * inv, 0.0f, 1.0f);
            const float qx = px - t * dx, qy = py - t * dy;
            return sqrtf(qx * qx + qy * qy) - (w0 + (w1 - w0) * t) * 0.5f;
        };
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf) return;
        const int xa = max(0, (int)floorf(min(x0, x1) - r - 1.0f)), xb = min(W - 1, (int)ceilf(max(x0, x1) + r + 1.0f));
        const int ya = max(0, (int)floorf(min(y0, y1) - r - 1.0f)), yb = min(W - 1, (int)ceilf(max(y0, y1) + r + 1.0f));
        // Похилий відрізок займає в рядку лише вузьку смугу
        const bool steep = fabsf(dy) > 0.05f * fabsf(dx) && fabsf(dy) > 0.01f;
        const float reach = steep ? (r + 1.0f) * sqrtf(dx * dx + dy * dy) / fabsf(dy) : 0.0f, slope = steep ? dx / dy : 0.0f;
        for (int y = ya; y <= yb; ++y) {
            const float mid = x0 + ((float)y - y0) * slope;
            const int a = steep ? max(xa, (int)floorf(mid - reach)) : xa, b = steep ? min(xb, (int)ceilf(mid + reach)) : xb;
            shadeRow(buf + y * W, y, a, b, color, alpha, dist);
        }
    }

    inline void triangle(LGFX_Sprite& canvas, float x0, float y0, float x1, float y1, float x2, float y2, uint16_t color, uint8_t alpha = 255) {
        const float area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0);
        const float s = area >= 0.0f ? 1.0f : -1.0f;
        struct Edge { float a, b, c; };
        auto edge = [s](float ax, float ay, float bx, float by) {
            const float ex = bx - ax, ey = by - ay, l = s / max(0.0001f, sqrtf(ex * ex + ey * ey));
            return Edge{ ey * l, -ex * l, (ex * ay - ey * ax) * l };
        };
        const Edge e0 = edge(x0, y0, x1, y1), e1 = edge(x1, y1, x2, y2), e2 = edge(x2, y2, x0, y0);
        shade(canvas, min(x0, min(x1, x2)), min(y0, min(y1, y2)), max(x0, max(x1, x2)), max(y0, max(y1, y2)), color, alpha, [=](float x, float y) {
            return max(e0.a * x + e0.b * y + e0.c, max(e1.a * x + e1.b * y + e1.c, e2.a * x + e2.b * y + e2.c));
        });
    }

    inline void roundRect(LGFX_Sprite& canvas, float x, float y, float w, float h, float r, uint16_t color, uint8_t alpha = 255) {
        const float cx = x + w * 0.5f - 0.5f, cy = y + h * 0.5f - 0.5f, hx = w * 0.5f - r, hy = h * 0.5f - r;
        shade(canvas, x, y, x + w, y + h, color, alpha, [=](float px, float py) {
            const float qx = fabsf(px - cx) - hx, qy = fabsf(py - cy) - hy;
            const float ox = max(qx, 0.0f), oy = max(qy, 0.0f);
            return sqrtf(ox * ox + oy * oy) + min(max(qx, qy), 0.0f) - r;
        });
    }

    // Капсула з тонкою обвідкою
    inline void pill(LGFX_Sprite& canvas, int x, int y, int w, int h, uint16_t fill, uint16_t border) {
        roundRect(canvas, x, y, w, h, h * 0.5f, border);
        roundRect(canvas, x + 1, y + 1, w - 2, h - 2, h * 0.5f - 1.0f, fill);
    }

    // ------------------------------------------------------------------ Попередньо розкладені форми

    struct MaskPx {
        uint16_t idx;    // y * 240 + x
        uint16_t tag;    // кільце: кут 0..4095 за годинниковою стрілкою від «12»; риски й промені: номер
        uint8_t  alpha;  // покриття
        uint8_t  radial; // промені: відстань від основи у 1/16 px
    };

    struct Mask {
        MaskPx*  px = nullptr;
        uint16_t count = 0;
    };

    template <typename Fn>
    inline void buildMask(Mask& m, uint16_t capacity, Fn emit) {
        MaskPx* p = (MaskPx*)ps_malloc((size_t)capacity * sizeof(MaskPx));
        if (!p) return;
        uint16_t n = 0;
        for (int y = 0; y < W; ++y) {
            for (int x = 0; x < W && n < capacity; ++x) {
                MaskPx q{ (uint16_t)(y * W + x), 0, 0, 0 };
                if (emit((float)x, (float)y, q) && q.alpha > 3) p[n++] = q;
            }
        }
        m.count = n;
        m.px = p;
    }

    inline float clockAngle(float dx, float dy) { // 0..1 від «12» за годинниковою стрілкою
        const float a = atan2f(dx, -dy) * 0.15915494f;
        return a < 0.0f ? a + 1.0f : a;
    }

    class Ring {
        Mask  mask;
        float cx, cy, r, width;
    public:
        // below: лише пікселі від цього рядка й нижче
        Ring(float cx_, float cy_, float r_, float width_, float below = 0.0f) : cx(cx_), cy(cy_), r(r_), width(width_) {
            const float h = width * 0.5f;
            buildMask(mask, (uint16_t)(6.2832f * r * (width + 2.5f)) + 64, [this, h, below](float x, float y, MaskPx& q) {
                if (y < below) return false;
                const float dx = x - cx, dy = y - cy;
                const float d2 = dx * dx + dy * dy;
                if (d2 < (r - h - 1.0f) * (r - h - 1.0f) || d2 > (r + h + 1.0f) * (r + h + 1.0f)) return false;
                q.alpha = coverage(0.5f + h - fabsf(sqrtf(d2) - r));
                q.tag = (uint16_t)(clockAngle(dx, dy) * 4095.0f);
                return true;
            });
        }

        void fill(LGFX_Sprite& canvas, uint16_t color, uint8_t alpha = 255) const {
            uint16_t* buf = (uint16_t*)canvas.getBuffer();
            if (!buf) return;
            for (uint16_t i = 0; i < mask.count; ++i) blend(buf + mask.px[i].idx, color, (uint8_t)((mask.px[i].alpha * alpha) >> 8));
        }

        // Дуга від «12» на частку frac (0..1) зі скругленими кінцями
        void progress(LGFX_Sprite& canvas, float frac, uint16_t color) const {
            frac = constrain(frac, 0.0f, 1.0f);
            uint16_t* buf = (uint16_t*)canvas.getBuffer();
            if (!buf || frac <= 0.0005f) return;
            const uint16_t lim = (uint16_t)(frac * 4096.0f);
            for (uint16_t i = 0; i < mask.count; ++i) {
                if (mask.px[i].tag <= lim) blend(buf + mask.px[i].idx, color, mask.px[i].alpha);
            }
            if (frac < 0.999f) {
                disc(canvas, cx, cy - r, width * 0.5f, color);
                float x, y;
                point(frac, x, y);
                disc(canvas, x, y, width * 0.5f, color);
            }
        }

        uint16_t size() const { return mask.count; }
        const Mask& pixels() const { return mask; }

        // Дуга з центром у center (0..1) і напівшириною half, що м'яко згасає до країв.
        // under: що лежить під кільцем (по одному пікселю на піксель маски), якщо в кадрі вже є попереднє світіння
        void glow(LGFX_Sprite& canvas, float center, float half, uint16_t color, uint8_t alpha = 255, const uint16_t* under = nullptr) const {
            uint16_t* buf = (uint16_t*)canvas.getBuffer();
            if (!buf) return;
            const int c = (int)(center * 4096.0f), h = max(1, (int)(half * 4096.0f));
            for (uint16_t i = 0; i < mask.count; ++i) {
                int d = abs((int)mask.px[i].tag - c);
                if (d > 2048) d = 4096 - d;
                if (d >= h) continue;
                const uint32_t env = 255U - (uint32_t)(d * 255 / h);
                if (under) buf[mask.px[i].idx] = under[i];
                blend(buf + mask.px[i].idx, color, (uint8_t)((((mask.px[i].alpha * env) >> 8) * alpha) >> 8));
            }
        }

        void point(float frac, float& x, float& y) const {
            const float a = frac * 6.2831853f;
            x = cx + sinf(a) * r;
            y = cy - cosf(a) * r;
        }
    };

    /**
     * Кілька фігур, складених в один напівпрозорий малюнок: їхні відстані до краю рахуються раз, а не в кожному кадрі.
     * Прозорість дізнаємося, намалювавши те саме на чорному й на білому (у різних кадрах, щоб жоден не чекав довго).
     */
    class Decal {
        struct Px { uint16_t idx, add; uint16_t keep; };            // add: власний колір, keep: скільки лишити того, що під ним, 0..32
        Px*      px = nullptr;
        uint16_t count = 0, room = 0;
        int      x0, y0, x1, y1;

        void wipe(uint16_t* buf, uint16_t color) const { for (int y = y0; y < y1; ++y) for (int x = x0; x < x1; ++x) buf[y * W + x] = color; }
    public:
        Decal(int x0_, int y0_, int x1_, int y1_, uint16_t room_) : room(room_), x0(x0_), y0(y0_), x1(x1_), y1(y1_) { px = (Px*)ps_malloc((size_t)room * sizeof(Px)); }

        bool ready() const { return px != nullptr; }

        // Обидва кроки псують прямокутник у buf: викликати, поки кадр ще не малювали. Спершу білий, потім чорний
        template <typename F> void onWhite(uint16_t* buf, F paint) {
            wipe(buf, 0xFFFF);
            paint();
            count = 0;
            for (int y = y0; y < y1; ++y) for (int x = x0; x < x1; ++x) {
                const uint16_t c = buf[y * W + x];
                if (c != 0xFFFF && count < room) px[count++] = Px{(uint16_t)(y * W + x), 0, (uint16_t)((__builtin_bswap16(c) >> 5) & 63)};
            }
        }
        template <typename F> void onBlack(uint16_t* buf, F paint) {
            wipe(buf, 0);
            paint();
            for (uint16_t i = 0; i < count; ++i) {
                px[i].add = buf[px[i].idx];
                const int on_black = (__builtin_bswap16(px[i].add) >> 5) & 63;
                px[i].keep = (uint16_t)(max(0, (int)px[i].keep - on_black) * 32 / 63);      // униз: сума не вийде за 31
            }
        }
        void draw(uint16_t* buf) const {
            for (uint16_t i = 0; i < count; ++i) {
                uint16_t* p = buf + px[i].idx;
                *p = px[i].keep ? store((load(px[i].add) + ((load(*p) * px[i].keep >> 5) & WIDE)) & WIDE) : px[i].add;
            }
        }
    };

    // 60 рисок безеля; кожна знає свій номер, тож секундний «шлейф» малюється без додаткової геометрії
    inline const Mask& bezelTicks() {
        static Mask m;
        if (!m.px) buildMask(m, 2600, [](float x, float y, MaskPx& q) {
            const float dx = x - CX, dy = y - CY;
            const float d2 = dx * dx + dy * dy;
            if (d2 < 106.0f * 106.0f || d2 > 119.0f * 119.0f) return false;
            const float r = sqrtf(d2), a = clockAngle(dx, dy) * 60.0f;
            const int i = (int)(a + 0.5f);
            const bool major = (i % 5) == 0;
            const float side = fabsf(a - (float)i) * 0.10471976f * r - (major ? 1.1f : 0.55f);
            const float ends = max((major ? 108.5f : 112.5f) - r, r - 117.0f);
            q.alpha = coverage(0.5f - max(side, ends));
            q.tag = (uint16_t)(i % 60);
            return true;
        });
        return m;
    }

    // Оксамитове радіальне світіння на весь екран: відстань до центру (0..127) і палітра з упорядкованим дизерингом
    struct Tone { float r, g, b; };                                 // 0..255, із дробовою частиною: повільне дихання має текти
    typedef uint16_t AuraPalette[16][128];

    inline const uint8_t* auraMap() {
        static uint8_t* s_dist = nullptr;
        if (!s_dist) {
            s_dist = (uint8_t*)ps_malloc(W * W);
            if (s_dist) for (int i = 0; i < W * W; ++i) {
                const float dx = (float)(i % W) - CX, dy = (float)(i / W) - CY;
                s_dist[i] = (uint8_t)min(127.0f, sqrtf(dx * dx + dy * dy) * 1.0625f);
            }
        }
        return s_dist;
    }

    inline AuraPalette& auraPalette() { static AuraPalette pal; return pal; }

    inline void auraMix(Tone center, Tone edge) {
        AuraPalette& pal = auraPalette();
        for (int i = 0; i < 128; ++i) {
            const float t = (float)i / 127.0f, k = t * t * (3.0f - 2.0f * t);
            // 1/256 рівня; половину кроку RGB565 знято, щоб темне лишалося темним
            const int r = (int)((center.r + (edge.r - center.r) * k - 3.5f) * 256.0f), g = (int)((center.g + (edge.g - center.g) * k - 1.5f) * 256.0f),
                      b = (int)((center.b + (edge.b - center.b) * k - 3.5f) * 256.0f);
            for (int d = 0; d < 16; ++d) {
                const int hr = constrain((r + d * 128 + 64) >> 11, 0, 31), hg = constrain((g + d * 64 + 32) >> 10, 0, 63), hb = constrain((b + d * 128 + 64) >> 11, 0, 31);
                pal[d][i] = __builtin_bswap16((uint16_t)(hr << 11 | hg << 5 | hb));
            }
        }
    }

    inline void aura(LGFX_Sprite& canvas, Tone center, Tone edge) {
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        const uint8_t* dist = auraMap();
        if (!buf || !dist) { canvas.fillScreen(pack((uint8_t)edge.r, (uint8_t)edge.g, (uint8_t)edge.b)); return; }
        auraMix(center, edge);
        const AuraPalette& pal = auraPalette();
        for (int y = 0, i = 0; y < W; ++y) {
            const uint8_t* row = BAYER[y & 3];
            const uint16_t *a = pal[row[0]], *b = pal[row[1]], *c = pal[row[2]], *d = pal[row[3]];
            for (int x = 0; x < W; x += 4, i += 4) {
                buf[i]     = a[dist[i]];
                buf[i + 1] = b[dist[i + 1]];
                buf[i + 2] = c[dist[i + 2]];
                buf[i + 3] = d[dist[i + 3]];
            }
        }
    }

    // Запам'ятовує, де після aura() видно саме світіння, а де (255) поверх нього вже щось намальовано
    inline void auraVisible(const uint16_t* px, uint8_t* visible) {
        const uint8_t* dist = auraMap();
        const AuraPalette& pal = auraPalette();
        for (int y = 0, i = 0; y < W; ++y)
            for (int x = 0; x < W; ++x, ++i) visible[i] = px[i] == pal[BAYER[y & 3][x & 3]][dist[i]] ? dist[i] : 255;
    }

    // Рядки [from, to) того самого вікна з новим світінням із auraMix(): усе, що поверх, береться з попереднього кадру готовим
    inline void auraUnder(uint16_t* out, const uint16_t* shown, const uint8_t* visible, int from, int to) {
        const AuraPalette& pal = auraPalette();
        for (int y = from, i = from * W; y < to; ++y) {
            const uint8_t* row = BAYER[y & 3];
            for (int x = 0; x < W; ++x, ++i) out[i] = visible[i] == 255 ? shown[i] : pal[row[x & 3]][visible[i]];
        }
    }
}
