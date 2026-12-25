#pragma once
#include "ui/DisplayDriver.h"
#include "ui/Gfx.h"
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>

/**
 * Передає готові кадри на дисплей з ядра 0, поки ядро 1 уже малює наступний у другому буфері.
 * Кадр можна віддати наперед із часом показу: тоді крок між кадрами рівний, навіть якщо малювали їх різний час.
 */
class FramePusher {
public:
    struct Frame {
        const uint16_t* px = nullptr;
        int16_t  angle = 0;                                         // поворот екрана в корпусі, 0..359
        uint16_t light = 256;                                       // яскравість 0..256: GC9A01 без власного притлумлення
        uint32_t due_ms = 0;                                        // коли показати; 0: одразу
        uint8_t  spread_ms = 0;                                     // розтягнути передачу на стільки: десять коротких ривків струму на секунду видно оком, рівну течію ні
        bool     rested = false;                                    // перед ним екран навмисно стояв: це не затримка
    };

    explicit FramePusher(LGFX_GC9A01& lcd_) : lcd(lcd_) {}

    // false: другого ядра не вийшло задіяти, кадри передає той, хто малює
    bool begin() {
        idle = xSemaphoreCreateBinary();
        if (!idle) return false;
        xSemaphoreGive(idle);
        if (xTaskCreatePinnedToCore([](void* self) { ((FramePusher*)self)->run(); }, "FramePush", 3072, this, 3, &task, 0) != pdPASS) task = nullptr;
        return task != nullptr;
    }
    bool async() const { return task != nullptr; }
    uint32_t stackFree() const { return task ? (uint32_t)uxTaskGetStackHighWaterMark(task) : 0; }

    // Чекає, поки попередній кадр піде на екран. Після цього його буфер вільний. false: передача застрягла, спробуй згодом
    bool waitIdle() {
        if (!task) return true;
        if (!takeIdle()) return false;
        xSemaphoreGive(idle);
        return true;
    }

    // false: попередній кадр ще не пішов, цей пропускаємо
    bool push(const Frame& f) {
        if (!task) { send(f); return true; }
        if (!takeIdle()) return false;
        frame = f;
        pending = true;
        xTaskNotifyGive(task);
        return true;
    }

    volatile uint16_t stalls = 0;                                   // скільки разів передача не встигла за WAIT_MS

    volatile uint32_t push_us = 0;                                  // скільки тривала передача останнього кадру
    volatile uint32_t frames = 0;

    // Найдовша пауза між кадрами від попереднього запитання, мс: одразу видно, чи крок рівний
    uint32_t takeWorstGapMs() {
        const uint32_t g = worst_gap_us;
        worst_gap_us = 0;
        return (g + 500) / 1000;
    }

private:
    LGFX_GC9A01&      lcd;
    TaskHandle_t      task = nullptr;
    SemaphoreHandle_t idle = nullptr;
    Frame             frame;
    volatile bool     hurry = false;                                // на кадр, що передається, вже чекають: далі без пауз
    volatile bool     pending = false;                              // у frame лежить кадр, якого ще не передали
    uint32_t          stuck_since_ms = 0;
    uint32_t          last_us = 0;
    volatile uint32_t worst_gap_us = 0;

    static constexpr uint32_t WAIT_MS = 250, GIVE_UP_MS = 8000;

    // Нескінченно не чекаємо: через один кадр не мають зупинитися кнопки, світло й таймер
    bool takeIdle() {
        hurry = true;
        const bool taken = xSemaphoreTake(idle, pdMS_TO_TICKS(WAIT_MS)) == pdTRUE;
        hurry = false;
        if (taken) { stuck_since_ms = 0; return true; }
        const uint32_t now = millis();
        if (!stuck_since_ms) stuck_since_ms = now ? now : 1;
        if (stalls < 65535) stalls = stalls + 1;
        // Не ожила сама: збій із записом усіх задач (його прочитає сервер) кращий за завмерлий екран
        if (now - stuck_since_ms > GIVE_UP_MS) abort();
        xTaskNotifyGive(task);                                      // раптом загубилося саме сповіщення
        return false;
    }

    void run() {
        for (;;) {
            ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
            if (!pending) continue;
            const int32_t early = frame.due_ms ? (int32_t)(frame.due_ms - millis()) : 0;
            if (early > 0 && early <= 50) vTaskDelay(pdMS_TO_TICKS(early));
            send(frame);
            pending = false;
            xSemaphoreGive(idle);
            vTaskDelay(pdMS_TO_TICKS(2));                           // на цьому ядрі ще мережа: хай як густо йдуть кадри, час є і їй
        }
    }

    // Рядками: поки один передається через DMA, у другому буфері рахується наступний, одразу з поворотом
    // і притлумленням. Кути поза круглим екраном не передаємо
    void send(const Frame& f) {
        if (!f.px) return;
        const uint32_t started = micros();
        if (last_us && !f.rested) worst_gap_us = max((uint32_t)worst_gap_us, started - last_us);
        last_us = started;

        // Кут у межах 10° від 0, 90, 180 чи 270 фіксуємо апаратно: пікселі 1:1, без жодного розмиття
        const uint8_t hw_rot = ((f.angle + 45) / 90) % 4;
        int16_t residual = f.angle - (hw_rot * 90);
        if (residual > 180) residual -= 360;
        const bool straight = abs(residual) <= 10;
        const uint8_t rotation = straight ? hw_rot : 0;
        if (lcd.getRotation() != rotation) lcd.setRotation(rotation);
        const float a = straight ? 0.0f : (float)f.angle * 0.017453293f, c = cosf(a), s = sinf(a);

        constexpr int BLOCK = 8;                                    // одне вікно на вісім рядків: команд менше, а зайвих пікселів мало
        static DMA_ATTR uint16_t s_line[2][240];
        uint8_t n = 0;
        uint32_t rest_us = 0;
        lcd.startWrite();
        for (int top = 0; top < 240; top += BLOCK) {
            if (f.spread_ms) {
                const uint32_t from = micros(), at = started + (uint32_t)f.spread_ms * 1000U * top / 240U;
                for (int32_t left; !hurry && (left = (int32_t)(at - micros())) >= 1000;) vTaskDelay(pdMS_TO_TICKS(min<int32_t>(left / 1000, 3)));
                rest_us += micros() - from;
            }
            int xa, xb;
            Gfx::screenChord(top < 120 ? top + BLOCK - 1 : top, xa, xb);
            lcd.setAddrWindow(xa, top, xb - xa, BLOCK);
            for (int y = top; y < top + BLOCK; ++y, n ^= 1) {
                Gfx::turnRow(s_line[n], f.px, y, xa, xb, c, s, f.light);
                lcd.writePixelsDMA((const lgfx::swap565_t*)s_line[n], xb - xa);
            }
        }
        lcd.waitDMA();
        lcd.endWrite();
        push_us = micros() - started - rest_us;
        ++frames;
    }
};
