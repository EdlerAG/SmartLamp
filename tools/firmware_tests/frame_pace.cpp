// Нерухомий екран не підморгує, а яскравість змінюється плавно. Запускає test_frame_pace.py
#include <cstdio>
#include <cstdlib>
#include <initializer_list>
#include "ui/FramePace.h"

static int failed = 0;
#define CHECK(x) do { if (!(x)) { printf("рядок %d: %s\n", __LINE__, #x); ++failed; } } while (0)

// Найбільший крок яскравості між сусідніми кадрами й час, за який вона дійшла до потрібної
static void ride(LightFade& l, uint32_t& now, int goal, int& step, int& took) {
    step = took = 0;
    int was = l.at(now);
    l.aim((uint16_t)goal, now);
    while (l.fading(now)) {
        now += 33;
        took += 33;
        const int is = l.at(now);
        CHECK(goal < was ? is <= was && is >= goal : is >= was && is <= goal);
        step = abs(is - was) > step ? abs(is - was) : step;
        was = is;
    }
    CHECK(l.at(now) == goal);
}

int main() {
    CHECK(LightFade::forLevel(255) == 256 && LightFade::forLevel(130) == 256 && LightFade::forLevel(101) == 256);
    CHECK(LightFade::forLevel(60) == 85 && LightFade::forLevel(45) == 70 && LightFade::forLevel(1) == 36);

    for (uint32_t start : {1000u, 0xFFFFFF00u}) {                   // і тоді, коли millis() якраз переповнюється
        uint32_t now = start;
        LightFade l;
        int step, took;
        CHECK(l.at(now) == 256 && !l.fading(now));
        ride(l, now, LightFade::forLevel(45), step, took);          // ніч: гасне без ривка
        CHECK(step <= 14 && took <= 990);
        ride(l, now, 256, step, took);                              // торкнулися: прокидається швидко
        CHECK(took <= 264);
        l.aim(70, now);
        now += 300;
        const int mid = l.at(now);
        l.aim(256, now);                                            // передумали на півдорозі: без стрибка
        CHECK(l.at(now) == mid && mid > 70 && mid < 256);
        now += 50000;
        CHECK(l.at(now) == 256 && !l.fading(now));
        l.jump(85);
        CHECK(l.at(now) == 85 && !l.fading(now));
    }

    // Година паузи, екран перевіряємо раз на секунду. Було 21600 передач
    StillPicture p;
    uint32_t now = 5000;
    int sent = 0;
    auto frame = [&](bool same) { if (same && p.canSkip(now)) return false; p.sent(same, now); ++sent; return true; };
    CHECK(frame(false));
    CHECK(frame(true));                                             // повтор на випадок, якщо перший зіпсувався дорогою
    for (int i = 0; i < 3600; ++i) { now += 1000; frame(true); }
    CHECK(sent >= 60 && sent <= 63);
    CHECK(frame(false) && frame(false) && frame(true) && !frame(true));
    printf("за годину паузи передано %d кадрів\n", sent - 3);
    return failed ? 1 : 0;
}
