#pragma once
#include <Arduino.h>
#include <atomic>
#include "Config.h"

/**
 * Обкладинка пісні на весь екран.
 * Core 0 завантажує нову в запасний буфер, Core 1 між кадрами міняє буфери місцями, тож кадр ніколи не рветься.
 * Поруч лежить половинна копія: з неї малюється зменшена обкладинка, щоб на льоту не мерехтіли дрібні деталі.
 */
class CoverArt {
public:
    static constexpr int    SIZE = 240, HALF = 120;
    static constexpr size_t BYTES = SIZE * SIZE * 2;

    // Буфер, куди Core 0 пише нову обкладинку; nullptr, якщо попередню ще не забрали
    uint8_t* beginLoad() {
        if (ready.load(std::memory_order_acquire)) return nullptr;
        if (!back) back = (uint16_t*)ps_malloc(BYTES + HALF * HALF * 2);
        return (uint8_t*)back;
    }

    void finishLoad(const char* track) {
        uint16_t* half = back + SIZE * SIZE;
        for (int y = 0; y < HALF; ++y) {
            const uint16_t* a = back + y * 2 * SIZE;
            for (int x = 0; x < HALF; ++x, a += 2) *half++ = average(a[0], a[1], a[SIZE], a[SIZE + 1]);
        }
        strncpy(back_track, track, sizeof(back_track) - 1);
        ready.store(true, std::memory_order_release);
    }

    // Core 1: true, якщо прийшла нова обкладинка
    bool take() {
        if (!ready.load(std::memory_order_acquire)) return false;
        std::swap(front, back);
        memcpy(track, back_track, sizeof(track));
        ready.store(false, std::memory_order_release);
        return true;
    }

    bool isFor(const char* id) const { return front && id[0] && strncmp(track, id, sizeof(track) - 1) == 0; }
    const uint16_t* full() const { return front; }
    const uint16_t* half() const { return front ? front + SIZE * SIZE : nullptr; }

private:
    static uint16_t average(uint16_t a, uint16_t b, uint16_t c, uint16_t d) {
        auto wide = [](uint16_t be) { const uint32_t v = __builtin_bswap16(be); return (v | (v << 16)) & 0x07E0F81FU; };
        const uint32_t sum = ((wide(a) + wide(b) + wide(c) + wide(d)) >> 2) & 0x07E0F81FU;
        return __builtin_bswap16((uint16_t)(sum | (sum >> 16)));
    }

    uint16_t* front = nullptr;
    uint16_t* back  = nullptr;
    char      track[36]      = "";
    char      back_track[36] = "";
    std::atomic<bool> ready{false};
};
