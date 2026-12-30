// Поправка на нагрівання корпусу: без завищення, заниження і стрибків. Запускає test_frame_pace.py
#include <cstdio>
#include <cstdlib>
#include "hardware/RoomClimate.h"

static int failed = 0;
#define CHECK(x) do { if (!(x)) { printf("рядок %d: %s\n", __LINE__, #x); ++failed; } } while (0)

// Сирі покази датчика під час трьох справжніх холодних запусків (хвилини, градуси)
struct Pt { float min, t; };
static const Pt RUN_A[] = {{0,22.2f},{5,22.3f},{9,22.4f},{14,22.6f},{19,22.7f},{25,22.9f},{31,23.0f},{41,23.1f},{51,23.2f},{56,23.3f}};
static const Pt RUN_B[] = {{0,22.0f},{5,22.1f},{10,22.3f},{15,22.4f},{25,22.5f},{36,22.7f},{46,22.8f},{61,23.0f},{76,23.1f},{102,23.2f},{145,23.3f},{201,23.3f}};
static const Pt RUN_C[] = {{0,22.0f},{5,22.0f},{10,22.2f},{17,22.4f},{33,22.6f},{43,22.7f},{58,22.8f},{78,22.9f},{99,22.9f},{128,23.0f},{188,23.0f}};

template <int N> static void replay(const Pt (&run)[N]) {
    RoomClimate c;
    c.begin(0.0f);
    float lo = 99, hi = -99, was = 0;
    int k = 0;
    for (float s = 0; s <= run[N - 1].min * 60; s += 2.5f) {
        while (k < N - 2 && s > run[k + 1].min * 60) ++k;
        const float f = (s / 60 - run[k].min) / (run[k + 1].min - run[k].min);
        const float raw = run[k].t + (run[k + 1].t - run[k].t) * f + (rand() % 5 - 2) * 0.02f;
        const float chip = raw + 30 + (rand() % 9 - 4);             // навантаження процесора стрибає
        c.feed(raw, 60, chip, 2.5f, 0, 0);
        const float now = c.temperature();
        if (s > 0) CHECK(fabsf(now - was) < 0.11f);
        was = now;
        lo = fminf(lo, now);
        hi = fmaxf(hi, now);
    }
    printf("показ %.1f..%.1f (датчик %.1f..%.1f)\n", lo, hi, run[0].t, run[N - 1].t);
    CHECK(hi - lo <= 0.55f);                                        // сам датчик за цей час «нагрів» кімнату на 1,0..1,3
    CHECK(fabsf(was - run[0].t) <= 0.45f);                          // і врешті показуємо ту саму кімнату, що й на початку
}

int main() {
    replay(RUN_A); replay(RUN_B); replay(RUN_C);

    RoomClimate c;                                                  // на межі двох чисел цифра не блимає
    c.begin(0.0f);
    int flips = 0;
    for (int i = 0; i < 4000; ++i) flips += c.feed(22.25f + (i & 1 ? 0.03f : -0.03f), 50, 22, 2.5f, 0, 0);
    CHECK(flips <= 2);

    RoomClimate hot;                                                // після перезапуску тепло не губиться
    hot.beginWarm(23.2f, 53.2f);
    hot.feed(23.2f, 64, 53.2f, 0, 0, 0);
    CHECK(fabsf(hot.temperature() - 22.0f) < 0.11f);
    CHECK(hot.humidity() > 67 && hot.humidity() < 71);              // біля теплого датчика 64 %, у кімнаті більше

    RoomClimate back;                                               // вимкнули на десять хвилин
    back.begin(0.0f);
    back.feed(23.0f, 60, 50, 2.5f, 0, 0);
    back.recall(1.2f, 600, 5);
    CHECK(back.warmth() > 0.9f && back.warmth() < 1.0f);
    back.recall(1.2f, 86400, 5);                                    // а після доби від нього нічого не лишилося
    CHECK(back.warmth() < 1.0f);

    RoomClimate win;                                                // відчинене вікно видно за кілька хвилин
    win.beginWarm(23.2f, 53.2f);
    for (int i = 0; i < 100; ++i) win.feed(23.2f, 60, 53.2f, 2.5f, 0, 0);
    const float before = win.temperature();
    for (int i = 0; i < 72; ++i) win.feed(21.7f, 60, 51.7f, 2.5f, 0, 0);
    CHECK(before - win.temperature() > 1.3f);

    win.hurry();                                                    // ручна поправка діє одразу
    win.feed(21.7f, 60, 51.7f, 2.5f, 1.0f, 0);
    CHECK(win.temperature() > before - 0.7f);
    if (!failed) printf("усе гаразд\n");
    return failed ? 1 : 0;
}
