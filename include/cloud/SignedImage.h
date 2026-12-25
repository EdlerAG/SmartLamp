#pragma once
#include <Arduino.h>
#include <Update.h>
#include <esp_task_wdt.h>
#include <mbedtls/ecdsa.h>
#include <mbedtls/sha256.h>

#include "cloud/OtaTrust.h"

/**
 * Приймає файл прошивки частинами і пише його в запасний розділ flash.
 * Останні 72 байти файлу: мітка "SLFWSIG1" + підпис ECDSA P-256 (r, s) від SHA-256 образу (tools/ota_signing.py).
 * Поки підпис не перевірено, Update.end() не викликається, тож чужий файл ніколи не стане завантажувальним.
 */
class SignedImage {
public:
    enum class Trust : uint8_t {
        SIGNED_ONLY,     // з інтернету та з домашньої мережі
        LOCAL_RESCUE     // людина стоїть біля лампи: вона підключена до точки доступу з паролем з екрана
    };

    static constexpr size_t TRAILER  = 72;
    static constexpr size_t MIN_SIZE = 150000;

    SignedImage() { mbedtls_sha256_init(&image_sha); mbedtls_sha256_init(&file_sha); }
    ~SignedImage() { abort(); mbedtls_sha256_free(&image_sha); mbedtls_sha256_free(&file_sha); }
    SignedImage(const SignedImage&) = delete;
    SignedImage& operator=(const SignedImage&) = delete;


    void begin() {
        abort();
        error_text = nullptr;
        received = tail_len = 0;
        mbedtls_sha256_starts(&image_sha, 0);
        mbedtls_sha256_starts(&file_sha, 0);
        open = true;
    }

    bool feed(const uint8_t* data, size_t len) {
        if (!open) return false;
        for (size_t i = 0; i < len && received + i < sizeof(header); ++i) header[received + i] = data[i];
        const size_t before = received;
        received += len;
        mbedtls_sha256_update(&file_sha, data, len);
        if (before < sizeof(header) && received >= sizeof(header) && !acceptHeader()) return false;

        // Останні 72 байти тримаємо в пам'яті: це може бути підпис, а не код
        if (tail_len + len <= TRAILER) {
            memcpy(tail + tail_len, data, len);
            tail_len += len;
            return true;
        }
        const size_t out = tail_len + len - TRAILER;
        const size_t from_tail = out < tail_len ? out : tail_len;
        const size_t from_data = out - from_tail;
        if (!write(tail, from_tail) || !write(data, from_data)) return false;
        memmove(tail, tail + from_tail, tail_len - from_tail);
        tail_len -= from_tail;
        memcpy(tail + tail_len, data + from_data, len - from_data);
        tail_len += len - from_data;
        return true;
    }

    // true: образ перевірено, наступне завантаження піде з нього
    bool finish(Trust trust) {
        if (!open) return false;
        if (received < MIN_SIZE) return fail("Файл прошивки неповний");
        const bool has_signature = memcmp(tail, "SLFWSIG1", 8) == 0;
        if (OTA_SIGNATURE_REQUIRED && trust == Trust::SIGNED_ONLY) {
            if (!has_signature) return fail("Прошивка без підпису");
            if (!verifySignature()) return fail("Чужий підпис прошивки");
        }
        if (!has_signature && !write(tail, tail_len)) return false;
        open = false;
        if (!Update.end(true) || Update.hasError()) {
            error_text = "Прошивка пошкоджена";
            return false;
        }
        return true;
    }

    void abort() {
        if (open && flash_open) Update.abort();
        open = flash_open = false;
    }

    bool isOpen() const { return open; }
    size_t size() const { return received; }
    const char* error() const { return error_text ? error_text : "Помилка оновлення"; }

    // SHA-256 усього файлу, як його рахує сервер. Викликати один раз після останнього feed()
    void fileSha256(char (&hex)[65]) {
        uint8_t raw[32];
        mbedtls_sha256_finish(&file_sha, raw);
        for (int i = 0; i < 32; ++i) snprintf(hex + i * 2, 3, "%02x", raw[i]);
    }

private:
    mbedtls_sha256_context image_sha, file_sha;
    uint8_t     header[14] = {0};
    uint8_t     tail[TRAILER] = {0};
    size_t      tail_len = 0, received = 0;
    bool        open = false, flash_open = false;
    const char* error_text = nullptr;

    bool fail(const char* text) {
        error_text = text;
        abort();
        return false;
    }

    bool acceptHeader() {
        const uint16_t chip = (uint16_t)(header[12] | (header[13] << 8));
        if (header[0] != 0xE9 || chip != 0x0009) return fail("Це не прошивка для цієї лампи");
        if (!Update.begin(UPDATE_SIZE_UNKNOWN, U_FLASH)) return fail("Немає місця для прошивки");
        flash_open = true;
        return true;
    }

    bool write(const uint8_t* data, size_t len) {
        if (len == 0) return true;
        esp_task_wdt_reset();
        mbedtls_sha256_update(&image_sha, data, len);
        if (Update.write(const_cast<uint8_t*>(data), len) != len) return fail("Не вдалося записати прошивку");
        return true;
    }

    bool verifySignature() {
#if SMARTLAMP_SIGNED_OTA
        uint8_t digest[32];
        mbedtls_sha256_finish(&image_sha, digest);
        mbedtls_ecp_group curve;
        mbedtls_ecp_point key;
        mbedtls_mpi r, s;
        mbedtls_ecp_group_init(&curve);
        mbedtls_ecp_point_init(&key);
        mbedtls_mpi_init(&r);
        mbedtls_mpi_init(&s);
        const bool ok = mbedtls_ecp_group_load(&curve, MBEDTLS_ECP_DP_SECP256R1) == 0 &&
                        mbedtls_ecp_point_read_binary(&curve, &key, OTA_PUBLIC_KEY, sizeof(OTA_PUBLIC_KEY)) == 0 &&
                        mbedtls_ecp_check_pubkey(&curve, &key) == 0 &&
                        mbedtls_mpi_read_binary(&r, tail + 8, 32) == 0 &&
                        mbedtls_mpi_read_binary(&s, tail + 40, 32) == 0 &&
                        mbedtls_ecdsa_verify(&curve, digest, sizeof(digest), &key, &r, &s) == 0;
        mbedtls_mpi_free(&s);
        mbedtls_mpi_free(&r);
        mbedtls_ecp_point_free(&key);
        mbedtls_ecp_group_free(&curve);
        return ok;
#else
        return true;
#endif
    }
};
