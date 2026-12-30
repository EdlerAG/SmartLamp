#pragma once
#include <Arduino.h>
#include <driver/gpio.h>
#include <driver/rmt_tx.h>
#include "Config.h"

struct RgbwColor {
    uint8_t R = 0, G = 0, B = 0, W = 0;
    constexpr RgbwColor() = default;
    constexpr RgbwColor(uint8_t r, uint8_t g, uint8_t b, uint8_t w) : R(r), G(g), B(b), W(w) {}
    constexpr bool operator==(const RgbwColor& o) const { return R == o.R && G == o.G && B == o.B && W == o.W; }
    constexpr bool operator!=(const RgbwColor& o) const { return !(*this == o); }
};

/* Стрічка SK6812 RGBW (байти йдуть у порядку G, R, B, W) на новому драйвері RMT з ESP-IDF 5.
   NeoPixelBus досі тримається старого драйвера, а він разом із новим не вживається: лампа падає ще до setup().
   Кадр віддає DMA, процесор лише підкладає наступну порцію. */
class LedStrip {
public:
    LedStrip(uint16_t count, uint8_t pin) : count_(count < Config::NUM_LEDS ? count : Config::NUM_LEDS), pin_(pin) {}

    bool Begin() {
        if (channel_) return true;
        rmt_tx_channel_config_t tx = {};
        tx.gpio_num = (gpio_num_t)pin_;
        tx.clk_src = RMT_CLK_SRC_DEFAULT;
        tx.resolution_hz = 20000000;                    // крок 50 нс
        tx.mem_block_symbols = 512;                     // 16 діодів у буфері, поповнюється половинами
        tx.trans_queue_depth = 1;
        tx.flags.with_dma = 1;
        rmt_bytes_encoder_config_t bits = {};
        bits.bit0.duration0 = 8;  bits.bit0.level0 = 1; bits.bit0.duration1 = 17; bits.bit0.level1 = 0;   // 400 / 850 нс
        bits.bit1.duration0 = 16; bits.bit1.level0 = 1; bits.bit1.duration1 = 9;  bits.bit1.level1 = 0;   // 800 / 450 нс
        bits.flags.msb_first = 1;
        if (rmt_new_tx_channel(&tx, &channel_) != ESP_OK) { channel_ = nullptr; return false; }
        if (rmt_new_bytes_encoder(&bits, &encoder_) != ESP_OK || rmt_enable(channel_) != ESP_OK) {
            if (encoder_) rmt_del_encoder(encoder_);
            rmt_del_channel(channel_);
            encoder_ = nullptr;
            channel_ = nullptr;
            return false;
        }
        gpio_set_drive_capability((gpio_num_t)pin_, GPIO_DRIVE_CAP_3);   // чіткі фронти на довгому дроті
        return true;
    }

    void SetPixelColor(uint16_t i, const RgbwColor& c) { if (i < count_) pixels_[i] = c; }
    RgbwColor GetPixelColor(uint16_t i) const { return i < count_ ? pixels_[i] : RgbwColor(); }
    void ClearTo(const RgbwColor& c) { for (uint16_t i = 0; i < count_; ++i) pixels_[i] = c; }

    // Без драйвера теж «вільна»: решта лампи не має чекати на стрічку, якої немає
    bool CanShow() const { return !channel_ || rmt_tx_wait_all_done(channel_, 0) == ESP_OK; }

    void Show() {
        if (!channel_ || !CanShow()) return;
        for (uint16_t i = 0; i < count_; ++i) {
            const RgbwColor& c = pixels_[i];
            uint8_t* out = wire_ + i * 4;
            out[0] = c.G; out[1] = c.R; out[2] = c.B; out[3] = c.W;
        }
        const rmt_transmit_config_t once = {};
        rmt_transmit(channel_, encoder_, wire_, count_ * 4u, &once);
    }

private:
    uint16_t count_;
    uint8_t  pin_;
    rmt_channel_handle_t channel_ = nullptr;
    rmt_encoder_handle_t encoder_ = nullptr;
    RgbwColor pixels_[Config::NUM_LEDS];
    uint8_t   wire_[Config::NUM_LEDS * 4] = {};         // окрема копія: поки кадр іде на стрічку, наступний уже малюється
};
