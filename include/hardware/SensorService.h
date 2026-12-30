#pragma once
#include "core/IService.h"
#include "Config.h"
#include "core/AppState.h"
#include <Wire.h>
#include <Preferences.h>
#include <esp_system.h>
#include <time.h>
#include "hardware/RoomClimate.h"

// Накопичене тепло переживає перезапуск без вимкнення: плата за цей час не холоне
struct WarmthNote { uint32_t mark; float heat; uint32_t check; };
static RTC_NOINIT_ATTR WarmthNote s_warmth;

// ⚡️ Легкий Zero-Dependency драйвер BMP280 по I2C (без сторонніх бібліотек Adafruit)
struct Bmp280Wire {
    uint8_t addr = 0x76;
    bool ready = false;
    uint16_t dig_T1 = 0;
    int16_t  dig_T2 = 0, dig_T3 = 0;
    uint16_t dig_P1 = 0;
    int16_t  dig_P2 = 0, dig_P3 = 0, dig_P4 = 0, dig_P5 = 0;
    int16_t  dig_P6 = 0, dig_P7 = 0, dig_P8 = 0, dig_P9 = 0;
    int32_t  t_fine = 0;

    bool begin(uint8_t a = 0x76) {
        addr = a;
        Wire.beginTransmission(addr);
        Wire.write(0xD0);
        if (Wire.endTransmission() != 0) return false;
        Wire.requestFrom((int)addr, 1);
        if (Wire.available() < 1) return false;
        uint8_t chip_id = Wire.read();
        if (chip_id != 0x58 && chip_id != 0x56 && chip_id != 0x57) return false;

        Wire.beginTransmission(addr);
        Wire.write(0x88);
        if (Wire.endTransmission() != 0) return false;
        Wire.requestFrom((int)addr, 24);
        if (Wire.available() < 24) return false;

        uint8_t cal[24];
        for (int i = 0; i < 24; i++) cal[i] = (uint8_t)Wire.read();

        auto u16le = [&](int idx) -> uint16_t { return (uint16_t)cal[idx] | ((uint16_t)cal[idx + 1] << 8); };
        auto s16le = [&](int idx) -> int16_t  { return (int16_t)u16le(idx); };

        dig_T1 = u16le(0);
        dig_T2 = s16le(2);
        dig_T3 = s16le(4);
        dig_P1 = u16le(6);
        dig_P2 = s16le(8);
        dig_P3 = s16le(10);
        dig_P4 = s16le(12);
        dig_P5 = s16le(14);
        dig_P6 = s16le(16);
        dig_P7 = s16le(18);
        dig_P8 = s16le(20);
        dig_P9 = s16le(22);

        Wire.beginTransmission(addr);
        Wire.write(0xF5);
        Wire.write(0xB0); // Standby 1000ms, filter x8
        Wire.endTransmission();

        Wire.beginTransmission(addr);
        Wire.write(0xF4);
        Wire.write(0x33); // Normal mode, osrs_t x1, osrs_p x8
        Wire.endTransmission();

        // ⚡️ Апаратна пауза 35 мс: даємо АЦП BMP280 завершити перше перетворення тиску
        delay(35);

        ready = true;
        return true;
    }

    float readPressure() {
        if (!ready) return NAN;
        Wire.beginTransmission(addr);
        Wire.write(0xF7);
        if (Wire.endTransmission() != 0) return NAN;
        Wire.requestFrom((int)addr, 6);
        if (Wire.available() < 6) return NAN;

        uint8_t raw[6];
        for (int i = 0; i < 6; i++) raw[i] = (uint8_t)Wire.read();
        int32_t adc_P = ((int32_t)raw[0] << 12) | ((int32_t)raw[1] << 4) | ((int32_t)raw[2] >> 4);
        int32_t adc_T = ((int32_t)raw[3] << 12) | ((int32_t)raw[4] << 4) | ((int32_t)raw[5] >> 4);

        int32_t var1 = ((((adc_T >> 3) - ((int32_t)dig_T1 << 1))) * ((int32_t)dig_T2)) >> 11;
        int32_t var2 = (((((adc_T >> 4) - ((int32_t)dig_T1)) * ((adc_T >> 4) - ((int32_t)dig_T1))) >> 12) * ((int32_t)dig_T3)) >> 14;
        t_fine = var1 + var2;

        int64_t p_var1 = ((int64_t)t_fine) - 128000;
        int64_t p_var2 = p_var1 * p_var1 * (int64_t)dig_P6;
        p_var2 = p_var2 + ((p_var1 * (int64_t)dig_P5) << 17);
        p_var2 = p_var2 + (((int64_t)dig_P4) << 35);
        p_var1 = ((p_var1 * p_var1 * (int64_t)dig_P3) >> 8) + ((p_var1 * (int64_t)dig_P2) << 12);
        p_var1 = (((((int64_t)1) << 47) + p_var1)) * ((int64_t)dig_P1) >> 33;
        if (p_var1 == 0) return NAN;

        int64_t p = 1048576 - adc_P;
        p = (((p << 31) - p_var2) * 3125) / p_var1;
        p_var1 = (((int64_t)dig_P9) * (p >> 13) * (p >> 13)) >> 25;
        p_var2 = (((int64_t)dig_P8) * p) >> 19;
        p = ((p + p_var1 + p_var2) >> 8) + (((int64_t)dig_P7) << 4);

        return (float)p / 256.0f;
    }

    float readTemperature() {
        if (!ready) return NAN;
        return (float)((t_fine * 5 + 128) >> 8) / 100.0f;
    }
};

class SensorService : public IService {
private:
    AppState& state;
    Bmp280Wire bmp280;

    uint8_t  sht_addr         = 0x44;
    bool     sht_waiting_data = false;
    uint32_t sht_cmd_ms       = 0;
    uint8_t  sht_fail_count   = 0;
    uint8_t  bmp_fail_count   = 0;

    RoomClimate room;
    uint32_t    room_ms = 0, saved_ms = 0;
    float       trim_t = 0.0f, trim_h = 0.0f;
    float       saved_heat = 0.0f;                                  // записане у флеш перед вимкненням
    uint32_t    saved_at = 0;

    static constexpr uint32_t WARMTH_MARK = 0x57A4B1E5;
    static constexpr uint32_t SAVE_EVERY_MS = 900000;
    static uint32_t bitsOf(float v) { uint32_t u; memcpy(&u, &v, 4); return u; }

    // Звідки взяти тепло корпусу на старті: перезапуск, коротке вимкнення чи холодна лампа
    void beginRoom(float sensor) {
        const esp_reset_reason_t why = esp_reset_reason();
        const bool powered_off = why == ESP_RST_POWERON || why == ESP_RST_BROWNOUT;
        const bool noted = s_warmth.mark == WARMTH_MARK && s_warmth.check == (bitsOf(s_warmth.heat) ^ WARMTH_MARK);
        if (!powered_off && noted) room.begin(s_warmth.heat);
        else if (!powered_off) room.beginWarm(sensor, temperatureRead());   // перший запуск цієї версії після оновлення
        else {
            room.begin(0.0f);
            Preferences p;
            if (p.begin("room", true)) {
                saved_heat = p.getFloat("heat", 0.0f);
                saved_at = p.getUInt("at", 0);
                p.end();
            }
        }
        trim_t = state.temp_offset;
        trim_h = state.humidity_offset;
        room_ms = saved_ms = millis();
    }

    void feedRoom(float sensor, float rh) {
        const uint32_t now_ms = millis();
        const time_t now = time(nullptr);
        const bool clock_ok = now > 1700000000;
        if (saved_at && clock_ok) {                                 // годинник звірено: тепер знаємо, скільки лампа була вимкнена
            const float up_s = (float)now_ms / 1000.0f;
            room.recall(saved_heat, (float)(now - (time_t)saved_at) - up_s, up_s);
            saved_at = 0;
        }
        if (trim_t != state.temp_offset || trim_h != state.humidity_offset) {
            trim_t = state.temp_offset;
            trim_h = state.humidity_offset;
            room.hurry();
        }
        const bool changed = room.feed(sensor, rh, state.chip_temp, (float)(now_ms - room_ms) / 1000.0f, trim_t, trim_h);
        room_ms = now_ms;
        s_warmth = {WARMTH_MARK, room.warmth(), bitsOf(room.warmth()) ^ WARMTH_MARK};
        state.temperature = room.temperature();
        state.humidity = room.humidity();
        state.sensor_warmth = room.warmth();
        if (changed) state.ui_force_dirty = true;
        if (clock_ok && now_ms - saved_ms >= SAVE_EVERY_MS) {
            saved_ms = now_ms;
            Preferences p;
            if (p.begin("room", false)) {
                p.putFloat("heat", room.warmth());
                p.putUInt("at", (uint32_t)now);
                p.end();
            }
        }
    }

    void recoverI2cBus() {
        Wire.end();
        pinMode(Config::PIN_I2C_SDA, INPUT_PULLUP);
        pinMode(Config::PIN_I2C_SCL, OUTPUT);

        // 9 тактів SCL для визволення заблокованої slave-лінії SDA
        for (int i = 0; i < 9; i++) {
            digitalWrite(Config::PIN_I2C_SCL, LOW);
            delayMicroseconds(5);
            digitalWrite(Config::PIN_I2C_SCL, HIGH);
            delayMicroseconds(5);
        }

        // Формування апаратного STOP: SDA low -> SCL high -> SDA high
        pinMode(Config::PIN_I2C_SDA, OUTPUT);
        digitalWrite(Config::PIN_I2C_SDA, LOW);
        delayMicroseconds(5);
        digitalWrite(Config::PIN_I2C_SCL, HIGH);
        delayMicroseconds(5);
        digitalWrite(Config::PIN_I2C_SDA, HIGH);
        delayMicroseconds(5);

        // Переініціалізація шини Wire та датчиків без перезавантаження плати
        Wire.begin(Config::PIN_I2C_SDA, Config::PIN_I2C_SCL, 400000);
        Wire.setTimeOut(25);

        if (bmp280.begin(0x76) || bmp280.begin(0x77)) {
            state.bmp_connected = true;
        } else {
            state.bmp_connected = false;
        }

        if (probeSht31(0x44)) {
            sht_addr = 0x44;
            state.sht_connected = true;
        } else if (probeSht31(0x45)) {
            sht_addr = 0x45;
            state.sht_connected = true;
        } else {
            state.sht_connected = false;
        }

        if (state.sht_connected) {
            Wire.beginTransmission(sht_addr);
            Wire.write(0x30);
            Wire.write(0x66); // Heater Disable
            Wire.endTransmission();
        }

        sht_waiting_data = false;
        sht_fail_count = 0;
        bmp_fail_count = 0;
    }
    uint32_t last_climate_ms  = 0;
    uint32_t last_hist_ms     = 0;
    bool     first_hist_saved = false;

    bool probeSht31(uint8_t addr) {
        Wire.beginTransmission(addr);
        return (Wire.endTransmission() == 0);
    }

    static uint8_t crc8(const uint8_t* data, int len) {
        uint8_t crc = 0xFF;
        for (int j = len; j > 0; --j) {
            crc ^= *data++;
            for (int i = 8; i > 0; --i) {
                crc = (crc & 0x80) ? (crc << 1) ^ 0x31 : (crc << 1);
            }
        }
        return crc;
    }

    bool readAndApplySht31(bool initial) {
        if (Wire.requestFrom((int)sht_addr, 6) != 6) return false;
        uint8_t buf[6];
        for (int i = 0; i < 6; i++) buf[i] = Wire.read();
        if (crc8(&buf[0], 2) != buf[2] || crc8(&buf[3], 2) != buf[5]) return false;

        sht_fail_count = 0;
        state.sht_connected = true;

        uint16_t rawT = ((uint16_t)buf[0] << 8) | buf[1];
        uint16_t rawH = ((uint16_t)buf[3] << 8) | buf[4];
        const float t = -45.0f + 175.0f * (float)rawT / 65535.0f, h = 100.0f * (float)rawH / 65535.0f;
        if (t <= -40.0f || t >= 85.0f) return true;
        if (initial) beginRoom(t);
        feedRoom(t, h);
        state.sensors_valid = true;
        return true;
    }

public:
    SensorService(AppState& st) : state(st) {}

    const char* getName() const override { return "Sensors"; }

    void init() override {
        Wire.begin(Config::PIN_I2C_SDA, Config::PIN_I2C_SCL, 400000);
        Wire.setTimeOut(25);

        if (bmp280.begin(0x76) || bmp280.begin(0x77)) {
            state.bmp_connected = true;
            delay(40);
            float p = bmp280.readPressure();
            if (!isnan(p) && p > 80000.0f && p < 115000.0f) {
                float mm = (p * 0.00750062f) + state.pressure_offset;
                state.pressure = mm;
                state.pressure_valid = true;
                state.addPressureSample(state.pressure);
            }
        }

        if (probeSht31(0x44)) {
            sht_addr = 0x44;
            state.sht_connected = true;
        } else if (probeSht31(0x45)) {
            sht_addr = 0x45;
            state.sht_connected = true;
        }

        if (state.sht_connected) {
            Wire.beginTransmission(sht_addr);
            Wire.write(0x30);
            Wire.write(0x66); // Heater Disable
            Wire.endTransmission();
            delay(5);
            Wire.beginTransmission(sht_addr);
            Wire.write(0x24);
            Wire.write(0x00);
            if (Wire.endTransmission() == 0) {
                delay(16);
                readAndApplySht31(true);
            }
        }
    }

    void update() override {
        uint32_t now = millis();
        bool is_quiet = state.dnd_mode || state.quiet_hours_active;

        if (sht_waiting_data && (now - sht_cmd_ms >= 20)) {
            sht_waiting_data = false;
            if (!readAndApplySht31(false)) {
                if (++sht_fail_count >= 3) recoverI2cBus();
            }
        }

        uint32_t climate_interval = is_quiet ? 12000 : 2500;
        if (now - last_climate_ms >= climate_interval) {
            last_climate_ms = now;

            if (state.sht_connected && !sht_waiting_data) {
                Wire.beginTransmission(sht_addr);
                Wire.write(0x24);
                Wire.write(0x00);
                if (Wire.endTransmission() == 0) {
                    sht_waiting_data = true;
                    sht_cmd_ms = now;
                } else if (++sht_fail_count >= 3) {
                    recoverI2cBus();
                }
            }

            if (state.bmp_connected) {
                float p = bmp280.readPressure();
                float bmp_t = bmp280.readTemperature();
                if (!isnan(p) && p > 80000.0f && p < 115000.0f) {
                    bmp_fail_count = 0;
                    float mm = (p * 0.00750062f) + state.pressure_offset;
                    if (!state.pressure_valid || fabs(mm - state.pressure) >= 0.2f) {
                        state.pressure = mm;
                        state.pressure_valid = true;
                        state.ui_force_dirty = true;
                    }
                    if (!first_hist_saved || (now - last_hist_ms >= 900000UL)) {
                        first_hist_saved = true;
                        last_hist_ms = now;
                        state.addPressureSample(mm);
                    }

                    // Резервна температура з BMP280, якщо SHT31 відключений або збійний
                    if (!state.sht_connected && !isnan(bmp_t) && bmp_t > -40.0f && bmp_t < 85.0f) {
                        feedRoom(bmp_t, state.humidity);
                        state.sensors_valid = true;
                    }
                } else {
                    if (++bmp_fail_count >= 3) recoverI2cBus();
                }
            }
        }

        // Автономна «Чорна скринька» телеметрії при блекаутах / відсутності Wi-Fi (лише валідні дані після прогріву)
        if (!state.oracle_online && state.sensors_valid && now > 10000UL) {
            if (state.last_offline_sample_ms == 0 || (now - state.last_offline_sample_ms >= 300000UL)) {
                // Зберігаємо тільки реальні показання барометра (без магічної заборони 750.0 мм)
                if (state.pressure_valid && !isnan(state.pressure) && state.pressure >= 680.0f && state.pressure <= 820.0f) {
                    state.last_offline_sample_ms = now;
                    state.pushOfflineSample(state.temperature, state.humidity, state.pressure, (uint8_t)state.light_percent, state.light_mode);
                }
            }
        } else if (state.oracle_online) {
            state.last_offline_sample_ms = 0;
        }
    }
};