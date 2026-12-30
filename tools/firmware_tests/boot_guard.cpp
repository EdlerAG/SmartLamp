// Чи повертається лампа на попередню прошивку, коли нова падає. Запускає test_boot_guard.py
#include <Arduino.h>
#include <map>
#include <string>
uint32_t g_ms = 0;

// ---- Стільки ESP-IDF і Preferences, скільки бачить BootSafetyGuard.h
static std::map<std::string, std::string> nvs;
struct Preferences {
    std::string ns;
    bool begin(const char* n, bool) { ns = std::string(n) + "/"; return true; }
    void end() {}
    std::string* at(const char* k) { auto i = nvs.find(ns + k); return i == nvs.end() ? nullptr : &i->second; }
    String getString(const char* k, const char* d) { auto* v = at(k); return String(v ? v->c_str() : d); }
    void putString(const char* k, const String& v) { nvs[ns + k] = v.c_str(); }
    uint32_t getUInt(const char* k, uint32_t d) { auto* v = at(k); return v ? (uint32_t)std::stoul(*v) : d; }
    void putUInt(const char* k, uint32_t v) { nvs[ns + k] = std::to_string(v); }
    bool getBool(const char* k, bool d) { return getUInt(k, d) != 0; }
    void putBool(const char* k, bool v) { putUInt(k, v); }
    void remove(const char* k) { nvs.erase(ns + k); }
};
enum esp_reset_reason_t { ESP_RST_POWERON, ESP_RST_BROWNOUT, ESP_RST_EXT, ESP_RST_SW, ESP_RST_PANIC, ESP_RST_INT_WDT, ESP_RST_TASK_WDT, ESP_RST_WDT };
enum esp_ota_img_states_t { ESP_OTA_IMG_NEW, ESP_OTA_IMG_PENDING_VERIFY, ESP_OTA_IMG_VALID, ESP_OTA_IMG_UNDEFINED };
struct esp_partition_t { const char* label; uint32_t address; };
struct esp_app_desc_t { uint8_t app_elf_sha256[32]; };
using esp_err_t = int;
#define ESP_OK 0
static esp_reset_reason_t why = ESP_RST_SW;
static bool pending = false, rolled_back = false, has_previous = true;
static esp_reset_reason_t esp_reset_reason() { return why; }
static const esp_partition_t* esp_ota_get_running_partition() { static esp_partition_t p{"app0", 0}; return &p; }
static int esp_ota_get_state_partition(const esp_partition_t*, esp_ota_img_states_t* s) { *s = pending ? ESP_OTA_IMG_PENDING_VERIFY : ESP_OTA_IMG_VALID; return ESP_OK; }
static const esp_app_desc_t* esp_ota_get_app_description() { static esp_app_desc_t d; return &d; }
static bool esp_ota_check_rollback_is_possible() { return has_previous; }
static int esp_ota_mark_app_invalid_rollback_and_reboot() { rolled_back = true; return 0; }
static int esp_ota_mark_app_valid_cancel_rollback() { pending = false; return 0; }

#define private public
#include "core/BootSafetyGuard.h"
#undef private

static int failed = 0;
#define CHECK(x) do { if (!(x)) { printf("рядок %d: %s\n", __LINE__, #x); ++failed; } } while (0)

// Одне ввімкнення: працює run_ms, сервер на зв'язку від online_ms (0: ніколи). true: прошивка лишилася
static bool boot(esp_reset_reason_t reason, uint32_t run_ms, uint32_t online_ms) {
    BootSafetyGuard::isConfirmed() = BootSafetyGuard::getFailsafe() = BootSafetyGuard::getForceAp() = false;
    BootSafetyGuard::isUnderProbation() = BootSafetyGuard::wasLocalOta() = false;
    BootSafetyGuard::getWifiConnectedAtMs() = 0;
    why = reason;
    g_ms = 500;
    rolled_back = false;
    BootSafetyGuard::onEarlyBoot();
    for (const uint32_t end = g_ms + run_ms; g_ms < end && !rolled_back; g_ms += 100)
        BootSafetyGuard::tick(online_ms && g_ms >= online_ms, g_ms >= 3500);
    return !rolled_back;
}
static void fresh(bool is_new) {
    nvs.clear();
    nvs["box_state/ota_sha"] = "aaaaaaaaaaaaaaaaaaaaaaaa";
    pending = is_new;
    if (is_new) nvs["boot_safety/pending_sha"] = "bbbbbbbbbbbbbbbbbbbbbbbb";
}

int main() {
    // Нова прошивка виходить на зв'язок за 5 с і падає на 24-й: досі не підтверджена, її прибере завантажувач
    fresh(true);
    CHECK(boot(ESP_RST_SW, 24000, 5000) && pending);
    // Справна підтверджується за хвилину й називає себе
    fresh(true);
    CHECK(boot(ESP_RST_SW, 70000, 5000) && !pending && nvs["box_state/ota_sha"][0] == 'b');
    // Сервер мовчить: попередня
    fresh(true);
    CHECK(!boot(ESP_RST_SW, 160000, 0) && nvs["boot_safety/failed_sha"][0] == 'b');
    // Сервер з'явився пізно, але до кінця терміну: лишається
    fresh(true);
    CHECK(boot(ESP_RST_SW, 100000, 55000) && !pending);

    // Уже підтверджена почала падати щоразу після виходу на зв'язок: на третьому збої поспіль попередня
    fresh(false);
    CHECK(boot(ESP_RST_TASK_WDT, 24000, 5000));
    CHECK(boot(ESP_RST_TASK_WDT, 24000, 5000));
    CHECK(!boot(ESP_RST_TASK_WDT, 24000, 5000));
    CHECK(nvs["boot_safety/failed_sha"][0] == 'a' && BootSafetyGuard::isFailedOtaSha("aaaaaaaaaaaaaaaaaaaaaaaa"));
    // Поодинокі збої, між якими лампа працювала, нікуди її не повертають
    fresh(false);
    for (int i = 0; i < 6; ++i) CHECK(boot(ESP_RST_PANIC, 200000, 5000));
    // Повертатися нікуди: рятувальний режим, а не вічне коло
    fresh(false);
    has_previous = false;
    for (int i = 0; i < 3; ++i) boot(ESP_RST_TASK_WDT, 24000, 5000);
    CHECK(BootSafetyGuard::isFailsafeMode() && !rolled_back);

    printf(failed ? "помилок: %d\n" : "ok\n", failed);
    return failed ? 1 : 0;
}
