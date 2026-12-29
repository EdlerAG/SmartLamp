#pragma once
#include <Arduino.h>

enum class EventType : uint8_t {
    BTN_LEFT_SHORT,
    BTN_LEFT_LONG,
    BTN_TOP_SHORT,
    BTN_TOP_LONG,
    BTN_RIGHT_SHORT,
    BTN_RIGHT_LONG,
    BTN_COMBO_WIFI_RESET,
    NEW_TELEGRAM_MSG
};

struct AppEvent {
    EventType type;
};

// Рівень А: Системні вікна (поза циклом перемикання кнопок)
enum class SystemUiState : uint8_t {
    SYS_BOOT_SPLASH,        // Вітальний екран зі швейцарським хронографом на старті (2.8 с)
    SYS_ONBOARDING_WIZARD,  // Інтерактивний 6-кроковий майстер налаштування (Звук, Wi-Fi, Spotify)
    SYS_NORMAL,             // Звичайний робочий стан (основні 5 екранів)
    SYS_NETWORK_DIAG,       // Сервісний екран QR-коду Web Studio та системної діагностики
    SYS_BIRTHDAY_CELEBRATE  // Святковий екран привітання
};

// Чим закінчилася спроба під'єднатися до обраного Wi-Fi
enum class WifiJoin : uint8_t { NONE, TRYING, OK, WRONG_PASSWORD, NOT_FOUND, NO_ANSWER };

// Покроковий сценарій першого налаштування (Onboarding Wizard: Звук -> Wi-Fi -> Хмара -> Telegram -> Чекліст)
enum class OnboardingStep : uint8_t {
    WIZ_STEP_WELCOME_SOUND     = 0, // 0: Привітання та вибір профілю звуку (Тиша / Зі звуком)
    WIZ_STEP_WIFI_AP           = 1, // 1: QR точки доступу лампи, щоб обрати домашній Wi-Fi
    WIZ_STEP_CONNECTING        = 2, // 2: З'єднання з домашнім Wi-Fi та хмарним сервером
    WIZ_STEP_TG_BOT            = 3, // 3: QR Telegram-бота з deep-link claim (коли шкатулка вже онлайн!)
    WIZ_STEP_WAITING_CHECKLIST = 4, // 4: Очікування налаштування в боті + чекліст su
    WIZ_STEP_DONE              = 5  // 5: Готово: підказка, що роблять кнопки
};

// Рівень Б: Основні 3 вікна-заставки + екран таймера
enum ScreenMode : uint8_t {
    SCREEN_CLIMATE    = 0,  // Вікно 1: Luxury Horology: Час + Клімат + Барометр (10 FPS)
    SCREEN_LIVING_GIF = 1,  // Вікно 2: Повноекранна жива заставка LittleFS / орбітальний маятник
    SCREEN_SMART_HUB  = 2,  // Вікно 3: Інтелектуальний Хаб (Spotify Vinyl + Telegram Inbox)
    SCREEN_TIMER      = 3,  // Таймер: утримання лівої кнопки на заставці або запуск зі студії
    SCREEN_COUNT      = 4
};
constexpr uint8_t MAIN_SCREEN_COUNT = 3; // Основне кільце: 0 (Climate) -> 1 (Gif) -> 2 (Hub)

enum LightModeId : uint8_t {
    MODE_WARM_COZY    = 0,
    MODE_CANDLE       = 1,
    MODE_AMBER_EMBER  = 2,
    MODE_FIREPLACE    = 3,
    MODE_SUNSET_VIBE  = 4,
    MODE_SAKURA_NEON  = 5,
    MODE_AURORA_WAVE  = 6,
    MODE_OCEAN_BREEZE = 7,
    MODE_CYBER_RUNNER = 8,
    MODE_RAINBOW_FLOW = 9,
    MODE_LIGHT_OFF    = 10,
    MODE_SPOTIFY_AMBI = 11, // Динамічний AmbiLight під колір обкладинки Spotify
    MODE_CUSTOM       = 12, // Власний колір RGBW зі студії
    TOTAL_LIGHT_MODES = 13
};

// Назви для екрана лампи: без емодзі, бо в її шрифтах їх немає
inline const char* getLightModeName(uint8_t mode) {
    static const char* const names[TOTAL_LIGHT_MODES] = {
        "Теплий затишок",
        "Жива свічка",
        "Бурштинова свічка",
        "Камін з іскрами",
        "Захід сонця",
        "Сакура",
        "Північне сяйво",
        "Океанський бриз",
        "Кібер-комета",
        "Веселка",
        "Вимкнено",
        "У ритмі Spotify",
        "Свій колір"
    };
    return names[mode % TOTAL_LIGHT_MODES];
}

enum NotifyLedType : uint8_t {
    NOTIFY_NONE      = 0,
    NOTIFY_CYAN_WAVE = 1,  // Нове повідомлення або системна подія
    NOTIFY_READ      = 2,  // Повідомлення прочитано дотиком до кришки
    NOTIFY_AMBILIGHT = 7   // Динамічна підсвітка під колір активної гіфки/наліпки
};

// Заголовок бінарного пакета анімації .mbx (рівно 16 байт)
struct __attribute__((packed)) MbxHeader {
    char     magic[4];    // "MBX5" або "MBX6", див. MbxFile.h
    uint8_t  version;     // 5 або 6
    uint8_t  num_frames;
    uint8_t  fps;
    uint8_t  step_ms;     // лише MBX6: точний крок між кадрами
    uint8_t  ambi_r;
    uint8_t  ambi_g;
    uint8_t  ambi_b;
    uint8_t  reserved1;
    uint32_t crc32;
};

struct InboxMessage {
    char sender[36];
    char text[384];       // ~190 українських літер: стільки екран показує на 3 сторінках
    char time_received[8];
};

struct SpotifyTrackInfo {
    bool     playing = false;
    bool     is_mono = false;
    uint32_t progress_ms = 0;
    uint32_t duration_ms = 0;
    uint32_t last_sync_ms = 0;
    uint32_t last_server_progress_ms = 0;
    uint32_t last_sync_millis = 0;
    char     title[128] = {0};
    char     artist[96] = {0};
    char     track_id[36] = {0};
    uint8_t  ambi_r = 54;
    uint8_t  ambi_g = 48;
    uint8_t  ambi_b = 44;
    uint8_t  ambi2_r = 38;
    uint8_t  ambi2_g = 34;
    uint8_t  ambi2_b = 32;
    uint8_t  ambi3_r = 78;
    uint8_t  ambi3_g = 66;
    uint8_t  ambi3_b = 54;
    uint16_t bpm = 120;
    uint8_t  energy = 65; // 0..100
    uint32_t optimistic_until_ms = 0;
    uint32_t optimistic_play_pause_until_ms = 0;

    bool isSwitchingOptimistic(uint32_t now) const {
        return (optimistic_until_ms > 0) && ((int32_t)(optimistic_until_ms - now) > 0);
    }

    bool isPlayPauseOptimistic(uint32_t now) const {
        return (optimistic_play_pause_until_ms > 0) && ((int32_t)(optimistic_play_pause_until_ms - now) > 0);
    }

    void triggerOptimisticNext(uint32_t now) {
        optimistic_until_ms = now + 6000;
        progress_ms = 0;
        last_server_progress_ms = 0;
        last_sync_millis = now;
    }
};
