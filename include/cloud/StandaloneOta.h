#pragma once
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Update.h>
#include <esp_ota_ops.h>
#include <esp_task_wdt.h>
#include <memory>
#include "cloud/RootCaBundle.h"
#include "cloud/SignedImage.h"

using OtaProgressCallback = void(*)(uint8_t percent);

/** Оновлення прошивки за посиланням і повернення до попередньої. */
class StandaloneOta {
public:
    static bool canRollback() {
        return esp_ota_check_rollback_is_possible();
    }

    static bool rollback(String* err_out = nullptr) {
        if (!esp_ota_check_rollback_is_possible()) {
            if (err_out) *err_out = "Попередній валідний розділ Flash відсутній.";
            return false;
        }
        esp_err_t err = esp_ota_mark_app_invalid_rollback_and_reboot();
        if (err == ESP_OK || Update.rollBack()) return true;
        if (err_out) *err_out = "Помилка rollback (0x" + String((unsigned)err, HEX) + ").";
        return false;
    }

    // device_key передається лише для адреси власного сервера, рішення за тим, хто викликає
    static bool flashFromUrl(const char* url, const char* expected_sha256, OtaProgressCallback cb, String& err, const char* device_key) {
        String str_url(url ? url : "");
        str_url.trim();
        const bool is_https = str_url.startsWith("https://");
        if (!is_https && !str_url.startsWith("http://")) {
            err = "Некоректна адреса прошивки";
            return false;
        }
        if (WiFi.status() != WL_CONNECTED) {
            err = "Немає Wi-Fi";
            return false;
        }

        WiFiClientSecure sec_client;
        WiFiClient       net_client;
        HTTPClient       http;
        if (is_https) {
            sec_client.setCACert(SMARTLAMP_ROOT_CA_PEM);
            sec_client.setTimeout(10);
        }
        http.setConnectTimeout(7000);
        http.setTimeout(10000);
        http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);   // прошивка живе за тією адресою, яку назвав сервер

        // Сервер міг саме перезапускатися: з'єднатися пробуємо тричі
        int code = -1;
        for (uint8_t attempt = 0; attempt < 3 && code < 0; ++attempt) {
            if (attempt) {
                http.end();
                vTaskDelay(pdMS_TO_TICKS(4000));
            }
            esp_task_wdt_reset();
            if (!(is_https ? http.begin(sec_client, str_url) : http.begin(net_client, str_url))) {
                err = "Не вдалося відкрити з'єднання";
                return false;
            }
            http.setUserAgent("SmartLamp-OTA");
            if (device_key && device_key[0] != '\0') http.addHeader("X-Device-Key", device_key);
            code = http.GET();
            esp_task_wdt_reset();
        }
        const int total = http.getSize();
        if (code != HTTP_CODE_OK || total < (int)SignedImage::MIN_SIZE) {
            err = code == HTTP_CODE_OK ? String("Файл прошивки неповний") : "Сервер відповів " + String(code);
            http.end();
            return false;
        }

        // Обидва буфери великі для стека хмарної задачі, тож беремо їх з купи
        constexpr size_t CHUNK = 4096;
        std::unique_ptr<uint8_t[]> buf(new (std::nothrow) uint8_t[CHUNK]);
        std::unique_ptr<SignedImage> image(new (std::nothrow) SignedImage());
        if (!buf || !image) {
            err = "Бракує пам'яті";
            http.end();
            return false;
        }

        image->begin();
        WiFiClient* stream = http.getStreamPtr();
        const uint32_t started = millis();
        uint32_t last_data = started;
        uint8_t last_pct = 255;
        while (image->size() < (size_t)total) {
            esp_task_wdt_reset();
            const uint32_t now = millis();
            if (now - started > 180000UL || now - last_data > 15000UL) {
                err = "Завантаження зависло";
                break;
            }
            const size_t left = (size_t)total - image->size();
            const int avail = stream->available();
            if (avail <= 0) {
                if (!http.connected()) {
                    err = "Зв'язок обірвався";
                    break;
                }
                vTaskDelay(pdMS_TO_TICKS(2));
                continue;
            }
            const int got = stream->read(buf.get(), min(min((size_t)avail, CHUNK), left));
            if (got <= 0) continue;
            last_data = now;
            if (!image->feed(buf.get(), (size_t)got)) {
                err = image->error();
                break;
            }
            const uint8_t pct = (uint8_t)((uint64_t)image->size() * 100ULL / (uint64_t)total);
            if (pct != last_pct) {
                last_pct = pct;
                if (cb) cb(pct);
                vTaskDelay(pdMS_TO_TICKS(1));
            }
        }
        http.end();
        if (err.length()) return false;

        char sha[65];
        image->fileSha256(sha);
        if (expected_sha256 && strlen(expected_sha256) == 64 && strcasecmp(expected_sha256, sha) != 0) {
            err = "Файл прошивки пошкоджений";
            return false;
        }
        if (!image->finish(SignedImage::Trust::SIGNED_ONLY)) {
            err = image->error();
            return false;
        }
        Serial.printf("[OTA] %d B, sha %s\n", total, sha);
        return true;
    }
};
