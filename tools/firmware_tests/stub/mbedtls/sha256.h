#pragma once
#include <cstddef>
#include <cstdint>
#include <vector>
// Збирає байти; справжній SHA-256 рахує Python, щоб тест не довіряв власній копії алгоритму
struct mbedtls_sha256_context { std::vector<uint8_t> data; };
inline void mbedtls_sha256_init(mbedtls_sha256_context* c) { c->data.clear(); }
inline void mbedtls_sha256_free(mbedtls_sha256_context* c) { c->data.clear(); }
inline int mbedtls_sha256_starts(mbedtls_sha256_context* c, int) { c->data.clear(); return 0; }
inline int mbedtls_sha256_update(mbedtls_sha256_context* c, const uint8_t* p, size_t n) { c->data.insert(c->data.end(), p, p + n); return 0; }
extern void hashWithPython(const std::vector<uint8_t>& data, uint8_t* out);
inline int mbedtls_sha256_finish(mbedtls_sha256_context* c, uint8_t* out) { hashWithPython(c->data, out); return 0; }
