#pragma once
#include <stdint.h>
#include <string.h>

/**
 * Останні запуски лампи: чому почався кожен і чи довго він тривав. Лежить у NVS, тож лампа й після чорного екрана
 * може сказати, що сталося. Один рядок на запуск: причина літерою й тривалість цифрою, спершу найновіший.
 *
 * P увімкнули, B просіло живлення, S перезапуск програмою, C збій, W зависання, D сон, O інше
 * 0 менше ніж 20 с, 1 до 10 хв, 2 до години, 3 до доби, 4 довше
 *
 * B трапляється і при звичайному ввімкненні, якщо блок живлення повільно набирає напругу. Тому біда
 * не в самій літері, а в кількох дуже коротких запусках поспіль: див. shortBefore().
 */
struct BootJournal {
    static constexpr uint8_t  SIZE = 8;

    struct Boot { char why; uint8_t lived; };
    Boot boots[SIZE];

    BootJournal() { memset(boots, 0, sizeof(boots)); }

    void add(char why) {
        memmove(boots + 1, boots, sizeof(Boot) * (SIZE - 1));
        boots[0] = Boot{why, 0};
    }

    // true: запуск перейшов на наступний щабель, журнал варто зберегти. За добу це щонайбільше чотири записи
    bool live(uint32_t uptime_s) {
        uint8_t level = 0;
        while (level < 4 && uptime_s >= lived(level)) ++level;
        if (level <= boots[0].lived) return false;
        boots[0].lived = level;
        return true;
    }

    void text(char (&out)[SIZE * 2 + 1]) const {
        uint8_t n = 0;
        for (uint8_t i = 0; i < SIZE && boots[i].why; ++i) {
            out[n++] = boots[i].why;
            out[n++] = (char)('0' + (boots[i].lived <= 4 ? boots[i].lived : 0));
        }
        out[n] = '\0';
    }

    // Скільки попередніх запусків поспіль обірвалися, не проживши й 20 секунд
    uint8_t shortBefore() const {
        uint8_t n = 0;
        while (n + 1 < SIZE && boots[n + 1].why && boots[n + 1].lived == 0) ++n;
        return n;
    }

private:
    static uint32_t lived(uint8_t i) { static const uint32_t s[4] = {20, 600, 3600, 86400}; return s[i]; }
};
