#pragma once
#include <esp_heap_caps.h>
#include <mbedtls/platform.h>

/**
 * Пам'ять для захищених з'єднань.
 * Кожному треба два суцільні шматки по 17 КБ. Згодом внутрішня пам'ять подрібнюється, таких шматків
 * у ній немає, і нове з'єднання не відкривалося: ні обкладинок, ні оновлень. Тому великі шматки беремо з PSRAM.
 */
namespace TlsMemory {
    static constexpr size_t BIG = 4096;

    inline void* take(size_t n, size_t size) {
        if (size && n > SIZE_MAX / size) return nullptr;
        const size_t bytes = n * size;
        const uint32_t inner = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT, outer = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
        void* p = heap_caps_calloc(1, bytes, bytes >= BIG ? outer : inner);
        return p ? p : heap_caps_calloc(1, bytes, bytes >= BIG ? inner : outer);
    }

    inline void begin() { mbedtls_platform_set_calloc_free(take, heap_caps_free); }
}
