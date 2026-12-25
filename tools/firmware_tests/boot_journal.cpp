// Журнал запусків і звіт лампи. Запускає test_boot_journal.py
#include <Arduino.h>
uint32_t g_ms = 100000;
#include "core/AppState.h"
#include "core/BootJournal.h"
#include "core/CommandRouter.h"

static int failed = 0;
#define CHECK(x) do { if (!(x)) { printf("рядок %d: %s\n", __LINE__, #x); ++failed; } } while (0)

int main() {
    char s[17];
    BootJournal j;
    j.text(s);
    CHECK(!strcmp(s, "") && j.shortBefore() == 0);

    // Звичайний день: увімкнули, через дві години оновили, далі працює
    j.add('B');
    CHECK(!j.live(5) && j.live(20) && !j.live(21) && j.live(600) && j.live(3600) && !j.live(7200));
    j.add('S');
    CHECK(j.live(25));
    j.text(s);
    CHECK(!strcmp(s, "S1B3") && j.shortBefore() == 0);

    // Поганий кабель: лампа пробує запуститися п'ять разів
    for (int i = 0; i < 5; ++i) j.add('B');
    CHECK(j.shortBefore() == 4);
    CHECK(j.live(30));
    CHECK(j.shortBefore() == 4);                // лампа нарешті працює, але слід лишився
    j.text(s);
    CHECK(!strcmp(s, "B1B0B0B0B0S1B3"));

    // Довше за журнал: старе витісняється, рядок не довший за місце
    for (int i = 0; i < 20; ++i) j.add('C');
    j.text(s);
    CHECK(strlen(s) == 16 && j.shortBefore() == 7);
    CHECK(j.live(90000));
    j.text(s);
    CHECK(s[1] == '4');

    // Межі рахують вираз один раз, навіть коли він щоразу інший (годинник іде)
    int asked = 0;
    auto clock = [&] { return 3 - 2 * asked++; };
    CHECK(constrain(clock(), 1, 4) == 3 && asked == 1);
    CHECK(constrain(-7, 1, 4) == 1 && constrain(9, 1, 4) == 4 && constrain(0.5f, 0.0f, 1.0f) == 0.5f);

    // Найдовший можливий звіт вміщується у буфер OracleCloudService
    AppState& st = *new AppState();
    static char json[1792];
    strcpy(st.boot_log, s);
    memset(st.last_ota_sha256, 'f', sizeof(st.last_ota_sha256) - 1);
    memset(st.ota_error, 'x', sizeof(st.ota_error) - 1);
    memset(st.claim_secret, 'c', sizeof(st.claim_secret) - 1);
    strcpy(st.reset_reason, "TASK_WDT");
    st.frame_fps = 255; st.frame_gap_ms = 65535; st.frame_stalls = 65535; st.frame_render_us10 = 65535; st.frame_push_us10 = 65535;
    st.temperature = -40.5f; st.humidity = 100; st.pressure = 1000.5f; st.light_mode = 11;
    st.ws_reconnect_cnt = 4000000000u; st.stk_net = st.stk_cloud = st.stk_led = 4000000000u;
    CommandRouter::buildStatusJson(st, json, sizeof(json), true);
    CHECK(strlen(json) < sizeof(json) - 200 && json[strlen(json) - 1] == '}');
    CHECK(st.frame_gap_ms == 0);                // пауза рахується від звіту до звіту
    printf("%s\n", json);
    return failed;
}
