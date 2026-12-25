#pragma once
#include <cstdint>
#include <vector>
// Замість flash: пам'ятає, що записано і чи став образ завантажувальним
constexpr size_t UPDATE_SIZE_UNKNOWN = 0xFFFFFFFF;
constexpr int U_FLASH = 0;
struct FakeUpdate {
    std::vector<uint8_t> flash;
    bool running = false, bootable = false;
    bool begin(size_t, int) { flash.clear(); running = true; bootable = false; return true; }
    size_t write(uint8_t* p, size_t n) { flash.insert(flash.end(), p, p + n); return n; }
    bool end(bool) { bootable = running; running = false; return bootable; }
    bool hasError() const { return false; }
    void abort() { running = false; }
};
inline FakeUpdate Update;
