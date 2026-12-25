#pragma once
#include <esp_task_wdt.h>
#include <esp_core_dump.h>
#include <esp_flash.h>
#include "core/IService.h"
#include "Config.h"
#include "core/AppState.h"
#include "core/BootSafetyGuard.h"
#include "core/CommandRouter.h"
#include "core/DeviceId.h"
#include "core/StorageService.h"
#include "ui/DisplayService.h"
#include "cloud/CloudOtaService.h"
#include "cloud/RootCaBundle.h"
#include "cloud/TgJsonUtils.h"
#include "utils/Crc32.h"
#include "utils/TextSanitizer.h"
#include <atomic>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#undef INADDR_NONE
#include <esp_websocket_client.h>

class OracleCloudService : public IService {
private:
    static constexpr size_t WS_TEXT_BUF_MAX = 8192;

    AppState&        state;
    DisplayService*  display_srv = nullptr;
    StorageService*  storage_srv = nullptr;

    WiFiClient       net_client;
    WiFiClientSecure sec_client;
    HTTPClient       http;
    String           base_server_url = "";
    String           sync_endpoint   = "";
    String           api_key         = "";      // чим представляємось зараз
    String           lamp_key        = "";      // власний ключ, якщо сервер уже видав

    esp_websocket_client_handle_t ws_client = nullptr;
    String           ws_url = "";
    String           ws_headers = "";
    std::atomic<bool> ws_connected{false};
    std::atomic<uint32_t> ws_closed_ms{0};      // коли сервер сам закрив з'єднання (0 = не закривав)
    std::atomic<bool> rx_binary_in_progress{false};
    uint32_t         last_ws_send_ms = 0;
    uint32_t         last_sent_looks = 0;       // екран, світло, яскравість з останнього звіту

    // Lock-free SPSC PSRAM staging-буфери для передачі WS-пакетів з prio-5 задачі в Core0Cloud
    // Черга на 4 пакети: команда, що прийшла під час завантаження гіфки, більше не губиться
    static constexpr uint32_t WS_RX_SLOTS = 4;
    char*                 ws_rx_slots = nullptr;
    size_t                ws_rx_len[WS_RX_SLOTS] = {0};
    std::atomic<uint32_t> ws_rx_head{0};        // пише лише задача WebSocket
    std::atomic<uint32_t> ws_rx_tail{0};        // пише лише Core0Cloud
    bool                  ws_rx_dropping = false;


    static void ws_event_handler(void *handler_args, esp_event_base_t base, int32_t event_id, void *event_data) {
        OracleCloudService* self = (OracleCloudService*)handler_args;
        if (!self) return;
        esp_websocket_event_data_t *data = (esp_websocket_event_data_t *)event_data;
        if (self->state.ota_in_progress) return;
        if (event_id == WEBSOCKET_EVENT_CONNECTED) {
            self->state.oracle_online = true;
            self->ws_connected.store(true);
            self->rx_binary_in_progress.store(false);
            self->state.ws_reconnect_cnt++;
        } else if (event_id == WEBSOCKET_EVENT_DISCONNECTED || event_id == WEBSOCKET_EVENT_CLOSED) {
            self->ws_connected.store(false);
            self->rx_binary_in_progress.store(false);
            if (event_id == WEBSOCKET_EVENT_CLOSED) self->ws_closed_ms.store(max<uint32_t>(1, millis()));
        } else if (event_id == WEBSOCKET_EVENT_ERROR) {
            // Залишаємо реконект нативний esp_websocket_client
        } else if (event_id == WEBSOCKET_EVENT_DATA) {
            if (data && data->data_len > 0 && data->data_ptr) {
                self->state.oracle_online = true;
                self->state.last_cloud_sync_ms = millis();
                self->state.cloud_sync_ok_cnt++;
                const bool is_text = (data->op_code == 1) || (data->op_code == 0 && !self->rx_binary_in_progress.load());
                const bool is_bin  = (data->op_code == 2) || (data->op_code == 0 && self->rx_binary_in_progress.load());
                if (is_text && self->ws_rx_slots) {
                    const size_t off = (data->payload_offset >= 0) ? (size_t)data->payload_offset : 0;
                    const size_t dlen = (size_t)data->data_len;
                    const size_t total = (data->payload_len > 0) ? (size_t)data->payload_len : (off + dlen);
                    const uint32_t head = self->ws_rx_head.load(std::memory_order_relaxed);
                    if (off == 0) {
                        const bool full = head - self->ws_rx_tail.load(std::memory_order_acquire) >= WS_RX_SLOTS;
                        self->ws_rx_dropping = full || total >= WS_TEXT_BUF_MAX;
                        if (self->ws_rx_dropping) Serial.printf("[OracleCloud] WS text dropped (%u B, %s)\n", (unsigned)total, full ? "queue full" : "too big");
                    }
                    if (!self->ws_rx_dropping && off + dlen < WS_TEXT_BUF_MAX) {
                        memcpy(self->ws_rx_slots + (head % WS_RX_SLOTS) * WS_TEXT_BUF_MAX + off, data->data_ptr, dlen);
                        if (off + dlen >= total) {
                            self->ws_rx_len[head % WS_RX_SLOTS] = off + dlen;
                            self->ws_rx_head.store(head + 1, std::memory_order_release);
                        }
                    }
                } else if (is_bin && self->display_srv) {
                    const size_t off = (data->payload_offset >= 0) ? (size_t)data->payload_offset : 0;
                    const size_t dlen = (size_t)data->data_len;
                    self->rx_binary_in_progress.store(off + dlen < (size_t)data->payload_len);
                    self->display_srv->songArt().write(off, (const uint8_t*)data->data_ptr, dlen);
                }
            }
        }
    }

    void initWebSocketClient() {
        if (ws_client) {
            esp_websocket_client_stop(ws_client);
            esp_websocket_client_destroy(ws_client);
            ws_client = nullptr;
        }
        if (base_server_url.length() < 8) return;

        String proto = "ws://";
        String host_path = base_server_url;
        if (host_path.startsWith("https://")) {
            proto = "wss://";
            host_path = host_path.substring(8);
        } else if (host_path.startsWith("http://")) {
            host_path = host_path.substring(7);
        }
        while (host_path.endsWith("/")) host_path.remove(host_path.length() - 1);

        // Ключ іде заголовком: адреси з ключем осідають у журналах проксі
        ws_url = proto + host_path + "/ws/box";
        ws_headers = "X-Device-Key: " + api_key + "\r\nX-Lamp-Id: " + DeviceId::chip() + "\r\n";

        esp_websocket_client_config_t ws_cfg = {};
        ws_cfg.uri = ws_url.c_str();
        ws_cfg.headers = ws_headers.c_str();
        ws_cfg.task_prio = 5;
        ws_cfg.task_stack = (proto == "wss://") ? 8192 : 6144;
        ws_cfg.buffer_size = 4096;
        ws_cfg.transport = (proto == "wss://") ? WEBSOCKET_TRANSPORT_OVER_SSL : WEBSOCKET_TRANSPORT_OVER_TCP;
        ws_cfg.pingpong_timeout_sec = 15;
        ws_cfg.ping_interval_sec = 20;
        ws_cfg.keep_alive_enable = true;
        ws_cfg.keep_alive_idle = 5;
        ws_cfg.keep_alive_interval = 5;
        ws_cfg.keep_alive_count = 3;
        if (proto == "wss://") {
            ws_cfg.cert_pem = SMARTLAMP_ROOT_CA_PEM;
        }

        Serial.printf("[OracleCloud] Connecting WS: %s%s/ws/box\n", proto.c_str(), host_path.c_str());  // без ключа у журналі

        ws_client = esp_websocket_client_init(&ws_cfg);
        if (ws_client) {
            esp_websocket_register_events(ws_client, WEBSOCKET_EVENT_ANY, ws_event_handler, (void*)this);
            esp_websocket_client_start(ws_client);
        }
    }

    void refreshConfig() {
        char u_buf[128], k_buf[64];
        state.getOracleConfig(u_buf, sizeof(u_buf), k_buf, sizeof(k_buf));
        String base = String(u_buf);
        base.trim();
        while (base.endsWith("/")) base.remove(base.length() - 1);

        api_key = String(k_buf);
        api_key.trim();
        if (lamp_key.length()) api_key = lamp_key;

        if (base.length() < 10 || base.indexOf("127.0.0.1") != -1 ||
            base.indexOf("localhost") != -1 || base.indexOf("YOUR_ORACLE_IP") != -1) {
            base_server_url = "";
            sync_endpoint   = "";
            return;
        }

        int api_idx = base.indexOf("/api/");
        if (api_idx != -1) {
            base_server_url = base.substring(0, api_idx);
            sync_endpoint   = base;
        } else {
            base_server_url = base;
            sync_endpoint   = base + "/api/v5/box/sync";
        }
    }

    // Ключ лампи бачить лише власний сервер, навіть якщо команда веде на чужу адресу
    bool isOwnUrl(const String& url) const {
        const size_t n = base_server_url.length();
        return n > 0 && url.startsWith(base_server_url) && (url.length() == n || url[n] == '/');
    }

    // Хто ми: ключ і номер чипа
    void introduce(HTTPClient& req) {
        req.addHeader("X-Device-Key", api_key);
        req.addHeader("X-Lamp-Id", DeviceId::chip());
    }

    void adoptLampKey(const String& key) {
        lamp_key = key;
        if (storage_srv) storage_srv->saveLampKey(key);
        refreshConfig();
        state.cmd_reload_cloud_ws = true;
    }

    // Завантажує url і віддає відповідь у read(HTTPClient&), який повертає true, якщо все дійшло
    template <typename Read>
    bool download(const String& url, uint32_t timeout_ms, Read read) {
        HTTPClient req;
        WiFiClient plain;
        WiFiClientSecure tls;
        state.tls_in_flight = true;
        bool ok = openDownload(req, plain, tls, url, timeout_ms);
        if (ok) {
            ok = read(req);
            req.end();
        }
        state.tls_in_flight = false;
        return ok;
    }

    // GET із перевіркою сертифіката. true: сервер відповів 200, тіло можна читати
    bool openDownload(HTTPClient& req, WiFiClient& plain, WiFiClientSecure& tls, const String& url, uint32_t timeout_ms) {
        req.setConnectTimeout(4000);
        req.setTimeout(timeout_ms);
        const bool secure = url.startsWith("https://");
        if (secure) {
            tls.setCACert(SMARTLAMP_ROOT_CA_PEM);
            tls.setNoDelay(true);
        } else {
            plain.setNoDelay(true);
        }
        esp_task_wdt_reset();
        if (!(secure ? req.begin(tls, url) : req.begin(plain, url))) return false;
        if (isOwnUrl(url)) introduce(req);
        const int code = req.GET();
        esp_task_wdt_reset();
        if (code == HTTP_CODE_OK) return true;
        req.end();
        return false;
    }

    // Читає рівно want байтів або здається за limit_ms
    static bool readExactly(HTTPClient& req, uint8_t* dst, size_t want, uint32_t limit_ms) {
        WiFiClient* stream = req.getStreamPtr();
        const uint32_t started = millis();
        size_t have = 0;
        while (have < want && millis() - started < limit_ms) {
            esp_task_wdt_reset();
            const int avail = stream->available();
            if (avail > 0) {
                const int got = stream->read(dst + have, min((size_t)avail, want - have));
                if (got > 0) have += (size_t)got;
            } else if (!req.connected()) {
                break;
            } else {
                vTaskDelay(pdMS_TO_TICKS(1));
            }
        }
        return have == want;
    }

    String normalizeMediaUrl(const String& raw_url) const {
        if (raw_url.length() == 0) return "";
        if (raw_url.startsWith("/")) {
            return base_server_url + raw_url;
        }
        if (raw_url.startsWith("http://") || raw_url.startsWith("https://")) {
            // Залишаємо повні зовнішні URL недоторканими (підтримка окремого OTA_BASE_URL / CDN)
            return raw_url;
        }
        int path_idx = raw_url.indexOf("/api/");
        if (path_idx != -1 && base_server_url.length() > 0) {
            return base_server_url + raw_url.substring(path_idx);
        }
        return raw_url;
    }

    bool downloadRgb565ToCanvas(const String& raw_url) {
        if (!state.psram_anim_buf || !state.wifi_connected) return false;
        constexpr size_t FRAME = Config::FRAME_BYTES_RGB565;
        uint8_t* target_ptr = state.psram_anim_buf + sizeof(MbxHeader);
        state.canvas_loading = true;
        const bool got = download(normalizeMediaUrl(raw_url), 6000, [&](HTTPClient& req) {
            const int len = req.getSize();
            return (len <= 0 || len == (int)FRAME) && readExactly(req, target_ptr, FRAME, 6000);
        });

        if (got) {
            MbxHeader* hdr = (MbxHeader*)state.psram_anim_buf;
            memcpy(hdr->magic, "MBX5", 4);
            hdr->version = 5;
            hdr->num_frames = 1;
            hdr->fps = 1;
            hdr->ambi_r = state.ambi_r;
            hdr->ambi_g = state.ambi_g;
            hdr->ambi_b = state.ambi_b;
            hdr->crc32 = Crc32::calculate(target_ptr, 115200);
            uint32_t now_ms = millis();
            int32_t rem_ms = (state.media_expire_ms > 0) ? (int32_t)(state.media_expire_ms - now_ms) : 0;
            uint32_t dur = (rem_ms > 0) ? (uint32_t)rem_ms : 0;
            if (display_srv) display_srv->resetAnimationFrames();
            state.activateCustomAnimation(1, 1, state.ambi_r, state.ambi_g, state.ambi_b, dur);
            state.screen_mode = SCREEN_LIVING_GIF;
            state.ui_force_dirty = true;
            state.canvas_loading = false;

            if (state.psram_saver_buf) {
                state.saver_loaded = false;                         // поки копіюємо, екран малює з psram_anim_buf
                size_t cpy_len = sizeof(MbxHeader) + 115200;
                memcpy(state.psram_saver_buf, state.psram_anim_buf, cpy_len);
                state.saver_num_frames = 1;
                state.saver_fps        = 1;
                state.saver_crc        = 0;
                state.saver_buf_size   = cpy_len;
                state.saver_loaded     = true;
                if (storage_srv && cpy_len <= 1572864) {
                    storage_srv->saveSaverFile(state.psram_anim_buf, cpy_len);
                    storage_srv->setSaverCrc(0);
                }
            }
            return true;
        }
        state.canvas_loading = false;
        return false;
    }

    bool downloadMbxAnimation(const String& raw_url) {
        if (!state.psram_anim_buf || !state.wifi_connected) return false;
        // Поки файл завантажується, Core 1 не малює з psram_anim_buf: інакше кадри накладалися б
        state.canvas_loading = true;
        size_t total_read = 0;
        download(normalizeMediaUrl(raw_url), 10000, [&](HTTPClient& req) {
            const int len = req.getSize();
            constexpr size_t MAX_LEN = sizeof(MbxHeader) + Config::MBX_MAX_FRAMES * Config::FRAME_BYTES_RGB565;
            if (len < (int)sizeof(MbxHeader) || len > (int)MAX_LEN) return false;
            if (readExactly(req, state.psram_anim_buf, (size_t)len, 45000)) total_read = (size_t)len;
            return total_read > 0;
        });

        if (total_read >= sizeof(MbxHeader)) {
            MbxHeader* hdr = (MbxHeader*)state.psram_anim_buf;
            if (memcmp(hdr->magic, "MBX5", 4) == 0 && hdr->num_frames > 0) {
                // Захист від битих кадрів: перевірка контрольної суми CRC32
                if (hdr->crc32 != 0 && total_read > sizeof(MbxHeader)) {
                    esp_task_wdt_reset();
                    uint32_t calc_crc = Crc32::calculate(state.psram_anim_buf + sizeof(MbxHeader), total_read - sizeof(MbxHeader));
                    esp_task_wdt_reset();
                    if (calc_crc != hdr->crc32) {
                        state.canvas_loading = false;
                        return false;
                    }
                }
                uint32_t now_m = millis();
                uint32_t dur = (state.media_expire_ms > 0 && (int32_t)(state.media_expire_ms - now_m) > 0) ? (state.media_expire_ms - now_m) : 0;
                if (display_srv) display_srv->resetAnimationFrames();
                state.activateCustomAnimation(hdr->num_frames, hdr->fps, hdr->ambi_r, hdr->ambi_g, hdr->ambi_b, dur);
                state.screen_mode = SCREEN_LIVING_GIF;
                state.ui_force_dirty = true;

                // Завжди зберігаємо активну анімацію як заставку для Вікна 2 (SCREEN_LIVING_GIF) у PSRAM
                if (state.psram_saver_buf) {
                    state.saver_loaded = false;
                    uint8_t save_frames = min((uint8_t)hdr->num_frames, (uint8_t)18);
                    size_t cpy_len = sizeof(MbxHeader) + (size_t)save_frames * Config::FRAME_BYTES_RGB565;
                    if (total_read < cpy_len) cpy_len = total_read;
                    memcpy(state.psram_saver_buf, state.psram_anim_buf, cpy_len);

                    MbxHeader* s_hdr = (MbxHeader*)state.psram_saver_buf;
                    s_hdr->num_frames = save_frames;
                    s_hdr->crc32 = Crc32::calculate(state.psram_saver_buf + sizeof(MbxHeader), cpy_len - sizeof(MbxHeader));

                    state.saver_num_frames = save_frames;
                    state.saver_fps        = hdr->fps;
                    state.saver_crc        = s_hdr->crc32;
                    state.saver_buf_size   = cpy_len;

                    // Зберігаємо до 10 кадрів у LittleFS (поки saver_loaded == false, Core 1 буфер не читає!)
                    if (storage_srv) {
                        uint8_t fs_frames = min((uint8_t)save_frames, (uint8_t)10);
                        size_t fs_len = sizeof(MbxHeader) + (size_t)fs_frames * Config::FRAME_BYTES_RGB565;
                        if (cpy_len < fs_len) fs_len = cpy_len;

                        MbxHeader orig_hdr = *s_hdr;
                        s_hdr->num_frames = fs_frames;
                        s_hdr->crc32 = Crc32::calculate(state.psram_saver_buf + sizeof(MbxHeader), fs_len - sizeof(MbxHeader));

                        storage_srv->saveSaverFile(state.psram_saver_buf, fs_len);
                        storage_srv->setSaverCrc(s_hdr->crc32);

                        *s_hdr = orig_hdr;
                    }
                    state.saver_loaded = true;
                }
                state.canvas_loading = false;
                return true;
            }
        }
        state.canvas_loading = false;
        return false;
    }

    // Усе про пісню приходить одним пакетом через уже відкритий WebSocket. Окреме з'єднання (секунди на TLS
    // і десятки кілобайтів пам'яті) лишається про запас
    void loadSongArt() {
        constexpr uint32_t WS_SILENCE_MS = 7000;                    // сервер малює нову обкладинку до 6 с
        if (!display_srv) return;
        SongArt& art = display_srv->songArt();
        art.finish();
        char want[sizeof(state.song_art_wanted)];
        portENTER_CRITICAL(&state.mux);
        memcpy(want, state.song_art_wanted, sizeof(want));
        portEXIT_CRITICAL(&state.mux);
        if (!want[0] || state.audio_playing || base_server_url.length() == 0 || art.readyFor(want)) return;

        const bool ws_up = ws_client && ws_connected.load() && esp_websocket_client_is_connected(ws_client);
        if (ws_up) {
            if (art.isLoading(want)) {
                if (millis() - art.touched() < WS_SILENCE_MS) return;
            } else if (art.begin(want, true)) {
                char ask[80];
                const int n = snprintf(ask, sizeof(ask), "{\"type\":\"get_art\",\"t\":\"%s\"}", want);
                if (esp_websocket_client_send_text(ws_client, ask, n, pdMS_TO_TICKS(500)) > 0) return;
            }
        }
        if (!art.begin(want, false)) return;
        const bool got = download(base_server_url + "/api/v5/spotify/art.bin?t=" + want, 8000, [&](HTTPClient& req) {
            return req.getSize() == (int)SongArt::WIRE && readExactly(req, art.buffer(), SongArt::WIRE, 8000);
        }) && art.received();
        if (got) {
            art.finish();
        } else {
            art.cancel();
            state.markSongArtMissing(want, millis());
        }
    }

    void flushOfflineTelemetry() {
        if (!state.wifi_connected) return;

        AppState::OfflineSample samples[24];
        uint8_t to_send = state.copyOfflineSamples(samples, 24);
        if (to_send == 0) return;

        uint32_t now_ms = millis();
        String json = "{\"type\":\"batch_telemetry\",\"points\":[";
        for (int i = 0; i < to_send; i++) {
            uint32_t age_sec = (now_ms >= samples[i].sample_millis)
                               ? (now_ms - samples[i].sample_millis) / 1000UL
                               : 0;
            if (i > 0) json += ",";
            char pt[112];
            snprintf(pt, sizeof(pt), "{\"age_sec\":%u,\"t\":%.1f,\"h\":%.0f,\"p\":%.1f,\"l\":%u,\"m\":%u}",
                     (unsigned)age_sec, samples[i].temp, samples[i].hum,
                     samples[i].pres, (unsigned)samples[i].light, (unsigned)samples[i].mode);
            json += pt;
        }
        json += "]}";

        // ⚡️ Пріоритет: миттєва передача через відкритий WebSocket без накладних витрат TLS
        if (ws_connected && ws_client && esp_websocket_client_is_connected(ws_client)) {
            int sent = esp_websocket_client_send_text(ws_client, json.c_str(), json.length(), pdMS_TO_TICKS(400));
            if (sent > 0) {
                state.dropOfflineSamples(to_send);
                return;
            }
        }

        // Аварійний фолбек на HTTPClient, якщо WS тимчасово недоступний
        if (base_server_url.length() == 0) return;
        String b_url = base_server_url + "/api/v5/box/batch-telemetry";

        HTTPClient b_http;
        WiFiClient b_client;
        WiFiClientSecure b_sec;
        b_http.setConnectTimeout(3000);
        b_http.setTimeout(7000);

        bool begun = b_url.startsWith("https://")
                     ? (b_sec.setCACert(SMARTLAMP_ROOT_CA_PEM), b_http.begin(b_sec, b_url))
                     : b_http.begin(b_client, b_url);
        if (!begun) return;

        b_http.addHeader("Content-Type", "application/json");
        introduce(b_http);

        int code = b_http.POST((uint8_t*)json.c_str(), json.length());
        if (code == 200) {
            state.dropOfflineSamples(to_send);
        }
        b_http.end();
    }

    // Після збою у флеші лишається знімок усіх задач. Віддаємо його своєму серверу, щоб причину можна було знайти,
    // і стираємо, коли той прийняв. Три спроби на запуск, з паузою у дві хвилини
    uint8_t  crash_tries = 0;
    uint32_t crash_next_ms = 30000;
    void sendCrashDump() {
        if (crash_tries >= 3 || millis() < crash_next_ms || !state.oracle_online || state.audio_playing || state.ota_in_progress ||
            state.song_art_wanted[0] || base_server_url.length() < 8) return;
        size_t addr = 0, size = 0;
        if (esp_core_dump_image_get(&addr, &size) != ESP_OK || size == 0 || size > 0x10000) { crash_tries = 3; return; }
        ++crash_tries;
        crash_next_ms = millis() + 120000;
        uint8_t* dump = (uint8_t*)ps_malloc(size);
        if (!dump) return;
        esp_task_wdt_reset();
        if (esp_flash_read(esp_flash_default_chip, dump, addr, size) == ESP_OK) {
            const String url = base_server_url + "/api/v5/box/crash?fw=" + Config::FW_VERSION;
            WiFiClient plain;
            WiFiClientSecure tls;
            HTTPClient req;
            req.setConnectTimeout(4000);
            req.setTimeout(8000);
            tls.setCACert(SMARTLAMP_ROOT_CA_PEM);
            if (url.startsWith("https://") ? req.begin(tls, url) : req.begin(plain, url)) {
                req.addHeader("Content-Type", "application/octet-stream");
                introduce(req);
                if (req.POST(dump, size) == 200) {
                    esp_core_dump_image_erase();
                    crash_tries = 3;
                }
                req.end();
            }
        }
        esp_task_wdt_reset();
        free(dump);
    }

    void processServerResponse(const String& json_str) {
        processServerResponse(json_str.c_str(), json_str.length());
    }

    void processServerResponse(const char* json_buf, size_t buf_len) {
        if (!json_buf || buf_len < 2) return;
        JsonDocument doc;
        DeserializationError err = deserializeJson(doc, json_buf, buf_len);
        if (err) return;

        const char* new_key = doc["lamp_key"] | "";
        if (strlen(new_key) == 48 && lamp_key != new_key) adoptLampKey(new_key);
        if (strcmp(doc["type"] | "", "lamp_key") == 0) return;

        state.oracle_manages_bot  = doc["bot_managed"] | false;
        state.has_more_cloud_cmds = doc["has_more"] | false;

        // Миттєва синхронізація часу з сервера (< 0.5 с без очікування NTP)
        if (doc["ts"].is<uint32_t>()) {
            uint32_t srv_ts = doc["ts"].as<uint32_t>();
            time_t now_loc = time(nullptr);
            if (srv_ts > 1700000000UL && (now_loc < 1700000000UL || abs((long)(srv_ts - now_loc)) > 3)) {
                struct timeval tv = { .tv_sec = (time_t)srv_ts, .tv_usec = 0 };
                settimeofday(&tv, NULL);
                state.time_synced = true;
            }
        }

        // Майстер налаштування Onboarding (su бітмаска)
        if (doc["su"].is<uint8_t>()) {
            state.setup_bitmask = doc["su"].as<uint8_t>();
        }

        // Чий код показувати на екрані прив'язки. Порожньо: на цьому сервері бота немає
        if (doc["bot"].is<const char*>()) {
            strlcpy(state.bot_name, doc["bot"] | "", sizeof(state.bot_name));
        }

        // Статус підключення Spotify від сервера (для майстра Onboarding та плеєра)
        if (doc["sp_linked"].is<bool>()) {
            bool sp = doc["sp_linked"].as<bool>();
            if (sp != state.sp_linked) {
                state.sp_linked = sp;
                state.markSettingsDirty();
            }
        }

        if (doc["sp_view"].is<int>()) {
            const uint8_t view = (uint8_t)constrain(doc["sp_view"].as<int>(), 0, 1);
            if (view != state.spotify_view) {
                state.spotify_view = view;
                state.ui_force_dirty = true;
                state.markSettingsDirty();
            }
        }

        if (doc["night_dim"].is<bool>() && doc["night_dim"].as<bool>() != state.night_dim) {
            state.night_dim = doc["night_dim"].as<bool>();
            state.markSettingsDirty();
        }

        if (doc["cl_bg"].is<int>()) {
            uint8_t cl_s = (uint8_t)constrain(doc["cl_bg"].as<int>(), 0, 1);
            if (cl_s != state.climate_bg_style) {
                state.climate_bg_style = cl_s;
                state.ui_force_dirty = true;
                state.markSettingsDirty();
            }
        }

        // Обробка тихих годин та режиму DND
        if (doc["quiet_hours"].is<bool>()) {
            bool qh = doc["quiet_hours"].as<bool>();
            if (qh != state.quiet_hours_active) {
                state.setQuietHours(qh);
            }
        }

        if (doc["dnd"].is<bool>()) {
            bool dnd = doc["dnd"].as<bool>();
            state.dnd_mode = dnd;
        }

        // Обробка найближчої події Google Календаря (Zero-Knowledge Smart Hub)
        if (doc["out_t"].is<float>()) {
            const float out_t = doc["out_t"].as<float>();
            if (out_t != state.outdoor_temp) {
                state.outdoor_temp = out_t;
                state.ui_force_dirty = true;
            }
        }

        if (doc["out_w"].is<const char*>()) {
            const char* raw_w = doc["out_w"].as<const char*>();
            if (raw_w && raw_w[0] != '\0') {
                char dec_w[sizeof(state.outdoor_desc)];
                TgJsonUtils::decodeJsonString(raw_w, dec_w, sizeof(dec_w));
                if (strcmp(state.outdoor_desc, dec_w) != 0) {
                    strlcpy(state.outdoor_desc, dec_w, sizeof(state.outdoor_desc));
                    state.ui_force_dirty = true;
                }
            }
        }

        if (doc["cal_event"].is<JsonObject>()) {
            JsonObject cal = doc["cal_event"];
            const char* summary = cal["summary"] | "";
            const char* time_str = cal["time"] | (cal["start"] | "");
            bool is_soon = cal["is_soon"] | false;
            char s_dec[192];
            TgJsonUtils::decodeJsonString(summary, s_dec, sizeof(s_dec));
            const bool became_soon = state.setCalendarEvent(s_dec, time_str, is_soon);
            if (became_soon && !state.dnd_mode && state.light_mode != MODE_LIGHT_OFF) {
                state.triggerLedNotification(NOTIFY_AMBILIGHT);
            }
        } else if (doc["cal_event"].is<nullptr_t>()) {
            state.clearCalendarEvent();
        }

        // Обкладинки цієї пісні сервер не має: показуємо її без обкладинки, а не чекаємо
        if (doc["no_art"].is<const char*>()) {
            const char* id = doc["no_art"];
            if (display_srv && display_srv->songArt().isLoading(id)) display_srv->songArt().cancel();
            state.markSongArtMissing(id, millis());
        }

        // Обробка Spotify стану від сервера (весь парсинг/санітизація ПОЗА критичною секцією, spinlock < 2 мкс!)
        if (doc["spotify"].is<JsonObject>()) {
            JsonObject sp = doc["spotify"];

            bool has_playing = sp["playing"].is<bool>();
            bool new_playing = has_playing ? sp["playing"].as<bool>() : false;
            const char* tr_id = sp["track_id"] | "";

            auto clean = [](const char* raw, char* out, size_t size) {
                if (!raw[0]) return false;
                char raw_dec[256];
                TgJsonUtils::decodeJsonString(raw, raw_dec, sizeof(raw_dec));
                TextSanitizer::sanitize(raw_dec, out, size);
                return true;
            };
            char clean_title[sizeof(state.spotify.title)] = "";
            char clean_artist[sizeof(state.spotify.artist)] = "";
            const bool has_title  = clean(sp["title"] | "", clean_title, sizeof(clean_title));
            const bool has_artist = clean(sp["artist"] | "", clean_artist, sizeof(clean_artist));

            // Наступна в черзі: її обкладинку завантажимо, поки грає ця
            static SpotifyTrackInfo next;
            next = SpotifyTrackInfo();
            if (sp["next"].is<JsonObject>()) {
                JsonObject nx = sp["next"];
                clean(nx["title"] | "", next.title, sizeof(next.title));
                clean(nx["artist"] | "", next.artist, sizeof(next.artist));
                next.duration_ms = nx["duration_ms"] | 0UL;
                strlcpy(next.track_id, nx["track_id"] | "", sizeof(next.track_id));
            }

            bool has_mono = sp["is_mono"].is<bool>();
            bool new_mono = has_mono ? sp["is_mono"].as<bool>() : false;
            bool has_prog = sp["progress_ms"].is<uint32_t>();
            uint32_t srv_prog = has_prog ? sp["progress_ms"].as<uint32_t>() : 0;
            bool has_dur = sp["duration_ms"].is<uint32_t>();
            uint32_t srv_dur = has_dur ? sp["duration_ms"].as<uint32_t>() : 0;
            bool has_bpm = sp["bpm"].is<uint16_t>();
            uint16_t srv_bpm = has_bpm ? sp["bpm"].as<uint16_t>() : 0;
            bool has_energy = sp["energy"].is<uint8_t>();
            uint8_t srv_energy = has_energy ? sp["energy"].as<uint8_t>() : 0;

            uint8_t rgb1[3] = {0}, rgb2[3] = {0}, rgb3[3] = {0};
            auto parseTriad = [&](const char* key, uint8_t out[3]) -> bool {
                if (!sp[key].is<JsonArray>()) return false;
                JsonArray arr = sp[key];
                if (arr.size() < 3) return false;
                out[0] = arr[0].as<uint8_t>();
                out[1] = arr[1].as<uint8_t>();
                out[2] = arr[2].as<uint8_t>();
                return true;
            };
            bool has_rgb1 = parseTriad("ambi_rgb",  rgb1);
            bool has_rgb2 = parseTriad("ambi2_rgb", rgb2);
            bool has_rgb3 = parseTriad("ambi3_rgb", rgb3);

            uint32_t now_ms = millis();

            portENTER_CRITICAL(&state.mux);
            // Новини про нову пісню збираємо осторонь: на екран вона вийде цілою, разом з обкладинкою (SongSwitch)
            SpotifyTrackInfo* s = SongSwitch::target(state, tr_id, now_ms);
            if (s) {
                if (has_playing && !s->isPlayPauseOptimistic(now_ms) && new_playing != s->playing) {
                    s->playing = new_playing;
                    s->last_sync_millis = now_ms;
                }
                // «Далі» натиснули, а пісня й за три секунди та сама: перемикання не вийшло
                if (s->isSwitchingOptimistic(now_ms) && s->optimistic_until_ms - now_ms < 3000) s->optimistic_until_ms = 0;
                if (has_title)  strlcpy(s->title, clean_title, sizeof(s->title));
                if (has_artist) strlcpy(s->artist, clean_artist, sizeof(s->artist));
                if (has_mono) s->is_mono = new_mono;
                if (has_prog) {
                    uint32_t elapsed = (s->last_sync_millis > 0) ? (uint32_t)(now_ms - s->last_sync_millis) : 0;
                    uint32_t local_prog = s->playing ? (s->last_server_progress_ms + elapsed) : s->last_server_progress_ms;
                    int32_t diff = (int32_t)srv_prog - (int32_t)local_prog;
                    if (abs(diff) < 350 && s->playing && s->last_sync_millis > 0) {
                        s->progress_ms = (uint32_t)((int32_t)local_prog + (diff / 4));
                    } else {
                        s->progress_ms = srv_prog;
                    }
                    s->last_server_progress_ms = s->progress_ms;
                    s->last_sync_millis = now_ms;
                }
                if (has_dur) s->duration_ms = srv_dur;
                if (has_bpm) s->bpm = srv_bpm;
                if (has_energy) s->energy = srv_energy;
                const bool on_screen = s == &state.spotify;
                if (has_rgb1) {
                    s->ambi_r = rgb1[0]; s->ambi_g = rgb1[1]; s->ambi_b = rgb1[2];
                    if (on_screen) { state.ambi_r = rgb1[0]; state.ambi_g = rgb1[1]; state.ambi_b = rgb1[2]; }
                }
                if (has_rgb2) {
                    s->ambi2_r = rgb2[0]; s->ambi2_g = rgb2[1]; s->ambi2_b = rgb2[2];
                    if (on_screen) { state.ambi2_r = rgb2[0]; state.ambi2_g = rgb2[1]; state.ambi2_b = rgb2[2]; }
                }
                if (has_rgb3) {
                    s->ambi3_r = rgb3[0]; s->ambi3_g = rgb3[1]; s->ambi3_b = rgb3[2];
                    if (on_screen) { state.ambi3_r = rgb3[0]; state.ambi3_g = rgb3[1]; state.ambi3_b = rgb3[2]; }
                }
                s->last_sync_ms = now_ms;
                state.song_next = next;
            }
            portEXIT_CRITICAL(&state.mux);
            state.ui_force_dirty = true;                             // на паузі екран сам перемальовується лише раз на секунду

        }

        if (!doc["has_cmd"].as<bool>()) return;
        state.registerNetActivity();

        // 1. Команди світла та яскравості
        if (doc["set_mode"].is<int>()) {
            CommandRouter::setLightMode(state, doc["set_mode"].as<uint8_t>());
        }

        // 1.1 Топологія стрічки та LED Calibrator
        if (doc["led_cal_px"].is<int>()) {
            int16_t px = doc["led_cal_px"].as<int16_t>();
            state.triggerCalibratePixel(px, 4000);
            char sub[32];
            snprintf(sub, sizeof(sub), "Світлодіод #%d", px);
            state.showHudToast("Калібрування стрічки", sub, 1800);
        }

        if (doc["led_count"].is<int>() || doc["led_offset"].is<int>() || doc["led_reverse"].is<bool>() || doc["led_max_ma"].is<int>() ||
            doc["bottom_count"].is<int>() || doc["back_count"].is<int>() || doc["front_offset"].is<int>() || doc["reversed"].is<bool>() ||
            (doc["cmd"].is<const char*>() && strcmp(doc["cmd"].as<const char*>(), "set_led_topology") == 0)) {
            if (doc["bottom_count"].is<int>()) state.led_layout.bottom_count = (uint16_t)constrain(doc["bottom_count"].as<int>(), 1, Config::MAX_LED_COUNT);
            if (doc["back_count"].is<int>())   state.led_layout.back_count   = (uint16_t)constrain(doc["back_count"].as<int>(), 0, Config::MAX_LED_COUNT);
            if (state.led_layout.bottom_count + state.led_layout.back_count > Config::MAX_LED_COUNT) {
                state.led_layout.back_count = Config::MAX_LED_COUNT - state.led_layout.bottom_count;
            }
            if (doc["front_offset"].is<int>()) state.led_layout.bottom_offset = (uint8_t)constrain(doc["front_offset"].as<int>(), 0, 89);
            if (doc["led_offset"].is<int>())   state.led_layout.bottom_offset = (uint8_t)constrain(doc["led_offset"].as<int>(), 0, 89);
            if (doc["reversed"].is<bool>())    state.led_layout.reversed = doc["reversed"].as<bool>();
            if (doc["led_reverse"].is<bool>()) state.led_layout.reversed = doc["led_reverse"].as<bool>();
            if (doc["led_max_ma"].is<int>())   state.led_layout.max_current_ma_div10 = (uint8_t)constrain(doc["led_max_ma"].as<int>() / 10, 50, 250);
            if (doc["max_ma"].is<int>())       state.led_layout.max_current_ma_div10 = (uint8_t)constrain(doc["max_ma"].as<int>() / 10, 50, 250);
            if (doc["led_count"].is<int>() && !doc["bottom_count"].is<int>()) {
                uint16_t c_val = (uint16_t)doc["led_count"].as<int>();
                if (c_val > 24) { state.led_layout.bottom_count = c_val - 24; state.led_layout.back_count = 24; }
                else { state.led_layout.bottom_count = c_val; state.led_layout.back_count = 0; }
            }
            state.led_layout.syncLegacy();
            state.led_layout_dirty = true;
            state.showHudToast("Стрічка", "Розкладку оновлено", 1800);
        }

        if (doc["screen_angle"].is<int>()) {
            CommandRouter::setScreenAngle(state, doc["screen_angle"].as<int16_t>());
        }
        if (doc["music_fps"].is<int>()) {
            state.music_fps = AppState::musicFps(doc["music_fps"].as<int>());
            state.markSettingsDirty();
        }

        bool climate_calib_changed = false;
        if (doc["t_off"].is<float>() || doc["temp_offset"].is<float>()) {
            state.temp_offset = doc["t_off"].is<float>() ? doc["t_off"].as<float>() : doc["temp_offset"].as<float>();
            climate_calib_changed = true;
        }
        if (doc["h_off"].is<float>() || doc["hum_offset"].is<float>()) {
            state.humidity_offset = doc["h_off"].is<float>() ? doc["h_off"].as<float>() : doc["hum_offset"].as<float>();
            climate_calib_changed = true;
        }
        if (doc["p_off"].is<float>() || doc["pres_offset"].is<float>()) {
            state.pressure_offset = doc["p_off"].is<float>() ? doc["p_off"].as<float>() : doc["pres_offset"].as<float>();
            climate_calib_changed = true;
        }
        if (climate_calib_changed) {
            state.climate_offsets_dirty = true;
            state.ui_force_dirty = true;
            char cal_toast[64];
            snprintf(cal_toast, sizeof(cal_toast), "%+.1f°, %+.0f%%, %+.0f мм", state.temp_offset, state.humidity_offset, state.pressure_offset);
            state.showHudToast("Поправки датчиків", cal_toast, 2000);
        }

        if (doc["set_screen"].is<int>()) {
            uint8_t sc = (uint8_t)constrain(doc["set_screen"].as<int>(), 0, SCREEN_COUNT - 1);
            state.screen_mode = sc;
            state.last_screen_switch_ms = millis();
            state.ui_force_dirty = true;
            state.markSettingsDirty();
        }

        // Явна яскравість у відсотках (1..100%) — без конфлікту 1..3% із пресетами!
        if (doc["brt_pct"].is<int>()) {
            int val = doc["brt_pct"].as<int>();
            CommandRouter::setBrightnessPercent(state, (uint8_t)constrain(val, 1, 100));
        } else if (doc["brt_preset"].is<int>()) {
            int idx = doc["brt_preset"].as<int>();
            CommandRouter::setBrightnessPreset(state, false, (uint8_t)constrain(idx, 0, 3));
        } else if (!doc["set_brt"].isNull()) {
            if (doc["set_brt"].is<const char*>()) {
                const char* b_str = doc["set_brt"].as<const char*>();
                if (strcmp(b_str, "auto") == 0) {
                    CommandRouter::setBrightnessPreset(state, true);
                } else {
                    int val = atoi(b_str);
                    if (val > 3) {
                        CommandRouter::setBrightnessPercent(state, (uint8_t)constrain(val, 1, 100));
                    } else {
                        CommandRouter::setBrightnessPreset(state, false, (uint8_t)val);
                    }
                }
            } else if (doc["set_brt"].is<int>()) {
                int val = doc["set_brt"].as<int>();
                if (val > 3) {
                    CommandRouter::setBrightnessPercent(state, (uint8_t)constrain(val, 1, 100));
                } else {
                    CommandRouter::setBrightnessPreset(state, false, (uint8_t)val);
                }
            }
        }

        if (doc["speed"].is<int>()) {
            CommandRouter::setAnimSpeed(state, (uint8_t)constrain(doc["speed"].as<int>(), 1, 100));
        }

        if (doc["custom_r"].is<int>() || doc["custom_g"].is<int>() || doc["custom_b"].is<int>() || doc["custom_w"].is<int>()) {
            uint8_t cr = doc["custom_r"].is<int>() ? (uint8_t)doc["custom_r"].as<int>() : state.custom_r;
            uint8_t cg = doc["custom_g"].is<int>() ? (uint8_t)doc["custom_g"].as<int>() : state.custom_g;
            uint8_t cb = doc["custom_b"].is<int>() ? (uint8_t)doc["custom_b"].as<int>() : state.custom_b;
            uint8_t cw = doc["custom_w"].is<int>() ? (uint8_t)doc["custom_w"].as<int>() : state.custom_w;
            CommandRouter::setCustomRgbw(state, cr, cg, cb, cw);
        }

        if (doc["volume"].is<int>()) {
            CommandRouter::setVolume(state, (uint8_t)constrain(doc["volume"].as<int>(), 0, 21));
        }

        if (doc["muted"].is<bool>()) {
            CommandRouter::setMute(state, doc["muted"].as<bool>());
        }

        if (doc["touch_beep"].is<bool>()) {
            CommandRouter::setTouchBeep(state, doc["touch_beep"].as<bool>());
        }

        if (doc["touch_profile"].is<int>()) {
            state.setTouchClickProfile((uint8_t)constrain(doc["touch_profile"].as<int>(), 0, 2));
        }

        // 3. Команди керування показом медіа
        if (doc["stop_media"].as<bool>()) {
            CommandRouter::stopActiveMedia(state);
        }

        if (doc["clear_saver"].as<bool>()) {
            state.saver_loaded = false;
            state.saver_num_frames = 0;
            state.saver_crc = 0;
            if (storage_srv) storage_srv->clearScreensaver();
            state.ui_force_dirty = true;
            state.showHudToast("Заставка", "Класичний годинник", 1800);
        }

        // 4. Святкове привітання з днем народження
        if (doc["birthday_celebrate"].as<bool>()) {
            strlcpy(state.birthday_name, doc["name"] | "", sizeof(state.birthday_name));
            state.triggerBirthdayCelebration(20000);
            state.trig_birthday_fanfare = true;
            state.light_mode = MODE_SUNSET_VIBE;
        }

        // 5. Таймер: скільки хвилин відлічити; 0 зупиняє
        if (doc["timer_min"].is<int>()) {
            const int minutes = doc["timer_min"].as<int>();
            if (minutes > 0) {
                state.timerStart((uint8_t)min(minutes, (int)AppState::TIMER_MAX_MIN));
                state.screen_mode = SCREEN_TIMER;
            } else {
                state.timerStop();
                if (state.screen_mode == SCREEN_TIMER) state.screen_mode = SCREEN_CLIMATE;
            }
        }

        // 6. Системні команди + віддалена міграція сервера (Zero-Brick 2027)
        if (doc["sys_cmd"].is<const char*>()) {
            const char* sys_cmd = doc["sys_cmd"] | "";
            if (strcmp(sys_cmd, "reboot") == 0) state.cmd_reboot = true;
            else if (strcmp(sys_cmd, "rollback") == 0) state.cmd_rollback = true;
            else if (strcmp(sys_cmd, "factory_reset") == 0) state.cmd_factory_reset = true;
            else if (strcmp(sys_cmd, "start_ap") == 0) state.cmd_start_ap = true;
            else if (strcmp(sys_cmd, "clear_cache") == 0) {
                state.cmd_clear_cache = true;
                state.saver_loaded = false;
                state.saver_num_frames = 0;
                state.saver_crc = 0;
                if (storage_srv) storage_srv->clearScreensaver();
            }
        }

        if (doc["set_oracle_url"].is<const char*>()) {
            String new_url = String(doc["set_oracle_url"].as<const char*>());
            new_url.trim();
            if ((new_url.startsWith("https://") || new_url.startsWith("http://")) && new_url.length() >= 12 && new_url.length() < 126) {
                String new_key = doc["set_oracle_key"].is<const char*>() ? String(doc["set_oracle_key"].as<const char*>()) : String("");
                new_key.trim();
                if (storage_srv) {
                    storage_srv->saveOracleConfig(state, new_url, new_key);
                } else {
                    state.setOracleConfig(new_url.c_str(), new_key.length() ? new_key.c_str() : api_key.c_str());
                    state.cloud_config_dirty = true;
                    state.cmd_reload_cloud_ws = true;
                }
                state.showHudToast("Сервер оновлено", "Перепідключаюся…", 2000);
            }
        }

        if (doc["media_timer"].is<uint32_t>()) {
            CommandRouter::setMediaTimer(state, doc["media_timer"].as<uint16_t>());
        }

        if (!doc["sleep"].isNull()) {
            uint16_t slp = 0;
            if (doc["sleep"].is<uint16_t>()) {
                slp = doc["sleep"].as<uint16_t>();
            } else if (doc["sleep"].is<const char*>()) {
                slp = (uint16_t)atoi(doc["sleep"].as<const char*>());
            } else if (doc["sleep"].is<int>()) {
                slp = (uint16_t)max(0, doc["sleep"].as<int>());
            }
            CommandRouter::setSleepTimer(state, slp);
        }

        if (doc["msg"].is<const char*>()) {
            const char* raw_msg = doc["msg"] | "";
            if (raw_msg && raw_msg[0] != '\0') {
                const char* raw_sender = doc["sender"] | "Oracle AI";
                char s_utf8[48], m_utf8[640];
                TgJsonUtils::decodeJsonString(raw_sender, s_utf8, sizeof(s_utf8));
                TgJsonUtils::decodeJsonString(raw_msg, m_utf8, sizeof(m_utf8));
                CommandRouter::pushMessage(state, s_utf8, m_utf8);
                if (!doc["silent"].as<bool>()) {
                    state.trig_notify_bell = true;
                }
            }
        }

        if (doc["play_url"].is<const char*>()) {
            String play_url = normalizeMediaUrl(doc["play_url"].as<const char*>());
            if (play_url.length() > 8) state.setPendingAudioUrl(play_url.c_str());
            if (play_url.indexOf("alarm.mp3") != -1 || doc["alarm_active"].as<bool>()) {
                state.alarm_active = true;
                state.alarm_dismissed = false;
                state.alarm_active_until_ms = millis() + 1200000UL;
            }
        }

        bool is_saver = doc["set_saver"] | false;
        if (doc["media_url"].is<const char*>()) {
            String media_url = normalizeMediaUrl(doc["media_url"].as<const char*>());
            const char* media_name = doc["media_name"] | "";
            const char* media_crc = doc["media_crc"] | "";
            if (media_url.length() > 8) {
                state.setPendingMedia(media_url.c_str(), media_name, media_crc, is_saver);
            }
        } else if (doc["img_url"].is<const char*>()) {
            String img_url = normalizeMediaUrl(doc["img_url"].as<const char*>());
            if (img_url.length() > 8) state.setPendingMedia(img_url.c_str());
        }

        if (doc["ota_url"].is<const char*>()) {
            String ota_url = normalizeMediaUrl(doc["ota_url"].as<const char*>());
            const char* ota_sha = doc["ota_sha256"] | "";
            if (ota_url.length() > 10) state.setPendingOtaUrl(ota_url.c_str(), ota_sha);
        }
    }

public:
    OracleCloudService(AppState& st) : state(st) {}

    const char* getName() const override { return "OracleCloud"; }

    void setDisplayService(DisplayService* ds) {
        display_srv = ds;
    }

    void setStorageService(StorageService* ss) {
        storage_srv = ss;
    }

    bool isEnabled() const override {
        char u_buf[128];
        state.getOracleConfig(u_buf, sizeof(u_buf), nullptr, 0);
        if (strlen(u_buf) < 10) return false;
        if (strstr(u_buf, "127.0.0.1") != nullptr ||
            strstr(u_buf, "localhost") != nullptr ||
            strstr(u_buf, "YOUR_ORACLE_IP") != nullptr) {
            return false;
        }
        return true;
    }

    uint32_t getIntervalMs() const override {
        if (ws_rx_head.load() != ws_rx_tail.load() || state.song_art_wanted[0] != '\0' ||
            state.cmd_spotify_action != 0 || state.cmd_send_tg_ack || state.alarm_dismissed ||
            state.hasPendingMedia() || state.hasPendingOta()) {
            return 25;
        }
        if (state.has_more_cloud_cmds) return 120;
        return Config::ORACLE_SYNC_MS;
    }

    void init() override {
        if (!ws_rx_slots) {
            ws_rx_slots = (char*)ps_malloc(WS_RX_SLOTS * WS_TEXT_BUF_MAX);
        }
        if (storage_srv) lamp_key = storage_srv->lampKey();
        refreshConfig();
        net_client.setNoDelay(true);
        sec_client.setCACert(SMARTLAMP_ROOT_CA_PEM);
        sec_client.setNoDelay(true);
        http.setConnectTimeout(2500);
        http.setTimeout(9000);
        http.setReuse(true);
    }

    void update() override {
        if (!state.wifi_connected || state.ap_mode_active || state.ota_in_progress) return;

        // 0. Lock-free SPSC обробка вхідних WS-повідомлень виключно на потоці Core0Cloud (zero UAF / zero stack bloat)
        for (uint32_t tail = ws_rx_tail.load(std::memory_order_relaxed); tail != ws_rx_head.load(std::memory_order_acquire); ) {
            const uint32_t slot = tail % WS_RX_SLOTS;
            processServerResponse(ws_rx_slots + slot * WS_TEXT_BUF_MAX, ws_rx_len[slot]);
            ws_rx_tail.store(++tail, std::memory_order_release);
        }

        // Хмарне OTA-оновлення (з Idempotent SHA256 + Failed-SHA Anti-Loop + Probation Guard)
        if (!BootSafetyGuard::isProbationActive()) {
            char ota_url_buf[256];
            char ota_sha_buf[65];
            if (state.popPendingOtaUrl(ota_url_buf, sizeof(ota_url_buf), ota_sha_buf, sizeof(ota_sha_buf))) {
                if (ota_sha_buf[0] != '\0' && state.last_ota_sha256[0] != '\0' &&
                    strcasecmp(ota_sha_buf, state.last_ota_sha256) == 0) {
                    Serial.printf("[OracleCloud] ✅ OTA %s вже встановлено — пропускаємо.\n", ota_sha_buf);
                } else if (ota_sha_buf[0] != '\0' && BootSafetyGuard::isFailedOtaSha(ota_sha_buf)) {
                    Serial.printf("[OracleCloud] 🛡️ OTA %s раніше викликала відкат — заблоковано (Anti-Loop).\n", ota_sha_buf);
                } else {
                    if (ws_client) {
                        esp_websocket_client_stop(ws_client);
                        ws_connected.store(false);
                    }
                    String err = "";
                    const bool ok = CloudOtaService::flashFromUrl(state, ota_url_buf, err, ota_sha_buf, isOwnUrl(ota_url_buf) ? api_key.c_str() : nullptr);
                    strncpy(state.ota_error, err.c_str(), sizeof(state.ota_error) - 1);
                    if (ok) {
                        if (ota_sha_buf[0] != '\0') {
                            BootSafetyGuard::setPendingOtaSha(ota_sha_buf);
                        }
                        vTaskDelay(pdMS_TO_TICKS(500));
                        ESP.restart();
                    } else {
                        Serial.printf("[OracleCloud] ❌ OTA Failed: %s\n", err.c_str());
                        state.showHudToast("Оновлення не встановлено", err.c_str(), 6000);
                        ws_closed_ms.store(0);
                        initWebSocketClient();                       // зупинений клієнт сам не піднімається
                    }
                }
            }
        }

        refreshConfig();
        if (sync_endpoint.length() == 0) return;

        // Завантаження мультикадрового .mbx або статичного кадру
        char med_url[256], med_name[32], med_crc[16];
        bool is_sav = false;
        if (state.popPendingMedia(med_url, sizeof(med_url), med_name, sizeof(med_name), med_crc, sizeof(med_crc), is_sav)) {
            if (String(med_url).indexOf(".mbx") != -1) {
                downloadMbxAnimation(String(med_url));
            } else {
                downloadRgb565ToCanvas(String(med_url));
            }
        }

        loadSongArt();
        sendCrashDump();

        // Захист від навантаження каналу під час I2S аудіо
        if (state.audio_playing && !state.cmd_send_tg_ack && !state.has_more_cloud_cmds) {
            return;
        }

        bool has_urgent_events = (state.cmd_spotify_action != 0 || state.cmd_send_tg_ack || state.alarm_dismissed || state.has_more_cloud_cmds || state.spotify.isSwitchingOptimistic(millis()) || state.spotify.isPlayPauseOptimistic(millis()));
        uint32_t min_interval_ms = 4500;
        if (state.screen_mode == SCREEN_SMART_HUB) {
            min_interval_ms = 3000;
        }
        if (state.isCalm(millis())) min_interval_ms = 10000;         // команди сервера приходять одразу й без цього
        if (state.spotify.isSwitchingOptimistic(millis()) || state.spotify.isPlayPauseOptimistic(millis()) || state.cmd_spotify_action != 0) {
            min_interval_ms = 200;
        }
        // Екран, світло чи яскравість змінили кнопкою: Студія бачить це одразу, а не з черговим звітом
        const uint32_t looks = (uint32_t)state.screen_mode | (uint32_t)state.light_mode << 8 | (uint32_t)state.manual_brt_pct << 16 |
                               (uint32_t)(state.dnd_mode ? 1 : 0) << 24;
        if (looks != last_sent_looks) min_interval_ms = min<uint32_t>(min_interval_ms, 300);
        if (ws_connected.load() && !has_urgent_events && (millis() - last_ws_send_ms < min_interval_ms)) {
            return;
        }

        // Формуємо JSON без передчасного очищення one-shot подій (очищуємо ЛИШЕ після успішної відправки!)
        static char status_json[1792];
        bool snap_ack = state.cmd_send_tg_ack;
        uint8_t snap_sp_act = state.cmd_spotify_action;
        bool snap_alarm_off = state.alarm_dismissed;
        CommandRouter::buildStatusJson(state, status_json, sizeof(status_json), true);

        auto clearDeliveredEvents = [&]() {
            if (snap_ack) state.cmd_send_tg_ack = false;
            if (snap_sp_act != 0 && state.cmd_spotify_action == snap_sp_act) state.cmd_spotify_action = 0;
            if (snap_alarm_off) state.alarm_dismissed = false;
        };

        // Перепідключення WebSocket лише при зміні конфігу або першому старті
        if (state.cmd_reload_cloud_ws.exchange(false) || (!ws_client && base_server_url.length() > 8)) {
            ws_closed_ms.store(0);
            initWebSocketClient();
        }
        // Після обриву клієнт під'єднується сам, а після чемного закриття (сервер перезапускається) зупиняється назовсім
        const uint32_t closed_ms = ws_closed_ms.load();
        if (ws_client && closed_ms != 0 && millis() - closed_ms >= 5000UL) {
            ws_closed_ms.store(0);
            esp_websocket_client_start(ws_client);
        }

        if (ws_client && esp_websocket_client_is_connected(ws_client)) {
            ws_connected.store(true);
            state.oracle_online = true;
            int sent = esp_websocket_client_send_text(ws_client, status_json, strlen(status_json), pdMS_TO_TICKS(1500));
            if (sent > 0) {
                clearDeliveredEvents();
                last_ws_send_ms = millis();
                last_sent_looks = looks;
                if (state.offline_buf_count > 0 && !state.audio_playing) {
                    flushOfflineTelemetry();
                }
            } else {
                last_ws_send_ms = 0;
            }
            return;
        }

        String req_url = sync_endpoint;
        if (!state.has_more_cloud_cmds && !state.audio_playing) {
            float wait_sec = (state.cmd_spotify_action != 0 || state.btn_l_pressed || state.btn_r_pressed || state.btn_t_pressed) ? 0.2f : 6.0f;
            char wait_param[16];
            snprintf(wait_param, sizeof(wait_param), "?wait=%.1f", wait_sec);
            req_url += (req_url.indexOf('?') == -1 ? wait_param : String("&") + (wait_param + 1));
        }

        state.tls_in_flight = true;
        bool begun = req_url.startsWith("https://")
                     ? http.begin(sec_client, req_url)
                     : http.begin(net_client, req_url);

        if (begun) {
            http.addHeader("Content-Type", "application/json");
            introduce(http);

            int code = http.POST((uint8_t*)status_json, strlen(status_json));
            if (code == 200) {
                clearDeliveredEvents();
                state.oracle_online = true;
                state.last_cloud_sync_ms = millis();
                state.cloud_sync_ok_cnt++;
                String resp = http.getString();
                http.end();
                state.tls_in_flight = false;
                processServerResponse(resp);
                if (state.offline_buf_count > 0 && !state.audio_playing) {
                    flushOfflineTelemetry();
                }
                return;
            }
            state.oracle_online       = false;
            state.oracle_manages_bot  = false;
            state.has_more_cloud_cmds = false;
            state.cloud_sync_err_cnt++;
            http.end();
            // Сервер забув наш ключ (відновлена база, лампу прибрали): знайомимось наново
            if (code == 401 && lamp_key.length()) adoptLampKey("");
        } else {
            state.oracle_online       = false;
            state.oracle_manages_bot  = false;
            state.has_more_cloud_cmds = false;
            state.cloud_sync_err_cnt++;
        }
        state.tls_in_flight = false;
    }
};
