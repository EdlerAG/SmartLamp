// Гіфка в JPEG: розпаковка, порядок кадрів і заміна файлу. Запускає test_gif_reel.py
#include <Arduino.h>
#include <vector>
uint32_t g_ms = 1000;
#include "ui/GifReel.h"

static GifReel* s_reel = nullptr;
static bool s_starve = false;                                       // розпаковка «не встигає»
void GifReel::pause() { ++g_ms; if (s_reel && !s_starve) s_reel->step(); }

static int fails = 0;
#define CHECK(x) do { if (!(x)) { ++fails; printf("%d: %s\n", __LINE__, #x); } } while (0)

static std::vector<uint8_t> load(const char* path) {
    FILE* f = fopen(path, "rb");
    std::vector<uint8_t> v;
    for (int c; (c = fgetc(f)) != EOF;) v.push_back((uint8_t)c);
    fclose(f);
    return v;
}

// Середня різниця з тим самим кадром від Pillow, у рівнях 0..255. Близько чотирьох дає сама решітка: тут її накладено двічі
static double differs(const uint16_t* px, const uint8_t* rgb) {
    double sum = 0;
    for (int i = 0; i < 240 * 240; ++i, rgb += 3) {
        const uint16_t v = __builtin_bswap16(px[i]);
        sum += abs((v >> 11) * 255 / 31 - rgb[0]) + abs(((v >> 5) & 63) * 255 / 63 - rgb[1]) + abs((v & 31) * 255 / 31 - rgb[2]);
    }
    return sum / (240 * 240 * 3);
}

int main(int, char** av) {
    std::vector<uint8_t> a = load(av[1]), b = load(av[2]);
    const std::vector<uint8_t> seen = load(av[3]);                  // кадри a очима Pillow
    const MbxFile film(a.data());
    const int n = film.frames();
    CHECK(film.valid(a.size()));
    CHECK(film.packed() && film.stepMs() == 80);

    GifReel reel;
    s_reel = &reel;
    CHECK(!reel.want(a.data(), 0));                                 // ще нічого не розпаковано
    for (int turn = 0, i = 0; turn < 2 * n + 3; ++turn, i = (i + 1) % n) {
        GifReel::Picture p = reel.want(a.data(), i);
        if (!p) p = reel.await(a.data(), i, 100);
        CHECK(p);
        while (reel.step()) {}
        const GifReel::Picture next = reel.look(a.data(), (i + 1) % n), after = reel.look(a.data(), (i + 2) % n);
        CHECK(next && after);
        CHECK(reel.look(a.data(), i) == p);                         // кадр на екрані ніхто не перезаписав
        CHECK(p.px != next.px && next.px != after.px);
        const double off = differs(p.px, seen.data() + (size_t)i * 240 * 240 * 3);
        if (off > 5.0) { ++fails; printf("frame %d differs by %.2f\n", i, off); }
    }

    // Не встигає: чекаємо не довше, ніж сказано
    s_starve = true;
    reel.want(a.data(), 3 % n);
    const uint32_t from = g_ms;
    CHECK(!reel.await(a.data(), 5 % n, 12));
    CHECK(g_ms - from == 12);
    s_starve = false;

    // Файл переписують: його не читають, доки не дозволять
    reel.close(a.data());
    CHECK(!reel.step());
    CHECK(!reel.want(a.data(), 0) && !reel.step());
    reel.admit();
    const GifReel::Picture back = (reel.want(a.data(), 0), reel.await(a.data(), 0, 100));
    CHECK(back && differs(back.px, seen.data()) < 5.0);
    // Інша гіфка: старі кадри не показуються
    CHECK(MbxFile(b.data()).valid(b.size()));
    CHECK(!reel.want(b.data(), 0));
    const GifReel::Picture other = reel.await(b.data(), 0, 100);
    CHECK(other && other.stamp != back.stamp && differs(other.px, seen.data()) > 10.0);

    // Обірваний чи зіпсований файл
    CHECK(!film.valid(a.size() - 1) && !film.valid(0) && !film.valid(15) && !film.valid(40));
    std::vector<uint8_t> bad = a;
    bad[a.size() / 2] ^= 0x55;
    CHECK(!MbxFile(bad.data()).valid(bad.size()));
    // Навіть якби таке дійшло до розпаковки, далі буфера вона не пише
    std::vector<uint16_t> guard(240 * 240 + 512, 0xBEEF);
    static JpegFrame jpeg;
    srand(7);
    for (int k = 0; k < 400; ++k) {
        const MbxFile::Span s = film.span(k % n);
        std::vector<uint8_t> jpg(a.begin() + s.at, a.begin() + s.at + s.size);
        for (int j = 0; j < 1 + k % 9; ++j) jpg[rand() % jpg.size()] = (uint8_t)rand();
        if (k % 5 == 0) jpg.resize(rand() % jpg.size() + 1);
        jpeg.decode(jpg.data(), jpg.size(), guard.data() + 256);
    }
    for (int j = 0; j < 256; ++j) if (guard[j] != 0xBEEF || guard[256 + 240 * 240 + j] != 0xBEEF) { ++fails; puts("wrote outside the frame"); break; }

    // Без стиснення кадри віддаються просто з файлу
    std::vector<uint8_t> raw(16 + 2 * 115200, 0);
    memcpy(raw.data(), "MBX5\x05\x02\x0a", 7);
    CHECK(MbxFile(raw.data()).valid(raw.size()) && MbxFile(raw.data()).stepMs() == 100);
    CHECK(!MbxFile(raw.data()).valid(raw.size() - 1));
    CHECK(reel.want(raw.data(), 1).px == (const uint16_t*)(raw.data() + 16 + 115200));
    printf("%d fails\n", fails);
    return fails ? 1 : 0;
}
