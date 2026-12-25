// Поруч із роутером передавач тихіший, далеко гучний, а на межі не стрибає. Запускає test_frame_pace.py
#include <cstdio>
#include <initializer_list>
#include "network/RadioPower.h"

static int failed = 0;
#define CHECK(x) do { if (!(x)) { printf("рядок %d: %s\n", __LINE__, #x); ++failed; } } while (0)

int main() {
    using namespace RadioPower;
    CHECK(pick(-31, FULL) == LOW_NEAR);
    CHECK(pick(0, LOW_NEAR) == FULL);                               // рівень невідомий: не ризикуємо
    for (int rssi = -127; rssi < -62; ++rssi) for (int8_t was : {FULL, MIDDLE, LOW_NEAR}) CHECK(pick(rssi, was) == FULL);
    // Сигнал тремтить на 4 дБ навколо будь-якого рівня: потужність після першого рішення змінюється щонайбільше раз
    for (int base = -80; base <= -20; ++base) for (int8_t start : {FULL, MIDDLE, LOW_NEAR}) {
        int8_t p = pick(base, start);
        int flips = 0;
        for (int i = 0; i < 200; ++i) {
            const int8_t next = pick(base + (i % 2 ? 2 : -2), p);
            flips += next != p;
            p = next;
        }
        CHECK(flips <= 2);
    }
    // Відходимо від роутера: гучність лише зростає
    int8_t p = LOW_NEAR;
    for (int rssi = -30; rssi >= -90; --rssi) { const int8_t next = pick(rssi, p); CHECK(next >= p); p = next; }
    CHECK(p == FULL);
    return failed ? 1 : 0;
}
