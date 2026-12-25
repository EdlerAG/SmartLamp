#pragma once
#include <Arduino.h>
#include <esp_mac.h>
#include "Config.h"

/** Чим одна лампа відрізняється від іншої з такою самою прошивкою. */
namespace DeviceId {
    inline const uint8_t* mac() {
        static uint8_t s_mac[6] = {0};
        if (!s_mac[0] && !s_mac[5]) esp_read_mac(s_mac, ESP_MAC_WIFI_STA);
        return s_mac;
    }

    // Номер чипа: за ним сервер упізнає лампу
    inline const char* chip() {
        static char s_id[13] = "";
        if (!s_id[0]) {
            const uint8_t* m = mac();
            snprintf(s_id, sizeof(s_id), "%02x%02x%02x%02x%02x%02x", m[0], m[1], m[2], m[3], m[4], m[5]);
        }
        return s_id;
    }

    // Назва точки доступу: дві лампи поруч не сплутаєш
    inline const char* hotspot() {
        static char s_ssid[24] = "";
        if (!s_ssid[0]) snprintf(s_ssid, sizeof(s_ssid), "%s-%02X%02X", Config::AP_NAME, mac()[4], mac()[5]);
        return s_ssid;
    }
}
