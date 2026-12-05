#pragma once
#include <WebServer.h>
#include <Update.h>
#include <WiFi.h>
#include "core/AppState.h"
#include "core/BootSafetyGuard.h"
#include "core/CommandRouter.h"
#include "cloud/CloudOtaService.h"
#include "core/StorageService.h"
#include "network/WifiScanner.h"
#include "network/WebPortalHtml.h"

class PortalServer {
private:
    WebServer server{80};
    AppState& state;
    StorageService& storage;
    WifiScanner& scanner;
    uint32_t reboot_at_ms = 0;
    bool started = false;
    bool ota_header_checked = false;
    bool ota_upload_ok = false;
    bool ota_rejected_busy = false;
    uint8_t ota_hdr_buf[16];
    size_t ota_hdr_len = 0;
    size_t ota_written_bytes = 0;

    void addCorsHeaders() {
        server.sendHeader("Access-Control-Allow-Origin", "*");
        server.sendHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
        server.sendHeader("Access-Control-Allow-Headers", "Content-Type, Authorization");
    }

    void sendPortalPage() {
        server.sendHeader("Cache-Control", "no-cache, no-store, must-revalidate");
        server.send_P(200, "text/html", PORTAL_HTML);
    }

    void redirectCaptive() {
        server.sendHeader("Cache-Control", "no-cache, no-store, must-revalidate");
        server.sendHeader("Location", "http://192.168.4.1/", true);
        server.send(302, "text/plain", "");
    }

public:
    PortalServer(AppState& st, StorageService& stor, WifiScanner& scan)
        : state(st), storage(stor), scanner(scan) {}

    void stop() {
        if (started) {
            server.stop();
            started = false;
        }
    }

    void begin() {
        if (started) return;
        server.enableDelay(false);

        server.on("/", HTTP_GET, [this]() { sendPortalPage(); });
        server.on("/setup", HTTP_GET, [this]() { sendPortalPage(); });
        server.on("/hotspot-detect.html", HTTP_GET, [this]() { sendPortalPage(); });
        server.on("/library/test/success.html", HTTP_GET, [this]() { sendPortalPage(); });
        server.on("/success.txt", HTTP_GET, [this]() { sendPortalPage(); });

        server.on("/generate_204", HTTP_GET, [this]() { redirectCaptive(); });
        server.on("/gen_204", HTTP_GET, [this]() { redirectCaptive(); });
        server.on("/ncsi.txt", HTTP_GET, [this]() { redirectCaptive(); });
        server.on("/connecttest.txt", HTTP_GET, [this]() { redirectCaptive(); });
        server.on("/redirect", HTTP_GET, [this]() { redirectCaptive(); });
        server.on("/canonical.html", HTTP_GET, [this]() { redirectCaptive(); });

        server.on("/api/status", HTTP_GET, [this]() {
            addCorsHeaders();
            char buf[1280];
            CommandRouter::buildStatusJson(state, buf, sizeof(buf));
            server.send(200, "application/json", buf);
        });

        server.on("/api/inbox", HTTP_GET, [this]() {
            addCorsHeaders();
            char buf[768];
            CommandRouter::buildInboxJson(state, buf, sizeof(buf));
            server.send(200, "application/json", buf);
        });

        server.on("/api/cmd", HTTP_POST, [this]() {
            addCorsHeaders();
            if (server.hasArg("set_mode")) {
                CommandRouter::setLightMode(state, (uint8_t)server.arg("set_mode").toInt());
            } else if (server.hasArg("set_brt")) {
                String b = server.arg("set_brt");
                if (b == "auto") CommandRouter::setBrightnessPreset(state, true);
                else CommandRouter::setBrightnessPreset(state, false, (uint8_t)b.toInt());
            } else if (server.hasArg("sleep")) {
                CommandRouter::setSleepTimer(state, (uint16_t)server.arg("sleep").toInt());
            } else if (server.hasArg("react")) {
                String r = server.arg("react");
                if (r == "fire")       CommandRouter::triggerReaction(state, NOTIFY_FIRE);
                else if (r == "zap")   CommandRouter::triggerReaction(state, NOTIFY_LIGHTNING);
                else if (r == "cat")   CommandRouter::triggerReaction(state, NOTIFY_CAT);
                else if (r == "ufo")   CommandRouter::triggerReaction(state, NOTIFY_UFO);
                else if (r == "crown") CommandRouter::triggerReaction(state, NOTIFY_CROWN);
            } else {
                String act = server.arg("do");
                if (act == "mode") {
                    if (server.hasArg("id")) CommandRouter::setLightMode(state, (uint8_t)server.arg("id").toInt());
                    else CommandRouter::nextLightMode(state);
                } else if (act == "brt") {
                    CommandRouter::cycleBrightness(state);
                } else if (act == "sleep") {
                    CommandRouter::setSleepTimer(state, (uint16_t)server.arg("min").toInt());
                } else if (act == "reaction") {
                    uint8_t rid = (uint8_t)server.arg("id").toInt();
                    NotifyLedType rtype = (NotifyLedType)constrain(rid + 1, (int)NOTIFY_FIRE, (int)NOTIFY_CROWN);
                    CommandRouter::triggerReaction(state, rtype);
                } else if (act == "power") {
                    CommandRouter::togglePower(state);
                } else if (act == "next_msg") {
                    CommandRouter::nextInboxMessage(state);
                }
            }
            server.send(200, "application/json", "{\"ok\":true}");
        });

        server.on("/api/msg", HTTP_POST, [this]() {
            addCorsHeaders();
            String s = server.arg("sender");
            String m = server.arg("msg");
            s.trim(); m.trim();
            if (m.length() > 0) {
                CommandRouter::pushMessage(state, s.length() ? s.c_str() : "Smart App", m.c_str());
            }
            server.send(200, "application/json", "{\"ok\":true}");
        });

        server.on("/api/tg", HTTP_POST, [this]() {
            addCorsHeaders();
            String tok = server.arg("token");
            String adm = server.arg("admin_id");
            String grl = server.arg("girl_id");
            tok.trim(); adm.trim(); grl.trim();
            storage.saveTelegramConfig(state, tok, adm, grl);
            server.send(200, "application/json", "{\"ok\":true}");
        });

        server.on("/api/cloud", HTTP_POST, [this]() {
            String url = server.arg("oracle_url");
            String key = server.arg("oracle_key");
            url.trim(); key.trim();
            storage.saveOracleConfig(state, url, key);
            server.send(200, "application/json", "{\"ok\":true}");
        });

        server.on("/api/rollback", HTTP_POST, [this]() {
            if (StandaloneOta::canRollback()) {
                server.send(200, "application/json", "{\"ok\":true,\"msg\":\"Rolling back to previous OTA slot\"}");
                // Відкладений відкат у main.cpp після відправки HTTP 200
                state.cmd_rollback = true;
            } else {
                server.send(400, "application/json", "{\"ok\":false,\"err\":\"Попередній перевірений слот OTA недоступний\"}");
            }
        });

        server.on("/api/factory-reset", HTTP_POST, [this]() {
            server.send(200, "application/json", "{\"ok\":true}");
            state.cmd_factory_reset = true;
        });

        server.on("/api/scan", HTTP_GET, [this]() {
            addCorsHeaders();
            scanner.checkAsyncScan();
            if (server.hasArg("refresh")) {
                scanner.triggerAsyncScan();
                server.send(200, "application/json", "{\"scanning\":true}");
                return;
            }
            if (scanner.isScanning()) {
                server.send(200, "application/json", "{\"scanning\":true}");
                return;
            }
            server.send(200, "application/json", scanner.getCachedJson());
        });

        server.on("/save", HTTP_POST, [this]() {
            String new_ssid = server.arg("ssid");
            String new_pass = server.arg("pass");
            new_ssid.trim();
            if (new_ssid.length() > 0) {
                storage.saveWifiCredentials(new_ssid, new_pass);
                server.send(200, "text/plain; charset=utf-8", "Мережу збережено! Шкатулка підключається до Wi-Fi...");
                state.cmd_connect_wifi = true;
            } else {
                server.send(400, "text/plain; charset=utf-8", "Помилка SSID");
            }
        });

        server.on("/update", HTTP_POST, [this]() {
            server.sendHeader("Connection", "close");
            if (ota_rejected_busy) {
                server.send(409, "text/plain; charset=utf-8", "BUSY: Вже триває OTA-оновлення або активна пробація");
                return;
            }
            bool ok = ota_upload_ok && !Update.hasError();
            server.send(ok ? 200 : 400, "text/plain; charset=utf-8", ok ? "OK" : "FAIL: Невалідний або обірваний файл прошивки");
            if (ok) {
                BootSafetyGuard::markLocalOtaPending();
                reboot_at_ms = millis() + 700;
            }
        }, [this]() {
            HTTPUpload& upload = server.upload();
            if (upload.status == UPLOAD_FILE_START) {
                ota_rejected_busy = false;
                ota_header_checked = false;
                ota_upload_ok = false;
                ota_hdr_len = 0;
                ota_written_bytes = 0;
                // Блокуємо паралельне OTA або запис поверх слота відкату під час пробації (крім Failsafe)
                if ((BootSafetyGuard::isProbationActive() && !BootSafetyGuard::isFailsafeMode()) ||
                    state.ota_in_progress.exchange(true)) {
                    ota_rejected_busy = true;
                    return;
                }
                WiFi.setSleep(false);
                state.ota_progress = 0;
                state.registerActivity();
                esp_task_wdt_reset();
            } else if (upload.status == UPLOAD_FILE_WRITE) {
                esp_task_wdt_reset();
                if (ota_rejected_busy || !state.ota_in_progress) return;
                if (!ota_header_checked && upload.currentSize > 0) {
                    size_t need = (ota_hdr_len < 14) ? (14 - ota_hdr_len) : 0;
                    size_t take = (upload.currentSize < need) ? upload.currentSize : need;
                    if (take > 0) {
                        memcpy(ota_hdr_buf + ota_hdr_len, upload.buf, take);
                        ota_hdr_len += take;
                    }
                    if (ota_hdr_len >= 1 && ota_hdr_buf[0] != 0xE9) {
                        state.ota_in_progress = false;
                        return;
                    }
                    if (ota_hdr_len < 14) return;
                    uint16_t chip_id = (uint16_t)ota_hdr_buf[12] | ((uint16_t)ota_hdr_buf[13] << 8);
                    if (chip_id != 0x0009 || !Update.begin(UPDATE_SIZE_UNKNOWN, U_FLASH)) {
                        state.ota_in_progress = false;
                        return;
                    }
                    ota_header_checked = true;
                    if (Update.write(ota_hdr_buf, ota_hdr_len) != ota_hdr_len) {
                        Update.abort();
                        state.ota_in_progress = false;
                        return;
                    }
                    ota_written_bytes += ota_hdr_len;
                    if (upload.currentSize > take) {
                        size_t rem = upload.currentSize - take;
                        if (Update.write(upload.buf + take, rem) != rem) {
                            Update.abort();
                            state.ota_in_progress = false;
                            return;
                        }
                        ota_written_bytes += rem;
                    }
                } else {
                    size_t w = Update.write(upload.buf, upload.currentSize);
                    if (w != upload.currentSize) {
                        Update.abort();
                        state.ota_in_progress = false;
                        return;
                    }
                    ota_written_bytes += w;
                }
                // Приблизний прогрес на дисплеї (~1.55 MB типова прошивка)
                size_t raw_pct = (ota_written_bytes * (size_t)100) / (size_t)1550000;
                uint8_t est_pct = (uint8_t)(raw_pct > 99 ? 99 : raw_pct);
                state.ota_progress = est_pct;
                state.registerActivity();
            } else if (upload.status == UPLOAD_FILE_END) {
                esp_task_wdt_reset();
                if (ota_rejected_busy) return;
                if (state.ota_in_progress && ota_header_checked && ota_written_bytes >= 150000) {
                    ota_upload_ok = Update.end(true);
                    if (ota_upload_ok) state.ota_progress = 100;
                } else {
                    if (ota_header_checked) Update.abort();
                    ota_upload_ok = false;
                }
                state.ota_in_progress = false;
            } else if (upload.status == UPLOAD_FILE_ABORTED) {
                if (!ota_rejected_busy) {
                    if (ota_header_checked) Update.abort();
                    ota_upload_ok = false;
                    state.ota_in_progress = false;
                }
                state.registerActivity();
            }
        });

        server.onNotFound([this]() {
            if (server.method() == HTTP_OPTIONS) {
                addCorsHeaders();
                server.send(204);
                return;
            }
            sendPortalPage();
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