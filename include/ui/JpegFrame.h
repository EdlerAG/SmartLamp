#pragma once
#include <Arduino.h>
#ifdef ESP_PLATFORM
#include <esp_heap_caps.h>
#include <esp_jpeg_dec.h>
#else
#include <lgfx/utility/lgfx_tjpgd.h>
#endif

/**
 * Розпаковує кадр гіфки: JPEG 240×240 у пікселі екрана (RGB565, старший байт перший).
 * На лампі це робить бібліотека Espressif з прискоренням ESP32-S3, у тесті на комп'ютері звичайна з LovyanGFX.
 */
class JpegFrame {
    static constexpr int SIZE = 240;
public:
    // Рядок пікселів із відомою решіткою замість округлення: на 65 тисячах кольорів плавні переходи не йдуть смугами
    static void dither(uint16_t* out, const uint8_t* rgb, int n, int x, int y) {
        static constexpr uint8_t BAYER[4][4] = {{0, 4, 1, 5}, {6, 2, 7, 3}, {1, 5, 0, 4}, {7, 3, 6, 2}};
        const uint8_t* row = BAYER[y & 3];
        for (const uint16_t* end = out + n; out != end; ++x, rgb += 3) {
            const uint32_t d = row[x & 3];
            const uint32_t r = min<uint32_t>(rgb[0] + d, 255), g = min<uint32_t>(rgb[1] + (d >> 1), 255), b = min<uint32_t>(rgb[2] + d, 255);
            *out++ = (uint16_t)((r & 0xF8U) | g >> 5 | (g & 0x1CU) << 11 | (b & 0xF8U) << 5);
        }
    }

#ifdef ESP_PLATFORM
    bool begin() {
        if (band) return true;
        jpeg_dec_config_t c = {};
        c.output_type  = JPEG_PIXEL_FORMAT_RGB888;
        c.rotate       = JPEG_ROTATE_0D;
        c.block_enable = true;                                      // по 16 рядків: смужка вміщується у швидку внутрішню пам'ять
        if (jpeg_dec_open(&c, &dec) != JPEG_ERR_OK) return false;
        band = (uint8_t*)heap_caps_aligned_alloc(16, BAND, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
        return band != nullptr;
    }

    // Пошкоджений кадр лишиться частково старим, але межі буфера не перейде
    bool decode(const uint8_t* jpg, size_t len, uint16_t* out) {
        jpeg_dec_io_t io = {};
        jpeg_dec_header_info_t info = {};
        io.inbuf     = (uint8_t*)jpg;
        io.inbuf_len = (int)len;
        io.outbuf    = band;
        int bands = 0, need = 0;
        if (jpeg_dec_parse_header(dec, &io, &info) != JPEG_ERR_OK || info.width != SIZE || info.height != SIZE) return false;
        if (jpeg_dec_get_outbuf_len(dec, &need) != JPEG_ERR_OK || need > (int)BAND) return false;
        if (jpeg_dec_get_process_count(dec, &bands) != JPEG_ERR_OK) return false;
        for (int y = 0; bands-- > 0;) {
            if (jpeg_dec_process(dec, &io) != JPEG_ERR_OK) return false;
            const int rows = min(io.out_size / (SIZE * 3), SIZE - y);
            for (int i = 0; i < rows; ++i, ++y) dither(out + y * SIZE, band + i * SIZE * 3, SIZE, 0, y);
        }
        return true;
    }

private:
    static constexpr size_t BAND = SIZE * 16 * 3;
    jpeg_dec_handle_t dec = nullptr;
    uint8_t* band = nullptr;
#else
    static constexpr size_t POOL = 4096;
    bool begin() { return true; }

    bool decode(const uint8_t* jpg, size_t len, uint16_t* out) {
        struct Job { const uint8_t *in, *end; uint16_t* out; } job{jpg, jpg + len, out};
        lgfxJdec jd;
        auto read = [](void* dev, uint8_t* to, uint32_t want) -> uint32_t {
            Job& j = *(Job*)dev;
            const uint32_t n = min<uint32_t>(want, (uint32_t)(j.end - j.in));
            if (to) memcpy(to, j.in, n);
            j.in += n;
            return n;
        };
        auto draw = [](void* dev, void* bitmap, JRECT* r) -> uint32_t {
            const int w = (int)(r->right - r->left + 1);
            const uint8_t* rgb = (const uint8_t*)bitmap;
            for (uint32_t y = r->top; y <= r->bottom; ++y, rgb += w * 3) dither(((Job*)dev)->out + y * SIZE + r->left, rgb, w, (int)r->left, (int)y);
            return 1;
        };
        if (lgfx_jd_prepare(&jd, read, pool, POOL, &job) != JDR_OK || jd.width != SIZE || jd.height != SIZE) return false;
        return lgfx_jd_decomp(&jd, draw, 0) == JDR_OK;
    }

private:
    uint8_t pool[POOL];
#endif
};
