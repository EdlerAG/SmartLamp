#pragma once
#include <Arduino.h>
#include "core/AppState.h"
#include "core/StorageService.h"

/**
 * Доступ до сторінки лампи в домашній мережі.
 * Браузер просить код, лампа показує 6 цифр на екрані, і цей браузер запам'ятовується.
 * Отже, керувати може лише той, хто бачить лампу, а не кожен гість у Wi-Fi.
 */
class PortalAuth {
private:
    static constexpr uint32_t CODE_TTL_MS = 120000;
    static constexpr uint8_t  MAX_TRIES   = 5;

    AppState&       state;
    StorageService& storage;
    String   key;
    char     code[7]    = "";
    uint8_t  tries      = 0;
    uint8_t  strikes    = 0;     // скільки кодів поспіль не вгадали
    uint32_t code_at    = 0;
    uint32_t locked_at  = 0;
    uint32_t locked_for = 0;

    static bool same(const char* a, const char* b, size_t n) {
        uint8_t diff = 0;
        for (size_t i = 0; i < n; ++i) diff |= (uint8_t)a[i] ^ (uint8_t)b[i];
        return diff == 0;
    }

    const String& browserKey() {
        if (key.length() != 32) key = storage.portalKey();
        return key;
    }

    void lock(uint32_t ms) {
        locked_at = millis();
        locked_for = ms;
    }

    void dropCode() {
        code[0] = '\0';
        state.portal_code_until_ms = 0;
        state.ui_force_dirty = true;
    }

public:
    PortalAuth(AppState& st, StorageService& stor) : state(st), storage(stor) {}

    bool cookieValid(const String& cookies) {
        const int at = cookies.indexOf("lamp=");
        const String& k = browserKey();
        if (at < 0 || k.length() != 32 || cookies.length() < (unsigned)at + 5 + 32) return false;
        return same(cookies.c_str() + at + 5, k.c_str(), 32);
    }

    String cookie() { return "lamp=" + browserKey() + "; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict"; }

    // 0: код на екрані; інакше скільки секунд зачекати
    uint32_t showCode() {
        const uint32_t now = millis();
        if (locked_for && now - locked_at < locked_for) return (locked_for - (now - locked_at)) / 1000UL + 1UL;
        if (code[0] == '\0' || now - code_at >= CODE_TTL_MS) {
            snprintf(code, sizeof(code), "%06lu", (unsigned long)(esp_random() % 1000000UL));
            code_at = now;
            tries = 0;
            portENTER_CRITICAL(&state.mux);
            memcpy(state.portal_code, code, sizeof(code));
            portEXIT_CRITICAL(&state.mux);
        }
        state.portal_code_until_ms = code_at + CODE_TTL_MS;
        state.registerActivity();
        state.ui_force_dirty = true;
        return 0;
    }

    bool login(const String& typed) {
        if (code[0] == '\0') return false;
        if (millis() - code_at >= CODE_TTL_MS) {
            dropCode();
            return false;
        }
        if (typed.length() == 6 && same(typed.c_str(), code, 6)) {
            strikes = 0;
            dropCode();
            return true;
        }
        if (++tries >= MAX_TRIES) {
            dropCode();
            lock(60000UL << min<uint8_t>(strikes, 6));     // 1 хв, 2, 4 … 64
            if (strikes < 6) ++strikes;
        }
        return false;
    }
};
