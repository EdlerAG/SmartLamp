#include <Arduino.h>
#include <esp_task_wdt.h>
#include "Config.h"
#include "core/Types.h"
#include "core/AppState.h"
#include "core/StorageService.h"
#include "core/CommandRouter.h"
#include "core/ServiceRegistry.h"
#include "hardware/InputService.h"
#include "hardware/SensorService.h"
#include "hardware/AudioService.h"
#include "led/LedService.h"
#include "network/NetworkService.h"
#include "cloud/OracleCloudService.h"
#include "cloud/StandaloneOta.h"
#include "core/BootSafetyGuard.h"
#include "core/TlsMemory.h"
#include "core/SteadyPower.h"
#include "ui/DisplayService.h"

// 🛡️ Zero-Brick 2027: забороняємо Arduino-ESP32 initArduino() авто-підтверджувати OTA до перевірки BootSafetyGuard!
extern "C" bool verifyRollbackLater() {
    return true;
}

AppState       appState;
StorageService storageService;

InputService       inputService(appState);
SensorService      sensorService(appState);
AudioService       audioService(appState);
LedService         ledService(appState);
DisplayService     displayService(appState);
NetworkService     networkService(appState, storageService);
OracleCloudService oracleService(appState);

ServiceRegistry<4> core1FastServices;  // Core 1: Кнопки, LED-стрічка, Дисплей
ServiceRegistry<4> core0LocalServices; // Core 0 (Пріоритет 2): Датчики, Wi-Fi/Web, Аудіо I2S
ServiceRegistry<2> core0CloudServices; // Core 0 (Пріоритет 1): Oracle Cloud Gateway

static TaskHandle_t s_netTaskHandle   = nullptr;
static TaskHandle_t s_cloudTaskHandle = nullptr;

void backgroundCore0Task(void* pvParameters) {
    esp_task_wdt_add(NULL);
    core0LocalServices.initAll();

    for (;;) {
        esp_task_wdt_reset();
        core0LocalServices.tickAll();

        bool fast_net = appState.ota_in_progress || (appState.ap_mode_active && appState.ap_clients > 0) || audioService.isPlaying();
        vTaskDelay(pdMS_TO_TICKS(fast_net ? 1 : 12));
    }
}

void cloudCore0Task(void* pvParameters) {
    esp_task_wdt_add(NULL);
    core0CloudServices.initAll();

    for (;;) {
        esp_task_wdt_reset();
        core0CloudServices.tickAll();
        vTaskDelay(pdMS_TO_TICKS(15));
    }
}

void handleOnboardingButton(EventType ev_type) {
    if (ev_type == EventType::BTN_LEFT_SHORT) {
        // [ ◄ НІ / ПРОПУСТИТИ / НАЗАД ]
        switch (appState.onboarding_step) {
            case OnboardingStep::WIZ_STEP_WELCOME_SOUND:
                appState.setVolume(0);
                appState.setMute(true);
                appState.onboarding_step = appState.wifi_connected
                    ? OnboardingStep::WIZ_STEP_CONNECTING
                    : OnboardingStep::WIZ_STEP_WIFI_AP;
                storageService.setOnboardingStep((uint8_t)appState.onboarding_step);
                break;

            case OnboardingStep::WIZ_STEP_WIFI_AP:
                appState.onboarding_step = OnboardingStep::WIZ_STEP_WELCOME_SOUND;
                storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_WELCOME_SOUND);
                break;

            case OnboardingStep::WIZ_STEP_CONNECTING:
                appState.onboarding_step = OnboardingStep::WIZ_STEP_WIFI_AP;
                appState.cmd_start_ap = true;
                storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_WIFI_AP);
                break;

            case OnboardingStep::WIZ_STEP_TG_BOT:
                appState.onboarding_step = OnboardingStep::WIZ_STEP_WIFI_AP;
                appState.cmd_start_ap = true;
                storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_WIFI_AP);
                break;

            case OnboardingStep::WIZ_STEP_WAITING_CHECKLIST:
                appState.onboarding_step = OnboardingStep::WIZ_STEP_DONE;
                storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_DONE);
                break;

            case OnboardingStep::WIZ_STEP_DONE:
                appState.onboarded = true;
                storageService.setOnboarded(true);
                appState.sys_ui_state = SystemUiState::SYS_NORMAL;
                appState.screen_mode = SCREEN_CLIMATE;
                break;
        }
        appState.ui_force_dirty = true;
        appState.registerActivity();
        return;
    }

    if (ev_type == EventType::BTN_RIGHT_SHORT) {
        // [ ТАК / ДАЛІ ► ]
        switch (appState.onboarding_step) {
            case OnboardingStep::WIZ_STEP_WELCOME_SOUND:
                appState.setMute(false);
                appState.setVolume(12);
                audioService.playBootChord();
                appState.onboarding_step = appState.wifi_connected
                    ? OnboardingStep::WIZ_STEP_CONNECTING
                    : OnboardingStep::WIZ_STEP_WIFI_AP;
                storageService.setOnboardingStep((uint8_t)appState.onboarding_step);
                break;

            case OnboardingStep::WIZ_STEP_WIFI_AP:
                if (appState.wifi_connected) {
                    appState.onboarding_step = OnboardingStep::WIZ_STEP_CONNECTING;
                    storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_CONNECTING);
                } else {
                    // Дозволяємо пропустити Wi-Fi у локальний/офлайн режим, якщо інтернету зараз немає
                    appState.onboarding_step = OnboardingStep::WIZ_STEP_DONE;
                    storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_DONE);
                }
                break;

            case OnboardingStep::WIZ_STEP_CONNECTING:
                // Сервер мовчить: лампою можна користуватися й без нього
                if (appState.wifi_connected && millis() - appState.wifi_joined_ms > Config::SERVER_SILENT_MS) {
                    appState.onboarding_step = OnboardingStep::WIZ_STEP_DONE;
                    storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_DONE);
                }
                break;

            case OnboardingStep::WIZ_STEP_TG_BOT:
                appState.onboarding_step = OnboardingStep::WIZ_STEP_WAITING_CHECKLIST;
                storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_WAITING_CHECKLIST);
                break;

            case OnboardingStep::WIZ_STEP_WAITING_CHECKLIST:
                appState.onboarding_step = OnboardingStep::WIZ_STEP_DONE;
                storageService.setOnboardingStep((uint8_t)OnboardingStep::WIZ_STEP_DONE);
                break;

            case OnboardingStep::WIZ_STEP_DONE:
                appState.onboarded = true;
                storageService.setOnboarded(true);
                appState.sys_ui_state = SystemUiState::SYS_NORMAL;
                appState.screen_mode = SCREEN_CLIMATE;
                break;
        }
        appState.ui_force_dirty = true;
        appState.registerActivity();
        return;
    }

    if (ev_type == EventType::BTN_TOP_SHORT) {
        if (appState.onboarding_step == OnboardingStep::WIZ_STEP_WELCOME_SOUND) {
            audioService.playBootChord();
        }
        appState.registerActivity();
    }
}

void processEvents() {
    AppEvent ev;

    while (xQueueReceive(appState.eventQueue, &ev, 0) == pdTRUE) {

        // -1. Аварійне комбо Wi-Fi AP (Left + Right 10 с) має АБСОЛЮТНИЙ пріоритет із будь-якого екрана (включно з майстром і будильником)!
        if (ev.type == EventType::BTN_COMBO_WIFI_RESET) {
            appState.alarm_active = false;
            appState.birthday_celebrate_active = false;
            appState.sys_ui_state = SystemUiState::SYS_NETWORK_DIAG;
            appState.cmd_start_ap = true;
            audioService.playBootChord();
            appState.triggerLedNotification(NOTIFY_CYAN_WAVE);
            appState.showHudToast("Аварійна точка Wi-Fi", "Пароль на екрані");
            appState.registerActivity();
            continue;
        }

        // 0. Якщо активне вікно святкування Дня Народження — будь-який клік закриває оверлей
        if (appState.sys_ui_state == SystemUiState::SYS_BIRTHDAY_CELEBRATE) {
            appState.sys_ui_state = SystemUiState::SYS_NORMAL;
            appState.birthday_celebrate_active = false;
            appState.registerActivity();
            continue;
        }

        // 0.1. Якщо активний ранковий будильник / схід сонця — дотик до БУДЬ-ЯКОЇ кнопки вимикає його
        if (appState.isAlarmActive(millis())) {
            appState.alarm_active = false;
            appState.alarm_dismissed = true;
            appState.alarm_active_until_ms = 0;
            appState.stopActiveMedia();
            CommandRouter::setLightMode(appState, MODE_WARM_COZY);
            CommandRouter::setBrightnessPreset(appState, false, 2); // 65% комфортне світло
            appState.registerActivity();
            continue;
        }

        // 1. Якщо відкритий майстер Onboarding — кнопки мають специфічну навігацію
        if (appState.sys_ui_state == SystemUiState::SYS_ONBOARDING_WIZARD) {
            handleOnboardingButton(ev.type);
            continue;
        }

        // Таймер додзвонив: перша ж кнопка закриває його й нічого більше не змінює
        if (appState.timer_done && ev.type <= EventType::BTN_RIGHT_LONG) {
            appState.timerStop();
            appState.triggerScreenSlide(SCREEN_CLIMATE, -1);
            continue;
        }

        switch (ev.type) {
            case EventType::BTN_LEFT_SHORT:
                if (appState.anim_frames_count > 0 && appState.media_expire_ms > 0) {
                    appState.stopActiveMedia();
                }
                if (appState.sys_ui_state == SystemUiState::SYS_NETWORK_DIAG) {
                    appState.sys_ui_state = SystemUiState::SYS_NORMAL;
                } else if (appState.screen_mode == SCREEN_TIMER) {
                    // Дзеркально до правої кнопки; вихід з екрана: утримування лівої
                    appState.timerAdjust(-1);
                } else {
                    uint8_t next_mode = (appState.screen_mode + 1) % MAIN_SCREEN_COUNT;
                    appState.triggerScreenSlide(next_mode, 1);
                    appState.last_screen_switch_ms = millis();
                    appState.markSettingsDirty();
                }
                appState.registerActivity();
                break;

            case EventType::BTN_LEFT_LONG:
                if (appState.screen_mode == SCREEN_SMART_HUB) {
                    CommandRouter::setLightMode(appState, (appState.light_mode == MODE_SPOTIFY_AMBI) ? MODE_WARM_COZY : MODE_SPOTIFY_AMBI);
                } else if (appState.screen_mode == SCREEN_TIMER) {
                    appState.triggerScreenSlide(SCREEN_CLIMATE, -1);
                    appState.markSettingsDirty();
                } else if (appState.screen_mode == SCREEN_CLIMATE) {
                    appState.night_dim = !appState.night_dim;
                    appState.showHudToast("Нічний режим", appState.night_dim ? "З 23:00 до 07:00" : "Вимкнено");
                    appState.markSettingsDirty();
                } else {
                    appState.triggerScreenSlide(SCREEN_TIMER, 1);
                    appState.markSettingsDirty();
                }
                appState.registerActivity();
                break;

            case EventType::BTN_TOP_SHORT:
                if (appState.sys_ui_state == SystemUiState::SYS_NETWORK_DIAG) {
                    appState.cmd_start_ap = true;
                    audioService.playBootChord();
                    appState.triggerLedNotification(NOTIFY_CYAN_WAVE);
                    continue;
                } else if (appState.screen_mode == SCREEN_TIMER) {
                    appState.timerStartPause();
                } else if (appState.screen_mode == SCREEN_SMART_HUB) {
                    if (appState.tg_unread) {
                        // Дотик до кришки позначає вхідне повідомлення прочитаним
                        appState.tg_unread = false;
                        appState.cmd_send_tg_ack = true;
                        appState.triggerLedNotification(NOTIFY_READ);
                    } else if (appState.spotify.playing || appState.spotify.track_id[0] != '\0' || appState.sp_linked) {
                        // Миттєвий локальний відгук Play / Pause для Spotify (0 ms, без перекриття вінілу плашкою HUD)
                        appState.toggleSpotifyPlayPause(millis());
                    } else {
                        CommandRouter::nextLightMode(appState);
                    }
                } else if (appState.anim_frames_count > 0 && appState.media_expire_ms > 0) {
                    // Тільки тимчасове медіа скасовується за дотиком до кришки
                    appState.stopActiveMedia();
                } else {
                    CommandRouter::nextLightMode(appState);
                }
                appState.registerActivity();
                break;

            case EventType::BTN_TOP_LONG:
                if (appState.screen_mode == SCREEN_TIMER) {
                    appState.timerStop();
                } else if (appState.light_mode != MODE_LIGHT_OFF) {
                    // Якщо світло ввімкнено — вимикаємо його; якщо вже вимкнено — тривале утримання вмикає/вимикає DND «Не турбувати»
                    CommandRouter::togglePower(appState);
                } else {
                    appState.setDnd(!appState.dnd_mode);
                    appState.showHudToast("Не турбувати", appState.dnd_mode ? "Увімкнено" : "Вимкнено");
                }
                break;

            case EventType::BTN_RIGHT_SHORT:
                if (appState.sys_ui_state == SystemUiState::SYS_NETWORK_DIAG) {
                    appState.sys_ui_state = SystemUiState::SYS_NORMAL;
                } else if (appState.screen_mode == SCREEN_TIMER) {
                    appState.timerAdjust(1);
                } else if (appState.screen_mode == SCREEN_LIVING_GIF) {
                    // Перемикання оверлею годинника поверх заставки
                    appState.saver_show_clock = !appState.saver_show_clock;
                    storageService.setSaverShowClock(appState.saver_show_clock);
                } else if (appState.screen_mode == SCREEN_SMART_HUB) {
                    if (appState.tg_unread && appState.inbox_count > 1) {
                        CommandRouter::nextInboxMessage(appState);
                    } else if (appState.spotify.playing || appState.spotify.track_id[0] != '\0') {
                        // Наступний трек Spotify за коротким кліком правої кнопки
                        appState.skipSong(millis());
                    } else if (appState.inbox_count > 1) {
                        CommandRouter::nextInboxMessage(appState);
                    }
                } else {
                    CommandRouter::cycleBrightness(appState);
                }
                appState.registerActivity();
                break;

            case EventType::BTN_RIGHT_LONG:
                if (appState.screen_mode == SCREEN_TIMER) {
                    appState.timerStop();
                } else if (appState.screen_mode == SCREEN_SMART_HUB && (appState.spotify.playing || appState.spotify.track_id[0] != '\0')) {
                    appState.previousSong();
                } else if (appState.screen_mode == SCREEN_CLIMATE) {
                    appState.cycleTouchClickProfile();
                    const char* prof_names[] = {"Механічний", "Дерев'яний", "М'який"};
                    appState.showHudToast("Звук дотику", prof_names[appState.touch_click_profile]);
                    audioService.playClickSample(appState.touch_click_profile, 1);
                }
                appState.registerActivity();
                break;
            default:
                break;
        }
    }
}

static TaskHandle_t s_ledTaskHandle = nullptr;

static void ledCore1Task(void* pvParameters) {
    esp_task_wdt_add(NULL);
    const TickType_t xPeriod = pdMS_TO_TICKS(16); // ~60 FPS, завжди віддає Core 1 дисплею!

    while (true) {
        esp_task_wdt_reset();
        ledService.update();
        vTaskDelay(xPeriod);
    }
}

void setup() {
    Serial.begin(115200);
    TlsMemory::begin();                                              // до першого захищеного з'єднання

    // Ініціалізація Task Watchdog Timer (TWDT) на 20 секунд ДО BootSafetyGuard (щоб esp_task_wdt_reset працював коректно)
    const esp_task_wdt_config_t wdt = {.timeout_ms = 20000, .idle_core_mask = 0, .trigger_panic = true};
    if (esp_task_wdt_reconfigure(&wdt) != ESP_OK) esp_task_wdt_init(&wdt);
    esp_task_wdt_add(NULL);

    // 🛡️ Критичний захист від збоїв (Zero-Brick 2027 Boot Safety & Hardware Rollback Guard)
    BootSafetyGuard::onEarlyBoot();

    // Діагностика причини перезапуску
    esp_reset_reason_t rst = esp_reset_reason();
    switch (rst) {
        case ESP_RST_POWERON:   strncpy(appState.reset_reason, "POWERON", sizeof(appState.reset_reason)); break;
        case ESP_RST_SW:        strncpy(appState.reset_reason, "SOFTWARE", sizeof(appState.reset_reason)); break;
        case ESP_RST_PANIC:     strncpy(appState.reset_reason, "PANIC", sizeof(appState.reset_reason)); break;
        case ESP_RST_INT_WDT:   strncpy(appState.reset_reason, "INT_WDT", sizeof(appState.reset_reason)); break;
        case ESP_RST_TASK_WDT:  strncpy(appState.reset_reason, "TASK_WDT", sizeof(appState.reset_reason)); break;
        case ESP_RST_BROWNOUT:  strncpy(appState.reset_reason, "BROWNOUT", sizeof(appState.reset_reason)); break;
        case ESP_RST_DEEPSLEEP: strncpy(appState.reset_reason, "DEEPSLEEP", sizeof(appState.reset_reason)); break;
        default:                strncpy(appState.reset_reason, "OTHER", sizeof(appState.reset_reason)); break;
    }

    char why = 'O';
    switch (rst) {
        case ESP_RST_POWERON:   why = 'P'; break;
        case ESP_RST_BROWNOUT:  why = 'B'; break;
        case ESP_RST_SW:        why = 'S'; break;
        case ESP_RST_PANIC:     why = 'C'; break;
        case ESP_RST_INT_WDT:
        case ESP_RST_TASK_WDT:
        case ESP_RST_WDT:       why = 'W'; break;
        case ESP_RST_DEEPSLEEP: why = 'D'; break;
        default: break;
    }
    storageService.openBootJournal(appState, why);

    // Якщо активовано аварійний режим порятунку (краш-петля без можливості відкату)
    if (BootSafetyGuard::isFailsafeMode()) {
        Serial.println("[Setup] ⚠️ BootSafetyGuard FAILSAFE: Rescue AP + Cloud OTA Mode!");
        appState.initQueue();
        storageService.initFs();
        storageService.loadUserSettings(appState);
        oracleService.setStorageService(&storageService);
        appState.cmd_start_ap = true; // Завжди піднімаємо точку доступу для локального /update порятунку

        core0LocalServices.add(&networkService);
        core0CloudServices.add(&oracleService);
        xTaskCreatePinnedToCore(backgroundCore0Task, "Core0Net",   10240, nullptr, 2, &s_netTaskHandle,   0);
        xTaskCreatePinnedToCore(cloudCore0Task,      "Core0Cloud", 10240, nullptr, 1, &s_cloudTaskHandle, 0);

        // Екран останнім: Wi-Fi і оновлення вже працюють. Якщо лампа падає саме через нього, після двох спроб обходимося без нього
        if (BootSafetyGuard::getBootStreak() <= 5) displayService.initRescue();
        return;
    }

    // 1. Ініціалізація черги/дефолтів ПЕРЕД завантаженням NVS, щоб збережені ключі не перезаписувалися!
    appState.initQueue();
    storageService.initFs();
    storageService.loadUserSettings(appState);
    oracleService.setDisplayService(&displayService);
    oracleService.setStorageService(&storageService);

    // Зв'язуємо ввід із аудіо для миттєвих апаратних кліків (<0.1 мс)
    inputService.setAudioService(&audioService);

    // 2. Ініціалізація швидких сервісів Core 1 (Дисплей та кнопки)
    core1FastServices.add(&inputService);
    core1FastServices.add(&displayService);
    core1FastServices.initAll();

    // 2.1 Ізольований апаратний RMT рушій підсвітки (Core 1, Priority 2, ~60 FPS без голодування дисплея)
    ledService.init();
    xTaskCreatePinnedToCore(
        ledCore1Task,
        "LedTask",
        4096,
        nullptr,
        2, // Priority 2 (вище за loop(), але з гарантованим vTaskDelay(16) для 0% голодування)
        &s_ledTaskHandle,
        1  // Core 1
    );

    // 3. Завантаження заставки LittleFS у PSRAM одразу після старту
    displayService.loadScreensaverFromFs(storageService);

    // 4. Локальні сервіси та I2S-звук на Core 0
    core0LocalServices.add(&sensorService);
    core0LocalServices.add(&networkService);
    core0LocalServices.add(&audioService);

    // 5. Хмарні сервіси (Oracle Cloud Gateway) на Core 0
    core0CloudServices.add(&oracleService);

    // Безшумний миттєвий старт (без акорду) для непомітного перемикання живлення від павербанка

    xTaskCreatePinnedToCore(backgroundCore0Task, "Core0Net",   10240, nullptr, 2, &s_netTaskHandle,   0);
    xTaskCreatePinnedToCore(cloudCore0Task,      "Core0Cloud", 10240, nullptr, 1, &s_cloudTaskHandle, 0);
}

void loop() {
    esp_task_wdt_reset();

    // У режимі порятунку (Failsafe) не підтверджуємо OTA та не чіпаємо неініціалізовані сервіси Core 1
    if (BootSafetyGuard::isFailsafeMode()) {
        if (appState.cmd_factory_reset.exchange(false)) {
            storageService.factoryResetNvs();
            delay(150);
            ESP.restart();
        }
        if (appState.cmd_rollback.exchange(false)) {
            String rb_err;
            if (StandaloneOta::rollback(&rb_err)) {
                delay(150);
                ESP.restart();
            }
        }
        if (appState.cmd_reboot.exchange(false)) {
            delay(150);
            ESP.restart();
        }
        static uint32_t s_rescue_ms = 0;
        if (millis() - s_rescue_ms >= 1000) {
            s_rescue_ms = millis();
            displayService.drawRescue();
        }
        vTaskDelay(pdMS_TO_TICKS(50));
        return;
    }

    static uint32_t last_stk_check_ms = 0;
    uint32_t now = millis();
    if (now - last_stk_check_ms >= 2000) {
        last_stk_check_ms = now;
        if (s_netTaskHandle)   appState.stk_net   = (uint32_t)uxTaskGetStackHighWaterMark(s_netTaskHandle);
        if (s_cloudTaskHandle) appState.stk_cloud = (uint32_t)uxTaskGetStackHighWaterMark(s_cloudTaskHandle);
        if (s_ledTaskHandle)   appState.stk_led   = (uint32_t)uxTaskGetStackHighWaterMark(s_ledTaskHandle);
        appState.stk_push = displayService.drawStackFree();
    }
    core1FastServices.tickAll();
    processEvents();

    // 🛡️ Двоетапна перевірка стабільності системи (хмарний OTA вимагає oracle_online!)
    BootSafetyGuard::tick(appState.oracle_online, appState.wifi_connected);
    BootSafetyGuard::takeConfirmedSha(appState.last_ota_sha256, sizeof(appState.last_ota_sha256));

    if (appState.cmd_factory_reset.exchange(false)) {
        storageService.factoryResetNvs();
        delay(150);
        ESP.restart();
    }
    if (appState.cmd_rollback.exchange(false)) {
        String rb_err;
        if (StandaloneOta::rollback(&rb_err)) {
            delay(150);
            ESP.restart();
        }
    }
    if (appState.cmd_reboot.exchange(false)) {
        delay(150);
        ESP.restart();
    }

    storageService.checkDelayedSave(appState);
    storageService.tickBootJournal(appState);

    // Рівень 2: Архітектурний частотний регулятор CPU (Governor з гістерезисом)
    static uint32_t last_freq_change_ms = 0;
    static uint32_t high_demand_last_seen_ms = 0;
    uint32_t loop_now = millis();

    bool high_freq_needed = appState.ota_in_progress || 
                            (appState.ap_mode_active && appState.ap_clients > 0) ||
                            appState.tls_in_flight || 
                            appState.song_art_wanted[0] != '\0' ||
                            audioService.isPlaying() || 
                            displayService.isHighFpsNeeded() ||     // стрічці вистачає й 160 МГц
                            appState.isActiveWithin(loop_now, 15000UL) ||
                            AppState::ago(loop_now, appState.last_net_activity_ms) < 3000UL;

    if (high_freq_needed) {
        high_demand_last_seen_ms = loop_now;
    }

    // Рівень 3: Апаратний термозахист кремнію у закритому корпусі (Silicon Thermal Throttle)
    static uint32_t last_temp_check_ms = 0;
    static bool thermal_throttled = false;
    if (loop_now - last_temp_check_ms >= 4000UL) {
        last_temp_check_ms = loop_now;
        float die_temp = temperatureRead();
        if (!isnan(die_temp) && die_temp > -20.0f && die_temp < 130.0f) {
            appState.chip_temp = die_temp;
        }
        if (die_temp > 74.0f) {
            thermal_throttled = true;
        } else if (die_temp < 65.0f) {
            thermal_throttled = false;
        }
    }

    SteadyPower::hold(appState.current_lcd_brt > 0 && !thermal_throttled);

    uint32_t current_hw_mhz = getCpuFrequencyMhz();

    // Забороняємо зміну частоти ядра, якщо в LedService триває активна передача RMT-кадру,
    // щоб уникнути збою тактування шини APB та спотворення таймінгів SK6812
    if (!ledService.isTransmitting()) {
        if (thermal_throttled) {
            // При перегріві в закритому корпусі обмежуємо частоту до 160 МГц
            if (current_hw_mhz > 160 && (loop_now - last_freq_change_ms >= 1000UL)) {
                setCpuFrequencyMhz(160);
                last_freq_change_ms = loop_now;
            }
        } else if (high_freq_needed) {
            // Миттєвий підйом до 240 МГц без затримок для плавності UI та звуку
            if (current_hw_mhz < 240 && (loop_now - last_freq_change_ms >= 500UL)) {
                setCpuFrequencyMhz(240);
                last_freq_change_ms = loop_now;
            }
        } else {
            // Мінімум 160 МГц гарантує стабільний APB-клок для 80 МГц SPI/PSRAM/I2S/RMT без глітчів
            uint32_t min_freq = 160;
            if (current_hw_mhz > min_freq && 
                (loop_now - high_demand_last_seen_ms >= 15000UL) && 
                (loop_now - last_freq_change_ms >= 3000UL)) {
                setCpuFrequencyMhz(min_freq);
                last_freq_change_ms = loop_now;
            }
        }
    }

    // Стрічка має власну задачу, тож цей цикл поспішає лише заради екрана
    vTaskDelay(pdMS_TO_TICKS(displayService.restMs()));
}
