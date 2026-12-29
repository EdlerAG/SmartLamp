#pragma once
#include <Arduino.h>
#include <freertos/FreeRTOS.h>
#ifdef ESP_PLATFORM
#include <freertos/task.h>
#endif
#include "core/MbxFile.h"
#include "ui/JpegFrame.h"

/**
 * Кадри гіфки, готові до показу. Стиснені розпаковує власна задача наперед, доки екран показує попередні:
 * у трьох буферах лежать кадр, що на екрані, і два наступні. Нестиснені віддаються просто з файлу.
 */
class GifReel {
public:
    struct Picture {
        const uint16_t* px;
        uint32_t stamp;                                             // нова на кожен розпакований кадр: той самий буфер, а картинка вже інша
        Picture(const uint16_t* p = nullptr, uint32_t s = 0) : px(p), stamp(s) {}
        explicit operator bool() const { return px != nullptr; }
        bool operator==(const Picture& o) const { return px == o.px && stamp == o.stamp; }
    };

    // ---- Ядро 1: показ

    // Просить кадр i і два після нього. Порожньо: ще розпаковується
    Picture want(const uint8_t* file, uint8_t i) {
        const MbxFile f(file);
        if (!f.packed()) return {f.raw(i), 0};
        if (!prepare()) return {};
        portENTER_CRITICAL(&mux);
        const bool open = file != closed;
        if (open && (film != file || at != i)) {
            if (film != file) forget();
            film = file;
            at = i;
        }
        portEXIT_CRITICAL(&mux);
        if (!open) return {};
        wake();
        return look(file, i);
    }

    // Чи готовий кадр, якого вже просили
    Picture look(const uint8_t* file, uint8_t i) const {
        const MbxFile f(file);
        if (!f.packed()) return {f.raw(i), 0};
        if (film == file)
            for (const Slot& s : slots) if (s.ready && s.frame == i) return {s.px, s.stamp};
        return {};
    }

    // Те саме, але трохи чекає: потрібно лише для найпершого кадру або коли розпаковка не встигла
    Picture await(const uint8_t* file, uint8_t i, uint32_t ms) const {
        const uint32_t since = millis();
        for (;;) {
            const Picture p = look(file, i);
            if (p || film != file || millis() - since >= ms) return p;
            pause();
        }
    }

    // Скільки мегагерців треба, щоб устигати за кроком step_ms і мати запас. 0: розпаковувати нічого
    uint32_t mhzFor(uint32_t step_ms) const { return cycles_k * 10U / (step_ms * 6U); }
    uint32_t decodeUs() const { return decode_us; }
    volatile uint16_t late = 0;                                     // скільки разів кадру довелося чекати

    // ---- Ядро 0: заміна файлу

    // Після цього у file можна писати: ніхто його не читає й не читатиме до admit()
    void close(const uint8_t* file) {
        portENTER_CRITICAL(&mux);
        closed = file;
        if (film == file) { film = nullptr; forget(); }
        portEXIT_CRITICAL(&mux);
        while (reading == file) pause();
    }
    void admit() { closed = nullptr; }

    // ---- Задача розпаковки

    // Розпаковує один кадр. false: усе, що треба, вже готове
    bool step() {
        portENTER_CRITICAL(&mux);
        const uint8_t* file = film;
        Slot* slot = nullptr;
        uint8_t frame = 0;
        if (file) {
            const uint8_t n = MbxFile(file).frames();
            const uint8_t window[SLOTS] = {at, (uint8_t)((at + 1) % n), (uint8_t)((at + 2) % n)};
            for (int k = 0; k < SLOTS && !slot; ++k) {
                if (holds(window[k])) continue;
                frame = window[k];
                for (Slot& s : slots) if (!s.ready || (s.frame != window[0] && s.frame != window[1] && s.frame != window[2])) { slot = &s; break; }
            }
        }
        if (slot) {
            slot->ready = false;
            reading = file;
        }
        portEXIT_CRITICAL(&mux);
        if (!slot) return false;

        const uint32_t started = micros();
        const MbxFile f(file);
        const MbxFile::Span s = f.span(frame);
        jpeg.decode(f.at(s.at), s.size, slot->px);
        const uint32_t us = micros() - started;
        decode_us = decode_us ? (decode_us * 7 + us) / 8 : us;
        cycles_k = decode_us * getCpuFrequencyMhz() / 1000U;

        portENTER_CRITICAL(&mux);
        if (film == file) {                                         // поки розпаковували, гіфку могли замінити
            slot->frame = frame;
            slot->stamp = ++stamps;
            slot->ready = true;
        }
        reading = nullptr;
        portEXIT_CRITICAL(&mux);
        return true;
    }

private:
    static constexpr int SLOTS = 3;
    struct Slot {
        uint16_t* px = nullptr;
        volatile bool ready = false;
        volatile uint8_t frame = 0;
        volatile uint32_t stamp = 0;
    };

    Slot     slots[SLOTS];
    JpegFrame jpeg;
    const uint8_t* volatile film = nullptr;                         // що граємо
    const uint8_t* volatile closed = nullptr;                       // цей файл саме переписують
    const uint8_t* volatile reading = nullptr;
    volatile uint8_t at = 0;
    uint32_t stamps = 0;
    volatile uint32_t decode_us = 0, cycles_k = 0;
    portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;

    bool holds(uint8_t frame) const {
        for (const Slot& s : slots) if (s.ready && s.frame == frame) return true;
        return false;
    }
    void forget() { for (Slot& s : slots) s.ready = false; }

#ifdef ESP_PLATFORM
    TaskHandle_t task = nullptr;
    bool failed = false;

    // Пам'ять і задача з'являються разом із першою гіфкою
    bool prepare() {
        if (task) return true;
        if (failed) return false;
        failed = true;
        if (!jpeg.begin()) return false;
        for (Slot& s : slots) {
            s.px = (uint16_t*)heap_caps_aligned_alloc(32, Config::FRAME_BYTES_RGB565, MALLOC_CAP_SPIRAM);
            if (!s.px) return false;
            memset(s.px, 0, Config::FRAME_BYTES_RGB565);
        }
        // Поруч із малюванням і нарівні з ним: екран майже весь час лише чекає на свій кадр
        if (xTaskCreatePinnedToCore([](void* self) { ((GifReel*)self)->run(); }, "GifReel", 4096, this, 1, &task, 1) != pdPASS) task = nullptr;
        return task != nullptr;
    }
    void run() {
        for (;;) {
            ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
            while (step()) {}
        }
    }
    void wake() { xTaskNotifyGive(task); }
    static void pause() { vTaskDelay(1); }
public:
    uint32_t stackFree() const { return task ? (uint32_t)uxTaskGetStackHighWaterMark(task) : 0; }
#else
    bool prepare() {
        for (Slot& s : slots) if (!s.px) s.px = (uint16_t*)calloc(1, Config::FRAME_BYTES_RGB565);
        return true;
    }
    void wake() {}
    static void pause();                                            // у тесті: на що подивитися, доки чекаємо
#endif
};
