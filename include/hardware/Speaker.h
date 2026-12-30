#pragma once
#include <Arduino.h>
#include <driver/i2s_std.h>
#include "Config.h"

/* Вихід на MAX98357A для коротких звуків: клацання кнопок і дзвіночків. Драйвер новий, з ESP-IDF 5.
   Пам'ять під чергу (8 КБ) зайнята, лише поки вихід відкритий. Коли черга порожня, залізо саме віддає тишу. */
class Speaker {
public:
    static constexpr uint32_t RATE = 44100;
    static constexpr size_t   QUEUE_FRAMES = 2048;      // 46 мс: клацання вміщується в чергу цілком

    bool open() {
        if (tx_) return true;
        i2s_chan_config_t channel = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
        channel.dma_desc_num = 8;
        channel.dma_frame_num = QUEUE_FRAMES / 8;
        channel.auto_clear = true;
        if (i2s_new_channel(&channel, &tx_, nullptr) != ESP_OK) { tx_ = nullptr; return false; }
        i2s_std_config_t wire = {};
        wire.clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(RATE);
        wire.slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO);
        wire.gpio_cfg.mclk = I2S_GPIO_UNUSED;
        wire.gpio_cfg.bclk = (gpio_num_t)Config::PIN_I2S_BCLK;
        wire.gpio_cfg.ws   = (gpio_num_t)Config::PIN_I2S_LRC;
        wire.gpio_cfg.dout = (gpio_num_t)Config::PIN_I2S_DOUT;
        wire.gpio_cfg.din  = I2S_GPIO_UNUSED;
        if (i2s_channel_init_std_mode(tx_, &wire) != ESP_OK || i2s_channel_enable(tx_) != ESP_OK) {
            i2s_del_channel(tx_);
            tx_ = nullptr;
            return false;
        }
        return true;
    }

    void close() {
        if (!tx_) return;
        i2s_channel_disable(tx_);
        i2s_del_channel(tx_);
        tx_ = nullptr;
    }

    // Звучить одразу, замість того, що ще лишалося в черзі. frames: стереопари, щонайбільше QUEUE_FRAMES
    bool playNow(const int16_t* pcm, size_t frames) {
        if (!open()) return false;
        i2s_channel_disable(tx_);
        size_t loaded = 0;
        i2s_channel_preload_data(tx_, pcm, frames * FRAME, &loaded);
        return i2s_channel_enable(tx_) == ESP_OK && loaded > 0;
    }

    // Стає в чергу за попереднім. Повертає, скільки стереопар помістилося за відведений час
    size_t write(const int16_t* pcm, size_t frames, uint32_t wait_ms) {
        if (!open()) return 0;
        size_t done = 0;
        i2s_channel_write(tx_, pcm, frames * FRAME, &done, wait_ms);
        return done / FRAME;
    }

private:
    static constexpr size_t FRAME = 2 * sizeof(int16_t);
    i2s_chan_handle_t tx_ = nullptr;
};
