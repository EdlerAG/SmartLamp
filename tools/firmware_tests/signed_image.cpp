// Бібліотека для test_signed_image.py: SignedImage.h без лампи, хеш і підпис перевіряє Python
#include "cloud/SignedImage.h"
using HashFn = void (*)(const uint8_t*, size_t, uint8_t*);
using VerifyFn = int (*)(const uint8_t*, const uint8_t*, const uint8_t*, const uint8_t*);
static HashFn g_hash;
static VerifyFn g_verify;
void hashWithPython(const std::vector<uint8_t>& d, uint8_t* out) { g_hash(d.data(), d.size(), out); }
bool verifyWithPython(const uint8_t* d, const uint8_t* q, const uint8_t* r, const uint8_t* s) { return g_verify(d, q, r, s) != 0; }

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT
#endif
extern "C" EXPORT int flash(const uint8_t* file, size_t len, size_t chunk, int rescue, HashFn h, VerifyFn v,
                                           uint8_t* out, size_t* out_len, char* error, char* sha) {
    g_hash = h; g_verify = v;
    Update = FakeUpdate();
    SignedImage image;
    image.begin();
    bool ok = true;
    for (size_t at = 0; ok && at < len; at += chunk) ok = image.feed(file + at, at + chunk > len ? len - at : chunk);
    if (ok) { char hex[65]; image.fileSha256(hex); memcpy(sha, hex, 65); }
    ok = ok && image.finish(rescue ? SignedImage::Trust::LOCAL_RESCUE : SignedImage::Trust::SIGNED_ONLY);
    strcpy(error, ok ? "" : image.error());
    *out_len = Update.flash.size();
    memcpy(out, Update.flash.data(), Update.flash.size());
    return (ok ? 1 : 0) | (Update.bootable ? 2 : 0);
}
