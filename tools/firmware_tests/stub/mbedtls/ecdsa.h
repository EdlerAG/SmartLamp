#pragma once
#include <cstring>
#include <cstdint>
#include <cstddef>
struct mbedtls_ecp_group {}; struct mbedtls_ecp_point { uint8_t raw[65]; }; struct mbedtls_mpi { uint8_t raw[32]; };
constexpr int MBEDTLS_ECP_DP_SECP256R1 = 3;
inline void mbedtls_ecp_group_init(mbedtls_ecp_group*) {}
inline void mbedtls_ecp_group_free(mbedtls_ecp_group*) {}
inline void mbedtls_ecp_point_init(mbedtls_ecp_point*) {}
inline void mbedtls_ecp_point_free(mbedtls_ecp_point*) {}
inline void mbedtls_mpi_init(mbedtls_mpi*) {}
inline void mbedtls_mpi_free(mbedtls_mpi*) {}
inline int mbedtls_ecp_group_load(mbedtls_ecp_group*, int) { return 0; }
inline int mbedtls_ecp_point_read_binary(mbedtls_ecp_group*, mbedtls_ecp_point* p, const uint8_t* b, size_t n) { if (n != 65) return -1; memcpy(p->raw, b, 65); return 0; }
inline int mbedtls_ecp_check_pubkey(mbedtls_ecp_group*, mbedtls_ecp_point*) { return 0; }
inline int mbedtls_mpi_read_binary(mbedtls_mpi* m, const uint8_t* b, size_t n) { if (n != 32) return -1; memcpy(m->raw, b, 32); return 0; }
extern bool verifyWithPython(const uint8_t* digest, const uint8_t* key, const uint8_t* r, const uint8_t* s);
inline int mbedtls_ecdsa_verify(mbedtls_ecp_group*, const uint8_t* d, size_t, const mbedtls_ecp_point* q, const mbedtls_mpi* r, const mbedtls_mpi* s) { return verifyWithPython(d, q->raw, r->raw, s->raw) ? 0 : -1; }
