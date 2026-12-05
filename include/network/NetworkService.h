#pragma once
#include "core/IService.h"
#include "Config.h"
#include "core/AppState.h"
#include "core/BootSafetyGuard.h"
#include "core/StorageService.h"
#include "network/WifiScanner.h"
#include "network/PortalServer.h"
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

    void waitForTlsIdle() {
        uint32_t start = millis();
        while (state.tls_in_flight && (millis() - start < 3200)) {
            vTaskDelay(pdMS_TO_TICKS(10));
        }
    }

    void startStaConnection() {
        WiFi.persistent(false);
        WiFi.mode(WIFI_STA);
        WiFi.setScanMethod(WIFI_FAST_SCAN);
        WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
        WiFi.setSleep(false);
        modem_sleep_now = false;
        WiFi.setTxPower(WIFI_POWER_19_5dBm);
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
        WiFi.setTxPower(WIFI_POWER_19_5dBm);
        WiFi.softAP(Config::AP_SSID, NULL, 6, 0, 4);
        vTaskDelay(pdMS_TO_TICKS(25));

        dnsServer.setTTL(0);
        dnsServer.setErrorReplyCode(DNSReplyCode::NoError);
        dnsServer.start(53, "*", WiFi.softAPIP());
        portal.begin();

        state_timer_ms       = millis();
        state.ap_mode_active = true;
        state.ap_clients     = 0;
        state.wifi_sleeping  = false;
        state.setNetworkInfo(Config::AP_SSID, WiFi.softAPIP().toString().c_str());
        if (!state.onboarded) {
            state.sys_ui_state = SystemUiState::SYS_ONBOARDING_WIZARD;
            if (state.onboarding_step == OnboardingStep::WIZ_STEP_WELCOME_SOUND && BootSafetyGuard::isForceApRecovery()) {
                state.onboarding_step = OnboardingStep::WIZ_STEP_WIFI_AP;
            }
        } else {
            // Для вже налаштованої шкатулки одразу показуємо QR-екран MagicBox-AP / 192.168.4.1 (без кроку SOUND?)
            state.sys_ui_state = SystemUiState::SYS_NETWORK_DIAG;
        }
        state.registerActivity();
        net_mode = NetMode::AP_PORTAL;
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

        state.wifi_connected = true;
        state.ap_mode_active = false;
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

            if (modem_sleep_now) {
                WiFi.setSleep(false);
                modem_sleep_now = false;
            }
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
            enterApPortalMode();
        }

        // Плавне підключення до нового домашнього Wi-Fi без жорсткого ESP.restart()
        if (state.cmd_connect_wifi.exchange(false)) {
            uint32_t flush_start = millis();
            while (millis() - flush_start < 350) {
                portal.handle();
                vTaskDelay(pdMS_TO_TICKS(10));
            }
            dnsServer.stop();
            WiFi.softAPdisconnect(true);
            storage.loadWifiCredentials(saved_ssid, saved_pass);
            state.has_saved_wifi = (saved_ssid.length() > 0);
            if (saved_ssid.length() > 0) {
                if (state.sys_ui_state == SystemUiState::SYS_ONBOARDING_WIZARD) {
                    state.onboarding_step = OnboardingStep::WIZ_STEP_CONNECTING;
                    state.ui_force_dirty = true;
                }
                startStaConnection();
            }
        }

        if (net_mode != NetMode::BLACKOUT_ECO && net_mode != NetMode::BLACKOUT_PROBE) {
            portal.handle();
        }

        switch (net_mode) {
            case NetMode::AP_PORTAL: {
                dnsServer.processNextRequest();
                uint8_t clients = WiFi.softAPgetStationNum();
                if (clients != state.ap_clients) {
                    state.ap_clients = clients;
                    state.triggerLedNotification(NOTIFY_CYAN_WAVE, false);
                }
                // Не вимикаємо AP за таймаутом у майстрі першого запуску, Failsafe або Force-AP Recovery
                bool in_wizard = (state.sys_ui_state == SystemUiState::SYS_ONBOARDING_WIZARD);
                bool in_rescue = BootSafetyGuard::isFailsafeMode() || BootSafetyGuard::isForceApRecovery();
                if (clients > 0 || in_wizard || in_rescue) {
                    state_timer_ms = millis();
                } else if (millis() - state_timer_ms >= Config::AP_PORTAL_TIMEOUT_MS) {
                    enterBlackoutEcoMode();
                }
                break;
            }
            case NetMode::CONNECTING: {
                bool in_wizard = (state.sys_ui_state == SystemUiState::SYS_ONBOARDING_WIZARD);
                uint32_t timeout_ms = in_wizard ? 20000UL : Config::WIFI_BOOT_TIMEOUT_MS;
                if (WiFi.status() == WL_CONNECTED && WiFi.localIP() != IPAddress(0, 0, 0, 0) && WiFi.gatewayIP() != IPAddress(0, 0, 0, 0)) {
                    onWifiConnected();
                } else if (millis() - state_timer_ms >= timeout_ms) {
                    if (in_wizard) {
                        // Невірний пароль або недоступна мережа під час першого запуску -> повертаємося до AP!
                        state.onboarding_step = OnboardingStep::WIZ_STEP_WIFI_AP;
                        state.showHudToast("Wi-Fi помилка", "Перевірте пароль", 2800);
                        enterApPortalMode();
                    } else {
                        state.had_blackout_drop = true;
                        enterBlackoutEcoMode();
                    }
                }
                break;
            }
            case NetMode::CONNECTED:
                if (WiFi.status() == WL_CONNECTED) {
                    scanner.checkAsyncScan();
                    // Адаптивний Modem Sleep: у тихі години або DND економимо струм радіомодуля (зниження нагріву корпусу)
                    bool quiet = (state.quiet_hours_active || state.dnd_mode) && !state.audio_playing && !state.ota_in_progress && !state.tls_in_flight;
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
                if (WiFi.status() == WL_CONNECTED && WiFi.localIP() != IPAddress(0, 0, 0, 0) && WiFi.gatewayIP() != IPAddress(0, 0, 0, 0)) onWifiConnected();
                else if (millis() - state_timer_ms >= 15000) enterBlackoutEcoMode();
                break;
            default:
                break;
        }
    }
};