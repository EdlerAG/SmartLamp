#pragma once
#include <string.h>
#include "Config.h"
#include "core/Types.h"
#include "utils/Crc32.h"

/**
 * Картинка чи гіфка від сервера, .mbx. Заголовок на 16 байтів (MbxHeader), далі кадри 240×240:
 *   MBX5: RGB565 без стиснення. Так приходять фото.
 *   MBX6: JPEG. Спершу таблиця «звідки кадр, скільки в ньому байтів», потім самі кадри.
 */
class MbxFile {
    const uint8_t* file;
public:
    struct Span { uint32_t at, size; };

    explicit MbxFile(const uint8_t* f) : file(f) {}
    const MbxHeader& head() const { return *(const MbxHeader*)file; }

    bool    packed() const { return file[3] == '6'; }
    uint8_t frames() const { return head().num_frames; }
    uint8_t stepMs() const {                                        // 33..250
        const uint32_t ms = packed() ? head().step_ms : 1000U / max<uint32_t>(1, head().fps);
        return (uint8_t)constrain(ms, 33U, 250U);
    }

    const uint16_t* raw(uint8_t i) const { return (const uint16_t*)(file + sizeof(MbxHeader) + min<size_t>(i, Config::MBX_MAX_RAW - 1) * Config::FRAME_BYTES_RGB565); }
    Span            span(uint8_t i) const { Span s; memcpy(&s, file + sizeof(MbxHeader) + (size_t)i * sizeof(Span), sizeof(s)); return s; }
    const uint8_t*  at(uint32_t offset) const { return file + offset; }

    // Чи файл цілий: після цього жоден кадр не виведе за його межі
    bool valid(size_t len) const {
        if (len <= sizeof(MbxHeader) || memcmp(file, "MBX", 3) != 0 || frames() == 0) return false;
        if (packed()) {
            const size_t body = sizeof(MbxHeader) + (size_t)frames() * sizeof(Span);
            if (len <= body) return false;
            for (int i = 0; i < frames(); ++i) {
                const Span s = span((uint8_t)i);
                if (s.at < body || s.at >= len || s.size == 0 || s.size > len - s.at) return false;
            }
        } else if (file[3] != '5' || len < sizeof(MbxHeader) + (size_t)frames() * Config::FRAME_BYTES_RGB565) {
            return false;
        }
        return head().crc32 == 0 || Crc32::calculate(file + sizeof(MbxHeader), len - sizeof(MbxHeader)) == head().crc32;
    }
};
