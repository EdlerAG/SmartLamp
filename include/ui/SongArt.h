#pragma once
#include <Arduino.h>
#include <utility>
#include "Config.h"

/**
 * Усе, що екран показує про пісню: платівка, обкладинка й кольори. Приходить від сервера одним пакетом:
 *   «ART1», id пісні (36 байтів), три кольори (9), is_mono, нулі до 64-го байта, платівка 136×136, обкладинка 240×240.
 * Буферів два: один на екрані, у другий завантажується наступна пісня. Core 1 міняє їх місцями між кадрами,
 * тож назва, платівка й обкладинка завжди належать одній пісні.
 */
class SongArt {
public:
    static constexpr int    SIZE = 240, HALF = 120;
    static constexpr size_t HEAD = 64, DISC = Config::VINYL_BYTES_RGB565, COVER = SIZE * SIZE * 2;
    static constexpr size_t WIRE = HEAD + DISC + COVER;

    // ---- Core 0: завантаження

    // Готує буфер під пісню id. Якщо там чекала інша, вона вже не потрібна.
    // stream: пакет прийде шматками через WebSocket; інакше його цілком пишуть у buffer() і кличуть received()
    bool begin(const char* id, bool stream) {
        if (!back) back = (uint8_t*)ps_malloc(WIRE + HALF * HALF * 2);
        if (!back) return false;
        portENTER_CRITICAL(&mux);
        strncpy(loading, id, sizeof(loading) - 1);
        stage = LOADING;
        flow = stream ? EXPECTED : CLOSED;
        touched_ms = millis();
        portEXIT_CRITICAL(&mux);
        return true;
    }

    // Шматок пакета із задачі WebSocket. Рештки пакета, від якого вже відмовилися, відкидаємо
    void write(size_t off, const uint8_t* data, size_t len) {
        if (stage != LOADING || off + len > WIRE) return;
        if (off == 0 && flow != CLOSED) flow = RUNNING;
        if (flow != RUNNING) return;
        memcpy(back + off, data, len);
        touched_ms = millis();
        if (off < HEAD && off + len >= HEAD && !ours()) { flow = EXPECTED; return; }
        if (off + len == WIRE) received();
    }

    uint8_t* buffer() { return back; }
    uint32_t touched() const { return touched_ms; }                  // коли прийшов останній шматок

    bool received() {
        portENTER_CRITICAL(&mux);
        const bool ok = stage == LOADING && ours();
        if (ok) stage = RECEIVED;
        portEXIT_CRITICAL(&mux);
        return ok;
    }

    // Половинна копія: з неї малюється зменшена обкладинка, щоб на льоту не мерехтіли дрібні деталі
    void finish() {
        if (stage != RECEIVED) return;
        const uint16_t* full_px = (const uint16_t*)(back + HEAD + DISC);
        uint16_t* half_px = (uint16_t*)(back + WIRE);
        for (int y = 0; y < HALF; ++y) {
            const uint16_t* a = full_px + y * 2 * SIZE;
            for (int x = 0; x < HALF; ++x, a += 2) *half_px++ = average(a[0], a[1], a[SIZE], a[SIZE + 1]);
        }
        move(RECEIVED, READY);
    }

    void cancel() { move(LOADING, EMPTY); }
    bool busy() const { return stage == LOADING || stage == RECEIVED; }
    bool isLoading(const char* id) const { return busy() && strncmp(loading, id, sizeof(loading) - 1) == 0; }

    // ---- Core 1: показ

    bool readyFor(const char* id) const { return stage == READY && id[0] && strncmp(idOf(back), id, ID - 1) == 0; }

    // Ставить завантажену пісню на екран. Попередня лишається в запасі, доки буфер не знадобиться
    bool take(const char* id) {
        portENTER_CRITICAL(&mux);
        const bool ok = readyFor(id);
        if (ok) {
            std::swap(front, back);
            stage = back ? READY : EMPTY;
            ++shown;
        }
        portEXIT_CRITICAL(&mux);
        return ok;
    }

    bool shows(const char* id) const { return front && id[0] && strncmp(idOf(front), id, ID - 1) == 0; }
    uint32_t        version() const { return shown; }                          // нова на кожну показану пісню
    const uint8_t*  colors() const { return front + 40; }                       // 3 × RGB, далі is_mono
    const uint16_t* disc()   const { return (const uint16_t*)(front + HEAD); }
    const uint16_t* full()   const { return (const uint16_t*)(front + HEAD + DISC); }
    const uint16_t* half()   const { return (const uint16_t*)(front + WIRE); }

private:
    enum Stage : uint8_t { EMPTY, LOADING, RECEIVED, READY };
    enum Flow  : uint8_t { CLOSED, EXPECTED, RUNNING };
    static constexpr size_t ID = 36;

    static const char* idOf(const uint8_t* buf) { return (const char*)buf + 4; }
    bool ours() const { return memcmp(back, "ART1", 4) == 0 && strncmp(idOf(back), loading, ID) == 0; }

    void move(Stage from, Stage to) {
        portENTER_CRITICAL(&mux);
        if (stage == from) stage = to;
        portEXIT_CRITICAL(&mux);
    }

    static uint16_t average(uint16_t a, uint16_t b, uint16_t c, uint16_t d) {
        auto wide = [](uint16_t be) { const uint32_t v = __builtin_bswap16(be); return (v | (v << 16)) & 0x07E0F81FU; };
        const uint32_t sum = ((wide(a) + wide(b) + wide(c) + wide(d)) >> 2) & 0x07E0F81FU;
        return __builtin_bswap16((uint16_t)(sum | (sum >> 16)));
    }

    uint8_t* front = nullptr;
    uint8_t* back  = nullptr;
    char     loading[ID] = "";
    volatile Stage stage = EMPTY;
    volatile Flow  flow = CLOSED;
    volatile uint32_t touched_ms = 0;
    uint32_t       shown = 0;
    portMUX_TYPE   mux = portMUX_INITIALIZER_UNLOCKED;
};
