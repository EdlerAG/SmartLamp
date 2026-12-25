#pragma once
#include <WebServer.h>
#include <WiFi.h>
#include <functional>
#include <memory>
#include "core/AppState.h"
#include "core/BootSafetyGuard.h"
#include "core/CommandRouter.h"
#include "core/StorageService.h"
#include "cloud/SignedImage.h"
#include "cloud/StandaloneOta.h"
#include "network/PortalAuth.h"
#include "network/WifiScanner.h"
#include "network/WebPortalHtml.h"

/** Сторінка самої лампи: налаштування Wi-Fi та керування, коли інтернету немає. */
class PortalServer {
private:
    WebServer       server{80};
    AppState&       state;
    StorageService& storage;
    WifiScanner&    scanner;
    PortalAuth      auth;
    uint32_t        reboot_at_ms = 0;
    bool            started = false;

    std::unique_ptr<SignedImage> upload_image;
    size_t upload_total = 0;
    bool   upload_ok    = false;
    String upload_error;

    // Чужий сайт, відкритий у домашній мережі, не повинен керувати лампою:
    // браузер завжди додає Origin до міжсайтових POST-запитів, тож звіряємо його з Host.
    bool sameOrigin() {
        const String origin = server.header("Origin");
        if (origin.length() == 0) return true;                 // curl, застосунки, навігація
        const int p = origin.indexOf("://");
        return p > 0 && origin.substring(p + 3).equalsIgnoreCase(server.hostHeader());
    }

    // Точка доступу лампи закрита паролем з екрана, тому тим, хто в ній, код уже не потрібен
    bool fromHotspot() {
        return state.ap_mode_active && server.client().localIP() == WiFi.softAPIP();
    }

    bool allowed() {
        return sameOrigin() && (fromHotspot() || auth.cookieValid(server.header("Cookie")));
    }

    void sendJson(int code, const char* json) {
        server.sendHeader("Cache-Control", "no-store");
        server.send(code, "application/json", json);
    }

    void guarded(const char* path, HTTPMethod method, std::function<void()> handler) {
        server.on(path, method, [this, handler]() {
            if (allowed()) handler();
            else sendJson(401, "{\"ok\":false,\"err\":\"Потрібен код з екрана лампи\"}");
        });
    }

    void sendPortalPage() {
        server.sendHeader("Cache-Control", "no-store");
        server.sendHeader("X-Frame-Options", "DENY");
        server.send_P(200, "text/html", PORTAL_HTML);
    }

    void redirectCaptive() {
        server.sendHeader("Cache-Control", "no-store");
        server.sendHeader("Location", "http://192.168.4.1/", true);
        server.send(302, "text/plain", "");
    }

    void addSessionRoutes() {
        server.on("/api/session", HTTP_GET, [this]() {
            char buf[64];
            snprintf(buf, sizeof(buf), "{\"ok\":%s,\"ap\":%s}", allowed() ? "true" : "false", fromHotspot() ? "true" : "false");
            sendJson(200, buf);
        });
        server.on("/api/code", HTTP_POST, [this]() {
            const uint32_t wait = sameOrigin() ? auth.showCode() : 60;
            char buf[48];
            snprintf(buf, sizeof(buf), "{\"ok\":%s,\"wait\":%lu}", wait ? "false" : "true", (unsigned long)wait);
            sendJson(wait ? 429 : 200, buf);
        });
        server.on("/api/login", HTTP_POST, [this]() {
            if (!sameOrigin() || !auth.login(server.arg("code"))) {
                sendJson(403, "{\"ok\":false}");
                return;
            }
            server.sendHeader("Set-Cookie", auth.cookie());
            sendJson(200, "{\"ok\":true}");
        });
    }

    void addControlRoutes() {
        guarded("/api/status", HTTP_GET, [this]() {
            static char buf[1792];
            CommandRouter::buildStatusJson(state, buf, sizeof(buf), false);
            sendJson(200, buf);
        });

        guarded("/api/cmd", HTTP_POST, [this]() {
            if (server.hasArg("mode")) CommandRouter::setLightMode(state, (uint8_t)server.arg("mode").toInt());
            else if (server.hasArg("brt")) CommandRouter::setBrightnessPercent(state, (uint8_t)constrain(server.arg("brt").toInt(), 1L, 100L));
            else if (server.hasArg("sleep")) CommandRouter::setSleepTimer(state, (uint16_t)constrain(server.arg("sleep").toInt(), 0L, 720L));
            sendJson(200, "{\"ok\":true}");
        });

        guarded("/api/msg", HTTP_POST, [this]() {
            String text = server.arg("msg");
            text.trim();
            if (text.length()) CommandRouter::pushMessage(state, "Поруч", text.c_str());
            sendJson(200, "{\"ok\":true}");
        });
    }

    void addSetupRoutes() {
        guarded("/api/scan", HTTP_GET, [this]() {
            scanner.checkAsyncScan();
            if (server.hasArg("refresh")) scanner.triggerAsyncScan();
            sendJson(200, scanner.isScanning() ? "{\"scanning\":true}" : scanner.getCachedJson());
        });

        guarded("/save", HTTP_POST, [this]() {
            String ssid = server.arg("ssid");
            ssid.trim();
            if (ssid.length() == 0) {
                sendJson(400, "{\"ok\":false}");
                return;
            }
            wanted = {ssid, server.arg("pass")};
            join_seen = false;
            state.wifi_join = WifiJoin::TRYING;
            sendJson(200, "{\"ok\":true}");
            state.cmd_connect_wifi = true;
        });

        // Сторінка питає, чи вийшло: точка доступу лампи працює, доки не покаже відповідь
        guarded("/api/join", HTTP_GET, [this]() {
            static const char* const NAMES[] = {"none", "trying", "ok", "password", "missing", "silent"};
            const WifiJoin now = state.wifi_join;
            char buf[48];
            snprintf(buf, sizeof(buf), "{\"state\":\"%s\"}", NAMES[(uint8_t)now]);
            sendJson(200, buf);
            if (now == WifiJoin::OK && !join_seen) {
                server.client().flush();
                delay(150);
                join_seen = true;
            }
        });

        guarded("/api/cloud", HTTP_POST, [this]() {
            String url = server.arg("oracle_url"), key = server.arg("oracle_key");
            url.trim();
            key.trim();
            storage.saveOracleConfig(state, url, key);
            sendJson(200, "{\"ok\":true}");
        });

        // Відкат і скидання виконує main.cpp, коли відповідь уже пішла
        guarded("/api/rollback", HTTP_POST, [this]() {
            const bool can = StandaloneOta::canRollback();
            sendJson(can ? 200 : 400, can ? "{\"ok\":true}" : "{\"ok\":false,\"err\":\"Попередньої прошивки немає\"}");
            if (can) state.cmd_rollback = true;
        });
        guarded("/api/factory-reset", HTTP_POST, [this]() {
            sendJson(200, "{\"ok\":true}");
            state.cmd_factory_reset = true;
        });
    }

    void rejectUpload(const char* why) {
        upload_error = why;
        if (upload_image) {
            upload_image.reset();
            state.ota_in_progress = false;
        }
    }

    void onUpdateChunk() {
        HTTPUpload& up = server.upload();
        esp_task_wdt_reset();
        if (up.status == UPLOAD_FILE_START) {
            upload_ok = false;
            upload_error = "";
            upload_image.reset();
            if (!allowed()) return rejectUpload("Потрібен код з екрана лампи");
            // Під час пробного запуску нової прошивки запасний розділ чіпати не можна (крім режиму порятунку)
            if ((BootSafetyGuard::isProbationActive() && !BootSafetyGuard::isFailsafeMode()) || state.ota_in_progress.exchange(true)) {
                return rejectUpload("Лампа вже оновлюється. Спробуй за кілька хвилин.");
            }
            upload_image.reset(new (std::nothrow) SignedImage());
            if (!upload_image) {
                state.ota_in_progress = false;
                return rejectUpload("Бракує пам'яті");
            }
            upload_total = server.clientContentLength();
            upload_image->begin();
            WiFi.setSleep(false);
            state.ota_progress = 0;
            state.registerActivity();
        } else if (up.status == UPLOAD_FILE_WRITE) {
            if (!upload_image) return;
            if (!upload_image->feed(up.buf, up.currentSize)) return rejectUpload(upload_image->error());
            const size_t total = upload_total ? upload_total : 1800000;
            state.ota_progress = (uint8_t)min<uint32_t>(99, (uint64_t)upload_image->size() * 100ULL / total);
            state.registerActivity();
        } else if (up.status == UPLOAD_FILE_END) {
            if (!upload_image) return;
            upload_ok = upload_image->finish(fromHotspot() ? SignedImage::Trust::LOCAL_RESCUE : SignedImage::Trust::SIGNED_ONLY);
            if (!upload_ok) return rejectUpload(upload_image->error());
            state.ota_progress = 100;
            upload_image.reset();
            state.ota_in_progress = false;
        } else if (up.status == UPLOAD_FILE_ABORTED) {
            rejectUpload("Зв'язок обірвався");
            state.registerActivity();
        }
    }

    void addUpdateRoute() {
        server.on("/update", HTTP_POST, [this]() {
            server.sendHeader("Connection", "close");
            server.send(upload_ok ? 200 : 400, "text/plain; charset=utf-8",
                        upload_ok ? "OK" : (upload_error.length() ? upload_error : String("Файл не дійшов")));
            if (upload_ok) {
                BootSafetyGuard::markLocalOtaPending();
                reboot_at_ms = millis() + 700;
            }
        }, [this]() { onUpdateChunk(); });
    }

public:
    struct Network { String ssid, pass; };
    Network wanted;             // мережа, яку обрали на сторінці
    bool    join_seen = false;  // сторінка вже показала, що все вийшло

    PortalServer(AppState& st, StorageService& stor, WifiScanner& scan)
        : state(st), storage(stor), scanner(scan), auth(st, stor) {}

    void stop() {
        if (started) {
            server.stop();
            started = false;
        }
    }

    void begin() {
        if (started) return;
        server.enableDelay(false);
        static const char* HEADERS[] = {"Origin", "Cookie"};
        server.collectHeaders(HEADERS, 2);

        for (const char* page : {"/", "/setup", "/hotspot-detect.html", "/library/test/success.html", "/success.txt"}) {
            server.on(page, HTTP_GET, [this]() { sendPortalPage(); });
        }
        for (const char* probe : {"/generate_204", "/gen_204", "/ncsi.txt", "/connecttest.txt", "/redirect", "/canonical.html"}) {
            server.on(probe, HTTP_GET, [this]() { redirectCaptive(); });
        }
        addSessionRoutes();
        addControlRoutes();
        addSetupRoutes();
        addUpdateRoute();
        server.onNotFound([this]() {
            if (server.method() == HTTP_GET) sendPortalPage();
            else server.send(404, "text/plain", "");
        });

        server.begin();
        started = true;
    }

    void handle() {
        if (started) server.handleClient();
        if (reboot_at_ms > 0 && (int32_t)(millis() - reboot_at_ms) >= 0) {
            delay(50);
            ESP.restart();
        }
    }
};
