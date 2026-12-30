// Зміна пісні на лампі: справжні SongArt і SongSwitch, вигаданий сервер. Запускає test_song_switch.py
#include <Arduino.h>
uint32_t g_ms = 100000;
#include "core/AppState.h"
#include "ui/SongArt.h"
#include "ui/SongSwitch.h"
#include "ui/ScreenPace.h"
#include <vector>

static int failed = 0;
#define CHECK(x) do { if (!(x)) { printf("%s, рядок %d: %s\n", scene, __LINE__, #x); ++failed; } } while (0)

static std::vector<uint8_t> packet(const char* id, uint8_t color) {
    std::vector<uint8_t> p(SongArt::WIRE, color);
    memset(p.data(), 0, SongArt::HEAD);
    memcpy(p.data(), "ART1", 4);
    strcpy((char*)p.data() + 4, id);
    memset(p.data() + 40, color, 9);
    return p;
}

struct Lamp {
    AppState& st = *new AppState();
    SongArt& art = *new SongArt();
    bool visible = true;
    SongSwitch::Change last;

    void step(uint32_t ms = 0) { g_ms += ms; last = SongSwitch::step(st, art, visible, g_ms); }
    // Те, що робить OracleCloudService з повідомленням сервера
    bool news(const char* id, const char* title, uint32_t progress = 0, const char* next = "") {
        SpotifyTrackInfo* s = SongSwitch::target(st, id, g_ms);
        if (!s) return false;
        strcpy(s->title, title);
        s->playing = true;
        s->duration_ms = 200000;
        s->progress_ms = s->last_server_progress_ms = progress;
        s->last_sync_millis = g_ms;
        st.song_next = SpotifyTrackInfo();
        strcpy(st.song_next.track_id, next);
        strcpy(st.song_next.title, next);
        st.song_next.duration_ms = 180000;
        return true;
    }
    void deliver(const char* id, uint8_t color) {
        const std::vector<uint8_t> p = packet(id, color);
        art.begin(id, true);
        for (size_t off = 0; off < p.size(); off += 4096) art.write(off, p.data() + off, std::min<size_t>(4096, p.size() - off));
        art.finish();
    }
    void play(const char* id, uint8_t color, const char* next = "") {
        news(id, id, 1000, next);
        step();
        deliver(id, color);
        step();
    }
    bool shows(const char* id) const { return !strcmp(st.spotify.track_id, id) && !strcmp(st.spotify.title, id); }
};

int main() {
    const char* scene = "нова пісня чекає на обкладинку";
    {
        Lamp l;
        l.play("one", 10);
        CHECK(l.shows("one") && l.art.shows("one") && l.st.spotify.ambi_r == 10);
        g_ms += 9000;
        CHECK(l.news("two", "two", 500));
        l.step(300);
        CHECK(l.shows("one") && l.art.shows("one") && !l.last.song);              // на екрані досі ціла попередня
        CHECK(!strcmp(l.st.song_art_wanted, "two"));
        l.deliver("two", 20);
        l.step(200);
        CHECK(l.last.song && l.last.art && l.shows("two") && l.art.shows("two"));  // усе змінилося одним кроком
        CHECK(l.st.spotify.ambi_r == 20 && l.st.ambi_b == 20 && l.art.disc()[0] == 0x1414);
        CHECK(l.st.getLocalSpotifyProgressMs() == 1000);                           // час рахувався й поки чекали
        CHECK(!l.st.song_art_wanted[0]);
        l.step(33);
        CHECK(!l.last.song && !l.last.art);
    }
    scene = "обкладинка запізнилась";
    {
        Lamp l;
        l.play("one", 10);
        l.news("two", "two");
        l.step(SongSwitch::WAIT_ART_MS - 100);
        CHECK(l.shows("one"));
        l.step(200);
        CHECK(l.last.song && !l.last.art && l.shows("two") && !l.art.shows("two"));
        CHECK(!strcmp(l.st.song_art_wanted, "two"));                               // і далі просимо її
        l.deliver("two", 20);
        l.step(33);
        CHECK(!l.last.song && l.last.art && l.art.shows("two") && l.st.spotify.ambi_r == 20);
    }
    scene = "обкладинки не існує";
    {
        Lamp l;
        l.play("one", 10);
        l.news("two", "two");
        l.step();
        l.st.markSongArtMissing("two", g_ms);
        l.step(33);
        CHECK(l.last.song && l.shows("two") && !l.st.song_art_wanted[0]);
        l.step(16000);
        CHECK(!strcmp(l.st.song_art_wanted, "two"));                               // за 15 секунд пробуємо ще раз
    }
    scene = "далі, коли наступна вже завантажена";
    {
        Lamp l;
        l.play("one", 10, "two");
        CHECK(!l.st.song_art_wanted[0]);                                           // не заважаємо появі поточної
        l.step(SongSwitch::PRELOAD_MS + 100);
        CHECK(!strcmp(l.st.song_art_wanted, "two"));
        l.deliver("two", 20);
        l.step(33);
        CHECK(l.shows("one") && !l.st.song_art_wanted[0]);                         // завантажена, але чекає
        l.st.skipSong(g_ms);
        l.step();
        CHECK(l.last.song && l.last.art && l.shows("two") && l.st.cmd_spotify_action == 1);
        CHECK(!l.st.spotify.isSwitchingOptimistic(g_ms) && l.st.getLocalSpotifyProgressMs() == 0);
        g_ms += 400;
        CHECK(!l.news("one", "one", 0));                                           // сервер ще не знає про «Далі»
        l.step();
        CHECK(l.shows("two"));
        CHECK(l.news("two", "two", 600, "three"));
        l.step(33);
        CHECK(l.shows("two") && !l.last.song && !strcmp(l.st.song_next.track_id, "three"));
        CHECK(l.news("one", "one", 0));                                            // а тепер попередню повернули навмисно
        l.step();
        CHECK(l.last.song && l.last.art && l.shows("one"));                        // її обкладинка ще в запасі: одразу
    }
    scene = "далі, коли наступної ще немає";
    {
        Lamp l;
        l.play("one", 10);
        l.st.skipSong(g_ms);
        l.step();
        CHECK(!l.last.song && l.st.spotify.isSwitchingOptimistic(g_ms));
        l.news("two", "two", 100);
        l.step(300);
        l.deliver("two", 20);
        l.step();
        CHECK(l.shows("two") && !l.st.spotify.isSwitchingOptimistic(g_ms) && !l.st.song_skip);
    }
    scene = "пісня дограла";
    {
        Lamp l;
        l.play("one", 10, "two");
        l.step(SongSwitch::PRELOAD_MS + 100);
        l.deliver("two", 20);
        l.news("one", "one", 199000, "two");
        l.step(900);
        CHECK(l.shows("one"));
        l.step(500);
        CHECK(l.last.song && l.last.art && l.shows("two") && l.st.spotify.playing);
        CHECK(l.news("three", "three"));                                           // чергу змінили: сервер важливіший
        l.step();
        l.deliver("three", 30);
        l.step();
        CHECK(l.shows("three") && l.art.shows("three"));
    }
    scene = "екран музики закрито";
    {
        Lamp l;
        l.visible = false;
        l.play("one", 10, "two");
        l.news("two", "two");
        l.step();
        CHECK(l.last.song && l.shows("two") && !strcmp(l.st.song_art_wanted, "two"));
        l.deliver("two", 20);
        l.step(33);
        CHECK(l.last.art && l.st.ambi_r == 20 && !l.st.song_art_wanted[0]);
    }
    scene = "передумали";
    {
        Lamp l;
        l.play("one", 10);
        l.news("two", "two");
        l.step(100);
        CHECK(l.news("one", "one", 5000));
        l.step(SongSwitch::WAIT_ART_MS + 1000);
        CHECK(!l.last.song && l.shows("one") && l.art.shows("one"));
    }
    scene = "рештки чужого пакета";
    {
        Lamp l;
        const std::vector<uint8_t> a = packet("a", 1), b = packet("b", 2);
        l.art.begin("a", true);
        l.art.write(0, a.data(), 4096);
        l.art.begin("b", true);
        l.art.write(4096, a.data() + 4096, SongArt::WIRE - 4096);                  // хвіст старого після нового запиту
        l.art.finish();
        CHECK(!l.art.readyFor("a") && !l.art.readyFor("b"));
        l.art.write(0, a.data(), SongArt::WIRE);                                   // чужа пісня цілком
        l.art.finish();
        CHECK(!l.art.readyFor("a") && !l.art.readyFor("b"));
        l.art.write(0, b.data(), 40);                                              // заголовок двома шматками
        l.art.write(40, b.data() + 40, SongArt::WIRE - 40);
        l.art.finish();
        CHECK(l.art.readyFor("b"));
        std::vector<uint8_t> old(Config::VINYL_BYTES_RGB565, 7);                   // платівка від старого сервера
        l.art.begin("c", true);
        l.art.write(0, old.data(), old.size());
        CHECK(l.art.isLoading("c") && l.art.busy());
    }
    scene = "яскравість, поки грає музика";
    {
        Lamp l;
        CHECK(!l.st.isMusicOn(g_ms));
        l.play("one", 10);
        l.news("one", "one", 5000);
        l.st.spotify.last_sync_ms = g_ms;
        CHECK(l.st.isMusicOn(g_ms));
        l.st.spotify.playing = false;
        CHECK(l.st.isMusicOn(g_ms + 20000));                                       // тиша між піснями
        CHECK(!l.st.isMusicOn(g_ms + 26000));
        l.st.spotify.playing = true;
        CHECK(!l.st.isMusicOn(g_ms + 90000));                                      // сервер давно мовчить: вічно не світимо
    }
    scene = "подія календаря";
    {
        Lamp l;
        CHECK(!l.st.setCalendarEvent("Зустріч", "18:30", false));
        l.st.ui_force_dirty = false;
        CHECK(!l.st.setCalendarEvent("Зустріч", "18:30", false) && !l.st.ui_force_dirty);
        CHECK(l.st.setCalendarEvent("Зустріч", "18:30", true) && l.st.ui_force_dirty);
        CHECK(!l.st.setCalendarEvent("Зустріч", "18:30", true));                   // сигнал один раз, а не щосекунди
        CHECK(l.st.setCalendarEvent("Кава", "19:00", true));
    }
    scene = "музика віддає ядро, поки встановлюється з'єднання";
    {
        Lamp l;
        l.st.screen_mode = SCREEN_SMART_HUB;
        l.st.spotify.playing = true;
        l.st.music_fps = 60;
        CHECK(ScreenPace::normal(l.st, g_ms, false) == 16);
        l.st.tls_in_flight = true;
        CHECK(ScreenPace::normal(l.st, g_ms, false) == 33);                        // інакше рукостискання довше за 20 с сторожа
        l.st.tls_in_flight = false;
        CHECK(ScreenPace::normal(l.st, g_ms, false) == 16);
    }
    printf(failed ? "помилок: %d\n" : "ok\n", failed);
    return failed ? 1 : 0;
}
