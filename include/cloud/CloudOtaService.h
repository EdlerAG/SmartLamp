#pragma once
#include <Arduino.h>
#include "core/AppState.h"
#include "cloud/StandaloneOta.h"

/** Оновлення з сервера: показує поступ на екрані й тримає Wi-Fi на повній швидкості. */
class CloudOtaService {
private:
    struct OtaStateGuard {
        AppState& st;
        explicit OtaStateGuard(AppState& s) : st(s) {
            st.ota_in_progress = true;
            st.ota_progress    = 0;
            st.tls_in_flight   = true;
            WiFi.setSleep(false);
            st.registerActivity();
        }
        ~OtaStateGuard() {
            st.ota_in_progress = false;
            st.tls_in_flight   = false;
            st.registerNetActivity();
            st.registerActivity();
        }
    };

    static inline AppState* progress_state = nullptr;

public:
    static bool flashFromUrl(AppState& state, const char* url, String& err, const char* expected_sha256, const char* device_key) {
        OtaStateGuard guard(state);
        progress_state = &state;
        const bool ok = StandaloneOta::flashFromUrl(url, expected_sha256, [](uint8_t pct) {
            progress_state->ota_progress = pct;
            progress_state->registerActivity();
        }, err, device_key);
        if (ok) state.ota_progress = 100;
        return ok;
    }
};
