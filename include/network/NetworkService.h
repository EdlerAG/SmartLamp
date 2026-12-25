#pragma once
#include "core/IService.h"
#include "Config.h"
#include "core/AppState.h"
#include "core/DeviceId.h"
#include "core/BootSafetyGuard.h"
#include "core/StorageService.h"
#include "network/WifiScanner.h"
#include "network/PortalServer.h"
#include "network/RadioPower.h"
#include <WiFi.h>
#include <DNSServer.h>
#include <ESPmDNS.h>
#include <time.h>

class NetworkService : public IService {
private:
    enum class NetMode : uint8_t {
        IDLE,
        CONNECTING,
        CONNECTED,
        AP_PORTAL,
        JOINING,        // пробуємо мережу, яку щойно обрали на сторінці лампи
        BLACKOUT_ECO,
        BLACKOUT_PROBE
    };
    NetMode net_mode = NetMode::IDLE;

    AppState&       state;
    StorageService& storage;
    WifiScanner     scanner;
    PortalServer    portal;
    DNSServer       dnsServer;

    String   saved_ssid = "";
    String   saved_pass = "";
    uint32_t state_timer_ms  = 0;
    uint32_t last_rtc_tick   = 0;
    uint32_t drop_start_ms   = 0;
    bool     modem_sleep_now = false;
    int8_t   tx_power        = RadioPower::FULL;
    uint32_t hotspot_off_at  = 0;                    // після вдалого підключення сторінка ще має показати «Готово»
    std::atomic<uint8_t> refused{0}, missing{0};     // скільки разів роутер відхилив пароль або мережа не знайшлася
    std::atomic<bool>    ask_again{false};

    /** Чому не вдалося під'єднатися, знає лише подія Wi-Fi: WiFi.status() не відрізняє пароль від решти. */
    void onWifiLost(uint8_t reason) {
        switch (reason) {
            case WIFI_REASON_AUTH_EXPIRE:
            case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
            case WIFI_REASON_HANDSHAKE_TIMEOUT:
            case WIFI_REASON_MIC_FAILURE: refused++; break;
            // Після цієї відмови бібліотека вдруге не пробує, а роутер інколи відмовляє й випадково
            case WIFI_REASON_AUTH_FAIL: refused++; ask_again = true; break;
            case WIFI_REASON_NO_AP_FOUND: missing++; break;
            default: break;
        }
    }

    static bool hasAddress() {
        return WiFi.status() == WL_CONNECTED && WiFi.localIP() != IPAddress(0, 0, 0, 0) && WiFi.gatewayIP() != IPAddress(0, 0, 0, 0);
    }

    WifiJoin whyNot() const {
        return refused ? WifiJoin::WRONG_PASSWORD : missing ? WifiJoin::NOT_FOUND : WifiJoin::NO_ANSWER;
    }

    bool inWizard() const { return state.sys_ui_state == SystemUiState::SYS_ONBOARDING_WIZARD; }

    void waitForTlsIdle() {
        uint32_t start = millis();
        while (state.tls_in_flight && (millis() - start < 3200)) {
            vTaskDelay(pdMS_TO_TICKS(10));
        }
    }

    void setTxPower(int8_t level) {
        tx_power = level;
        WiFi.setTxPower((wifi_power_t)level);
    }

    void startStaConnection() {
        WiFi.persistent(false);
        WiFi.mode(WIFI_STA);
        WiFi.setScanMethod(WIFI_FAST_SCAN);
        WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
        WiFi.setSleep(false);
        modem_sleep_now = false;
        setTxPower(RadioPower::FULL);
        refused = missing = 0;
        WiFi.begin(saved_ssid.c_str(), saved_pass.c_str());

        portal.begin();
        state.wifi_sleeping  = false;
        state.ap_mode_active = false;
        state.setNetworkInfo(saved_ssid.c_str(), "Connecting...");
        state_timer_ms = millis();
        net_mode = NetMode::CONNECTING;
    }

    void enterApPortalMode() {
        state.wifi_connected = false;
        waitForTlsIdle();

        WiFi.persistent(false);
        WiFi.disconnect(true);
        WiFi.mode(WIFI_STA);
        WiFi.setSleep(false);
        modem_sleep_now = false;

        scanner.performFastPreScan();

        WiFi.mode(WIFI_AP_STA);
        WiFi.setSleep(false);
        setTxPower(RadioPower::FULL);
        // Пароль видно лише на екрані лампи: домашній Wi-Fi не вводять через відкриту мережу
        // і до перезапуску не змінюється, щоб телефон під'єднувався знову сам
        if (state.ap_password[0] == '\0') {
            static const char ABC[] = "abcdefghjkmnpqrstuvwxyz23456789";
            for (int i = 0; i < 8; ++i) state.ap_password[i] = ABC[esp_random() % (sizeof(ABC) - 1)];
            state.ap_password[8] = '\0';
        }
        WiFi.softAP(DeviceId::hotspot(), state.ap_password, 6, 0, 4);
        vTaskDelay(pdMS_TO_TICKS(25));

        dnsServer.setTTL(0);
        dnsServer.setErrorReplyCode(DNSReplyCode::NoError);
        dnsServer.start(53, "*", WiFi.softAPIP());
        portal.begin();

        hotspot_off_at       = 0;
        state_timer_ms       = millis();
        state.ap_mode_active = true;
        state.ap_clients     = 0;
        state.wifi_sleeping  = false;
        state.setNetworkInfo(DeviceId::hotspot(), WiFi.softAPIP().toString().c_str());
        if (!state.onboarded) {
            state.sys_ui_state = SystemUiState::SYS_ONBOARDING_WIZARD;
            if (state.onboarding_step == OnboardingStep::WIZ_STEP_WELCOME_SOUND && BootSafetyGuard::isForceApRecovery()) {
                state.onboarding_step = OnboardingStep::WIZ_STEP_WIFI_AP;
            }
        } else {
            // Вже налаштована лампа одразу показує код своєї мережі
            state.sys_ui_state = SystemUiState::SYS_NETWORK_DIAG;
        }
        state.registerActivity();
        net_mode = NetMode::AP_PORTAL;
    }

    void closeHotspot() {
        hotspot_off_at = 0;
        dnsServer.stop();
        WiFi.softAPdisconnect(true);
        state.ap_mode_active = false;
        state.ap_clients     = 0;
    }

    /** Пробує обрану мережу. Точка доступу лампи працює далі, тож сторінка на телефоні покаже результат. */
    void startJoin() {
        for (const uint32_t t0 = millis(); millis() - t0 < 350; vTaskDelay(pdMS_TO_TICKS(10))) portal.handle();
        if (!state.ap_mode_active) {
            waitForTlsIdle();
            WiFi.mode(WIFI_STA);
        }
        state.wifi_connected = false;
        state.wifi_join      = WifiJoin::TRYING;
        if (inWizard()) state.onboarding_step = OnboardingStep::WIZ_STEP_CONNECTING;
        WiFi.persistent(false);
        WiFi.disconnect(false);
        vTaskDelay(pdMS_TO_TICKS(100));
        refused = missing = 0;
        ask_again = false;
        WiFi.begin(portal.wanted.ssid.c_str(), portal.wanted.pass.c_str());
        state.ui_force_dirty = true;
        state.registerActivity();
        state_timer_ms = millis();
        net_mode = NetMode::JOINING;
    }

    void updateJoin() {
        if (hasAddress()) {
            // Мережу запам'ятовуємо лише тоді, коли вона справді підійшла: помилка не зітре робочу
            saved_ssid = portal.wanted.ssid;
            saved_pass = portal.wanted.pass;
            storage.saveWifiCredentials(saved_ssid, saved_pass);
            state.has_saved_wifi = true;
            state.wifi_join = WifiJoin::OK;
            const bool hotspot = state.ap_mode_active;
            onWifiConnected();
            if (hotspot) hotspot_off_at = millis() + 7000;
            else state.showHudToast("Wi-Fi змінено", saved_ssid.c_str());
            return;
        }
        if (refused < 2 && missing < 3 && millis() - state_timer_ms < 20000) {
            if (ask_again.exchange(false)) WiFi.begin(portal.wanted.ssid.c_str(), portal.wanted.pass.c_str());
            return;
        }

        state.wifi_join = whyNot();
        WiFi.disconnect(false);
        state.ui_force_dirty = true;
        state.registerActivity();
        if (state.ap_mode_active) {
            if (inWizard()) state.onboarding_step = OnboardingStep::WIZ_STEP_WIFI_AP;
            state_timer_ms = millis();
            net_mode = NetMode::AP_PORTAL;
        } else {
            state.showHudToast("Wi-Fi не змінено", state.wifi_join == WifiJoin::WRONG_PASSWORD ? "Пароль не підійшов" : "Мережа не відповіла");
            startStaConnection();
        }
    }

    void onWifiConnected() {
        WiFi.setSleep(false);
        modem_sleep_now = false;
        Serial.printf("[Network] 🌐 Connected! IP: %s, GW: %s, MASK: %s, DNS: %s, RSSI: %d dBm\n",
                      WiFi.localIP().toString().c_str(),
                      WiFi.gatewayIP().toString().c_str(),
                      WiFi.subnetMask().toString().c_str(),
                      WiFi.dnsIP().toString().c_str(),
                      WiFi.RSSI());
        state.registerNetActivity();

        state.wifi_joined_ms = millis();
        state.wifi_connected = true;
        state.wifi_sleeping  = false;
        state.wifi_rssi      = WiFi.RSSI();
        state.setNetworkInfo(saved_ssid.c_str(), WiFi.localIP().toString().c_str());
        MDNS.begin(Config::DEVICE_NAME);
        portal.begin();

        if (state.had_blackout_drop) {
            state.had_blackout_drop = false;
            state.cmd_send_power_restore = true;
        }

        // Якщо користувач щойно переналаштував Wi-Fi з діагностичного AP на налаштованій платі — повертаємо в нормальний режим
        if (state.onboarded && state.sys_ui_state == SystemUiState::SYS_NETWORK_DIAG) {
            state.sys_ui_state = SystemUiState::SYS_NORMAL;
            state.ui_force_dirty = true;
        }
        state.registerActivity();
        drop_start_ms = 0;
        net_mode = NetMode::CONNECTED;
    }

    void enterBlackoutEcoMode() {
        state.wifi_connected = false;
        waitForTlsIdle();

        dnsServer.stop();
        portal.stop();
        WiFi.softAPdisconnect(true);
        WiFi.disconnect(true);
        WiFi.mode(WIFI_OFF);

        state.ap_mode_active = false;
        state.ap_clients     = 0;
        state.wifi_sleeping  = true;
        state.setNetworkInfo(saved_ssid.length() ? saved_ssid.c_str() : "Offline Mode", "Blackout Eco");
        state_timer_ms = millis();
        net_mode = NetMode::BLACKOUT_ECO;
    }

    void updateInternalRtcClock() {
        uint32_t now = millis();
        if (now - last_rtc_tick < 1000) return;
        last_rtc_tick = now;

        if (state.wifi_connected) {
            state.wifi_rssi = WiFi.RSSI();
            const int8_t want = net_mode == NetMode::CONNECTED && !state.ap_mode_active ? RadioPower::pick(state.wifi_rssi, tx_power) : RadioPower::FULL;
            if (want != tx_power) setTxPower(want);
        }

        struct tm timeinfo;
        if (getLocalTime(&timeinfo, 0)) {
            if (timeinfo.tm_year > 120) {
                char t_buf[10], d_buf[16];
                strftime(t_buf, sizeof(t_buf), "%H:%M", &timeinfo);
                strftime(d_buf, sizeof(d_buf), "%d.%m.%Y", &timeinfo);
                state.setTimeStrings(t_buf, d_buf);
            }
        }
    }

public:
    NetworkService(AppState& st, StorageService& stor)
        : state(st), storage(stor), portal(st, storage, scanner) {}

    const char* getName() const override { return "Network"; }

    void init() override {
        // loadUserSettings(state) викликається один раз на Core 1 у main.cpp до старту задач
        storage.loadWifiCredentials(saved_ssid, saved_pass);
        state.has_saved_wifi = (saved_ssid.length() > 0);
        WiFi.onEvent([this](arduino_event_id_t, arduino_event_info_t info) {
            onWifiLost(info.wifi_sta_disconnected.reason);
        }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
        configTzTime(Config::TZ_INFO, Config::NTP_SERVER);

        if (BootSafetyGuard::isForceApRecovery()) {
            Serial.println("[Network] Hardware Emergency AP requested by BootSafetyGuard");
            enterApPortalMode();
        } else if (saved_ssid.length() > 0) {
            startStaConnection();
        } else {
            enterApPortalMode();
        }
    }

    void update() override {
        // storage.checkDelayedSave(state) викликається виключно в main.cpp на Core 1
        updateInternalRtcClock();

        if (state.cmd_start_ap.exchange(false)) {
            state.wifi_join = WifiJoin::NONE;      // стара помилка нової спроби не стосується
            enterApPortalMode();
        }

        if (state.cmd_connect_wifi.exchange(false)) startJoin();
        if (hotspot_off_at && ((int32_t)(millis() - hotspot_off_at) >= 0 || portal.join_seen)) closeHotspot();
        if (state.ap_mode_active) dnsServer.processNextRequest();

        if (net_mode != NetMode::BLACKOUT_ECO && net_mode != NetMode::BLACKOUT_PROBE) {
            portal.handle();
        }

        switch (net_mode) {
            case NetMode::AP_PORTAL: {
                uint8_t clients = WiFi.softAPgetStationNum();
                if (clients != state.ap_clients) {
                    state.ap_clients = clients;
                    state.triggerLedNotification(NOTIFY_CYAN_WAVE);
                }
                // Не вимикаємо AP за таймаутом у майстрі першого запуску, Failsafe або Force-AP Recovery
                bool in_rescue = BootSafetyGuard::isFailsafeMode() || BootSafetyGuard::isForceApRecovery();
                if (clients > 0 || inWizard() || in_rescue) {
                    state_timer_ms = millis();
                } else if (millis() - state_timer_ms >= Config::AP_PORTAL_TIMEOUT_MS) {
                    enterBlackoutEcoMode();
                }
                break;
            }
            case NetMode::JOINING:
                updateJoin();
                break;
            case NetMode::CONNECTING:
                if (hasAddress()) {
                    onWifiConnected();
                } else if (millis() - state_timer_ms >= (inWizard() ? 20000UL : Config::WIFI_BOOT_TIMEOUT_MS)) {
                    if (inWizard()) {
                        state.wifi_join = whyNot();
                        state.onboarding_step = OnboardingStep::WIZ_STEP_WIFI_AP;
                        enterApPortalMode();
                    } else {
                        // Немає світла або лампу перевезли: працюємо далі без мережі й кажемо, як обрати іншу
                        state.showHudToast("Не бачу Wi-Fi", "Обрати інший: тримай обидва боки", 6000);
                        state.had_blackout_drop = true;
                        enterBlackoutEcoMode();
                    }
                }
                break;
            case NetMode::CONNECTED:
                if (WiFi.status() == WL_CONNECTED) {
                    scanner.checkAsyncScan();
                    // Modem Sleep лише з вимкненим екраном: радіо прокидається десять разів на секунду, і від цих ривків струму екран підморгував би
                    bool quiet = state.current_lcd_brt == 0 && (state.quiet_hours_active || state.dnd_mode || state.isCalm(millis())) && !state.audio_playing && !state.ota_in_progress && !state.tls_in_flight &&
                                 !state.isMusicOn(millis());
                    if (quiet != modem_sleep_now) {
                        modem_sleep_now = quiet;
                        WiFi.setSleep(quiet ? WIFI_PS_MIN_MODEM : WIFI_PS_NONE);
                        state.wifi_sleeping = quiet;
                    }
                } else {
                    if (state.wifi_connected) {
                        state.wifi_connected = false;
                        state.registerActivity();
                    }
                    if (drop_start_ms == 0) {
                        drop_start_ms = millis();
                        setTxPower(RadioPower::FULL);
                        WiFi.reconnect();
                    } else if (millis() - drop_start_ms >= 60000) {
                        state.had_blackout_drop = true;
                        enterBlackoutEcoMode();
                    }
                }
                break;
            case NetMode::BLACKOUT_ECO:
                if (saved_ssid.length() > 0 && (millis() - state_timer_ms >= Config::BLACKOUT_PROBE_EVERY_MS)) {
                    WiFi.persistent(false);
                    WiFi.mode(WIFI_STA);
                    WiFi.setScanMethod(WIFI_FAST_SCAN);
                    WiFi.begin(saved_ssid.c_str(), saved_pass.c_str());
                    state_timer_ms = millis();
                    net_mode = NetMode::BLACKOUT_PROBE;
                }
                break;
            case NetMode::BLACKOUT_PROBE:
                if (hasAddress()) onWifiConnected();
                else if (millis() - state_timer_ms >= 15000) enterBlackoutEcoMode();
                break;
            default:
                break;
        }
    }
};