#pragma once

#if __has_include("cloud/OtaPublicKey.h")
#include "cloud/OtaPublicKey.h"
#define SMARTLAMP_SIGNED_OTA 1
#else
#define SMARTLAMP_SIGNED_OTA 0
#warning "Немає OtaPublicKey.h: лампа прийматиме непідписану прошивку. Створи ключ: python tools/ota_signing.py init"
#endif

// Чи вимагає ця прошивка підпису для наступної
constexpr bool OTA_SIGNATURE_REQUIRED = SMARTLAMP_SIGNED_OTA;
