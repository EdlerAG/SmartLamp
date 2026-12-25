#pragma once
#include <esp_freertos_hooks.h>

/**
 * Рівний струм, поки світиться екран. Його підсвітка живиться від тієї ж напруги, що й чип, а ядра засинають і
 * прокидаються сотні разів на секунду: напруга гойдається разом із ними, і око бачить це як миготіння.
 * Тому з увімкненим екраном ядра без роботи чекають не засинаючи. З вимкненим сплять, як завжди.
 */
namespace SteadyPower {
    inline bool stayAwake() { return false; }                       // false: після цього виклику ядро не засинає

    inline void hold(bool on) {
        static bool held = false;
        if (on == held) return;
        held = on;
        for (int core = 0; core < 2; ++core) {
            if (on) esp_register_freertos_idle_hook_for_cpu(stayAwake, core);
            else    esp_deregister_freertos_idle_hook_for_cpu(stayAwake, core);
        }
    }
}
