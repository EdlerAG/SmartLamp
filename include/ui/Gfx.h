#pragma once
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

    // Спрайт зберігає RGB565 у big-endian. Коефіцієнт 0..32 дозволяє змішувати всі канали одним множенням.
    inline void blend(uint16_t* px, uint16_t color, uint8_t alpha) {
        const uint32_t a = (alpha + 4) >> 3;
        if (a == 0) return;
        if (a >= 32) { *px = __builtin_bswap16(color); return; }
        uint32_t bg = __builtin_bswap16(*px), fg = color;
        bg = (bg | (bg << 16)) & 0x07E0F81F;
        fg = (fg | (fg << 16)) & 0x07E0F81F;
        const uint32_t out = (bg + (((fg - bg) * a) >> 5)) & 0x07E0F81F;
        *px = __builtin_bswap16((uint16_t)(out | (out >> 16)));
    }

    // Піксель між чотирма сусідніми: u, v у форматі 16.16
    inline uint16_t between(const uint16_t* src, int stride, int32_t u, int32_t v) {
        constexpr uint32_t M = 0x07E0F81F;
        auto wide = [](uint16_t be) { const uint32_t c = __builtin_bswap16(be); return (c | (c << 16)) & M; };
        const uint16_t* p = src + (v >> 16) * stride + (u >> 16);
        const uint32_t fx = (u >> 11) & 31, fy = (v >> 11) & 31;
        uint32_t a = wide(p[0]), c = wide(p[stride]);
        a = (a + (((wide(p[1]) - a) * fx) >> 5)) & M;
        c = (c + (((wide(p[stride + 1]) - c) * fx) >> 5)) & M;
        a = (a + (((c - a) * fy) >> 5)) & M;
        return (uint16_t)(a | (a >> 16));
    }

    // Квадратне зображення size×size, вписане в коло радіуса r і повернуте на deg. Рухається й крутиться
    // з точністю до частки пікселя, тому обертання не «кроками», як у pushRotateZoom
    inline void spinDisc(LGFX_Sprite& canvas, const uint16_t* src, int size, float cx, float cy, float r, float deg) {
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf || !src || r < 1.0f) return;
        const float half = (float)size * 0.5f, zoom = half / r, a = deg * 0.017453293f;
        const float dc = cosf(a) * zoom, ds = sinf(a) * zoom;
        const float lim = r * (half - 1.02f) / half;                 // щоб сусід праворуч і знизу завжди існував
        const int32_t du = (int32_t)(dc * 65536.0f), dv = (int32_t)(-ds * 65536.0f);
        for (int y = max(0, (int)ceilf(cy - lim)); y <= min(W - 1, (int)floorf(cy + lim)); ++y) {
            const float dy = (float)y - cy, chord = sqrtf(max(0.0f, lim * lim - dy * dy));
            const int xa = max(0, (int)ceilf(cx - chord)), xb = min(W - 1, (int)floorf(cx + chord));
            if (xa > xb) continue;
            const float dx = (float)xa - cx;
            int32_t u = (int32_t)((dx * dc + dy * ds + half - 0.5f) * 65536.0f);
            int32_t v = (int32_t)((dy * dc - dx * ds + half - 0.5f) * 65536.0f);
            uint16_t* px = buf + y * W + xa;
            for (int x = xa; x <= xb; ++x, ++px, u += du, v += dv) *px = __builtin_bswap16(between(src, size, u, v));
        }
    }

    inline uint8_t coverage(float d) { return d <= 0.0f ? 0 : (d >= 1.0f ? 255 : (uint8_t)(d * 255.0f)); }

    template <typename Dist>
    inline void shade(LGFX_Sprite& canvas, float x0, float y0, float x1, float y1, uint16_t color, uint8_t alpha, Dist dist) {
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!buf) return;
        const int xa = max(0, (int)floorf(x0 - 1.0f)), xb = min(W - 1, (int)ceilf(x1 + 1.0f));
        const int ya = max(0, (int)floorf(y0 - 1.0f)), yb = min(W - 1, (int)ceilf(y1 + 1.0f));
        for (int y = ya; y <= yb; ++y) {
            uint16_t* row = buf + y * W;
            for (int x = xa; x <= xb; ++x) {
                const uint8_t c = coverage(0.5f - dist((float)x, (float)y));
                if (c) blend(row + x, color, alpha == 255 ? c : (uint8_t)((c * alpha) >> 8));
            }
        }
    }

    // Рівномірно притлумлює весь кадр (тло під сповіщенням); keep: 0..32
    inline void dim(LGFX_Sprite& canvas, uint8_t keep) {
        uint16_t* px = (uint16_t*)canvas.getBuffer();
        if (!px) return;
        for (int i = 0; i < W * W; ++i) {
            const uint32_t c = __builtin_bswap16(px[i]);
            const uint32_t rb = ((c & 0xF81F) * keep >> 5) & 0xF81F, g = ((c & 0x07E0) * keep >> 5) & 0x07E0;
            px[i] = __builtin_bswap16((uint16_t)(rb | g));
        }
    }

    inline void disc(LGFX_Sprite& canvas, float cx, float cy, float r, uint16_t color, uint8_t alpha = 255) {
        shade(canvas, cx - r, cy - r, cx + r, cy + r, color, alpha, [=](float x, float y) {
            return sqrtf((x - cx) * (x - cx) + (y - cy) * (y - cy)) - r;
        });
    }

    inline void circle(LGFX_Sprite& canvas, float cx, float cy, float r, float width, uint16_t color, uint8_t alpha = 255) {
        const float h = width * 0.5f;
        shade(canvas, cx - r - h, cy - r - h, cx + r + h, cy + r + h, color, alpha, [=](float x, float y) {
            return fabsf(sqrtf((x - cx) * (x - cx) + (y - cy) * (y - cy)) - r) - h;
        });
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
        shade(canvas, min(x0, x1) - r, min(y0, y1) - r, max(x0, x1) + r, max(y0, y1) + r, color, alpha, [=](float x, float y) {
            const float px = x - x0, py = y - y0;
            const float t = constrain((px * dx + py * dy) * inv, 0.0f, 1.0f);
            const float qx = px - t * dx, qy = py - t * dy;
            return sqrtf(qx * qx + qy * qy) - (w0 + (w1 - w0) * t) * 0.5f;
        });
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
        Ring(float cx_, float cy_, float r_, float width_) : cx(cx_), cy(cy_), r(r_), width(width_) {
            const float h = width * 0.5f;
            buildMask(mask, (uint16_t)(6.2832f * r * (width + 2.5f)) + 64, [this, h](float x, float y, MaskPx& q) {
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

        // Дуга з центром у center (0..1) і напівшириною half, що м'яко згасає до країв
        void glow(LGFX_Sprite& canvas, float center, float half, uint16_t color, uint8_t alpha = 255) const {
            uint16_t* buf = (uint16_t*)canvas.getBuffer();
            if (!buf) return;
            const int c = (int)(center * 4096.0f), h = max(1, (int)(half * 4096.0f));
            for (uint16_t i = 0; i < mask.count; ++i) {
                int d = abs((int)mask.px[i].tag - c);
                if (d > 2048) d = 4096 - d;
                if (d >= h) continue;
                const uint32_t env = 255U - (uint32_t)(d * 255 / h);
                blend(buf + mask.px[i].idx, color, (uint8_t)((((mask.px[i].alpha * env) >> 8) * alpha) >> 8));
            }
        }

        void point(float frac, float& x, float& y) const {
            const float a = frac * 6.2831853f;
            x = cx + sinf(a) * r;
            y = cy - cosf(a) * r;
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

    // Оксамитове радіальне світіння на весь екран: таблиця відстаней + 4 палітри з упорядкованим дизерингом
    inline void aura(LGFX_Sprite& canvas, Rgb center, Rgb edge) {
        static uint8_t* s_dist = nullptr;
        uint16_t* buf = (uint16_t*)canvas.getBuffer();
        if (!s_dist) {
            s_dist = (uint8_t*)ps_malloc(W * W);
            if (s_dist) for (int i = 0; i < W * W; ++i) {
                const float dx = (float)(i % W) - CX, dy = (float)(i / W) - CY;
                s_dist[i] = (uint8_t)min(255.0f, sqrtf(dx * dx + dy * dy) * 2.125f);
            }
        }
        if (!buf || !s_dist) { canvas.fillScreen(pack(edge.r, edge.g, edge.b)); return; }
        static uint16_t pal[4][256];
        static const int8_t D[4] = { -3, 1, 3, -1 };
        for (int i = 0; i < 256; ++i) {
            const float t = (float)i / 255.0f, k = t * t * (3.0f - 2.0f * t);
            const float r = center.r + (edge.r - center.r) * k, g = center.g + (edge.g - center.g) * k, b = center.b + (edge.b - center.b) * k;
            for (int d = 0; d < 4; ++d) {
                pal[d][i] = __builtin_bswap16(pack((uint8_t)constrain(r + D[d], 0.0f, 255.0f),
                                                   (uint8_t)constrain(g + D[d] * 0.5f, 0.0f, 255.0f),
                                                   (uint8_t)constrain(b + D[d], 0.0f, 255.0f)));
            }
        }
        for (int y = 0, i = 0; y < W; ++y) {
            const uint16_t* a = pal[(y & 1) * 2];
            const uint16_t* b = pal[(y & 1) * 2 + 1];
            for (int x = 0; x < W; x += 2, i += 2) {
                buf[i]     = a[s_dist[i]];
                buf[i + 1] = b[s_dist[i + 1]];
            }
        }
    }
}
