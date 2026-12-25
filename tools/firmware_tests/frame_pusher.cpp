// Передача кадрів між ядрами на справжніх потоках. Запускає test_frame_pusher.py
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <thread>
#include <algorithm>
#include <cmath>

// ---- Рівно стільки FreeRTOS, Arduino й LovyanGFX, скільки бачить FramePusher.h
using Clock = std::chrono::steady_clock;
static const auto t0 = Clock::now();
static uint32_t micros() { return (uint32_t)std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - t0).count(); }
static uint32_t millis() { return micros() / 1000; }
static void napMs(uint32_t ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }

struct Gate { std::mutex m; std::condition_variable cv; uint32_t n = 0; };
using SemaphoreHandle_t = Gate*;
using TaskHandle_t = Gate*;
#define pdTRUE 1
#define pdPASS 1
#define portMAX_DELAY 0xFFFFFFFFu
#define pdMS_TO_TICKS(x) ((uint32_t)(x))
#define DMA_ATTR
static int waitGate(Gate* g, uint32_t ms, bool all) {
    std::unique_lock<std::mutex> l(g->m);
    auto ready = [&] { return g->n > 0; };
    if (ms == portMAX_DELAY) g->cv.wait(l, ready); else if (!g->cv.wait_for(l, std::chrono::milliseconds(ms), ready)) return 0;
    if (all) g->n = 0; else --g->n;
    return 1;
}
static std::atomic<int> lose_notify{0};
static thread_local Gate* me = nullptr;
static SemaphoreHandle_t xSemaphoreCreateBinary() { return new Gate; }
static int xSemaphoreTake(Gate* g, uint32_t ms) { return waitGate(g, ms, false); }
static void xSemaphoreGive(Gate* g) { std::lock_guard<std::mutex> l(g->m); g->n = 1; g->cv.notify_all(); }
static void xTaskNotifyGive(Gate* g) { if (lose_notify > 0) { --lose_notify; return; } std::lock_guard<std::mutex> l(g->m); ++g->n; g->cv.notify_all(); }
static void ulTaskNotifyTake(int, uint32_t ms) { waitGate(me, ms, true); }
static void vTaskDelay(uint32_t ms) { napMs(ms); }
static uint32_t uxTaskGetStackHighWaterMark(Gate*) { return 1000; }
static int xTaskCreatePinnedToCore(void (*f)(void*), const char*, int, void* arg, int, Gate** out, int) {
    Gate* g = new Gate; *out = g;
    std::thread([=] { me = g; f(arg); }).detach();
    return pdPASS;
}
using std::max; using std::min;

static uint16_t page[2][240 * 240];
static std::atomic<const uint16_t*> on_wire{nullptr};
static std::atomic<int> torn{0}, sent{0}, hang_ms{0};
namespace lgfx { struct swap565_t {}; }
struct LGFX_GC9A01 {
    int rot = 0;
    int getRotation() { return rot; } void setRotation(int r) { rot = r; }
    void startWrite() {} void setAddrWindow(int, int, int, int) {} void writePixelsDMA(const lgfx::swap565_t*, int) {}
    void waitDMA() { if (hang_ms > 0) napMs(hang_ms.exchange(0)); }
    void endWrite() { on_wire = nullptr; ++sent; }
};
namespace Gfx {
    inline void screenChord(int, int& a, int& b) { a = 0; b = 240; }
    inline void turnRow(uint16_t*, const uint16_t* px, int y, int, int, float, float, uint16_t) {
        on_wire = px;
        if (px[y * 240] != px[0]) ++torn;                           // хтось малює в кадр, який саме передається
        if (y % 40 == 0) napMs(1);
    }
}
#include "ui/FramePusher.h"

static int failed = 0;
#define CHECK(x) do { if (!(x)) { printf("рядок %d: %s\n", __LINE__, #x); ++failed; } } while (0)

int main() {
    static LGFX_GC9A01 lcd;
    static FramePusher pusher(lcd);
    CHECK(pusher.begin() && pusher.async());
    int n = 0, dropped = 0;
    uint16_t mark = 1;
    auto frame = [&] {
        for (auto& p : page[n]) p = mark;
        ++mark;
        FramePusher::Frame f; f.px = page[n];
        if (pusher.push(f)) n ^= 1; else ++dropped;
    };

    for (int i = 0; i < 300; ++i) frame();
    CHECK(pusher.waitIdle());
    CHECK(dropped == 0 && sent == 300 && pusher.stalls == 0);

    // Розтягнута передача триває, скільки просили, але не затримує того, хто вже чекає
    {
        FramePusher::Frame f; f.px = page[n ^ 1];
        auto lasts = [&](int spread, bool wanted) {
            f.spread_ms = (uint8_t)spread;
            const uint32_t a = millis();
            const int was = sent;
            CHECK(pusher.push(f));
            if (wanted) CHECK(pusher.waitIdle()); else while (sent == was) napMs(1);
            return (int)(millis() - a);
        };
        const int plain = lasts(0, false);
        CHECK(lasts(250, false) >= 230);
        CHECK(lasts(250, true) < plain + 60);
        sent = 300;
    }

    lose_notify = 1;                                                // сповіщення загубилося: лікується саме
    for (int i = 0; i < 40; ++i) frame();
    CHECK(pusher.waitIdle());
    CHECK(dropped == 1 && sent == 339 && pusher.stalls == 1);

    hang_ms = 900;                                                  // передача застрягла майже на секунду
    const uint32_t began = millis();
    uint32_t longest = 0;
    while (millis() - began < 1300) { const uint32_t a = millis(); frame(); longest = max(longest, millis() - a); }
    CHECK(pusher.waitIdle());
    CHECK(longest < 400);                                           // головний цикл ні разу не став надовго
    CHECK(pusher.stalls >= 3);
    const int before = sent;
    napMs(50);
    CHECK(sent == before);                                          // зайві нагадування не малюють старий кадр удруге
    CHECK(torn == 0);
    printf("передано %d, пропущено %d, затримок %d, порваних %d\n", (int)sent, dropped, (int)pusher.stalls, (int)torn);
    fflush(stdout);
    _Exit(failed ? 1 : 0);
}
