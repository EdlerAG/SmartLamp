# Карта проєкту SmartLamp / MagicBox

Де що лежить. Опис можливостей і запуску: [README.md](README.md).

## Прошивка (`src/`, `include/`)

ESP32-S3 (16 MB Flash, 8 MB PSRAM), Arduino, LovyanGFX. Core 1: кнопки, екран, світло. Core 0: Wi-Fi, сервер, звук, датчики.

| Файл | За що відповідає |
| :--- | :--- |
| [src/main.cpp](src/main.cpp) | Старт, задачі FreeRTOS, кнопки: `processEvents()`, перший запуск: `handleOnboardingButton()` |
| [include/Config.h](include/Config.h) | Версія, піни, таймінги |
| [include/core/AppState.h](include/core/AppState.h) | Стан лампи, спільний для обох ядер; таймер, офлайн-буфер показів |
| [include/core/Types.h](include/core/Types.h) | Екрани, режими світла, події, кроки першого запуску, `WifiJoin` |
| [include/core/CommandRouter.h](include/core/CommandRouter.h) | Команди світла й звуку, телеметрія `buildStatusJson()` |
| [include/core/StorageService.h](include/core/StorageService.h) | Налаштування в NVS, заставка в LittleFS |
| [include/core/DeviceId.h](include/core/DeviceId.h) | Id чипа й назва точки доступу |
| [include/core/BootSafetyGuard.h](include/core/BootSafetyGuard.h) | Відкат невдалої прошивки, режим порятунку |
| [include/cloud/OracleCloudService.h](include/cloud/OracleCloudService.h) | WebSocket і HTTP із сервером, виконання команд, завантаження гіфок, платівок, обкладинок |
| [include/cloud/SignedImage.h](include/cloud/SignedImage.h) | Запис прошивки з перевіркою підпису; ним користуються і сервер, і сторінка лампи |
| [include/network/NetworkService.h](include/network/NetworkService.h) | Wi-Fi: підключення, точка доступу, проба нової мережі `startJoin()`, робота без зв'язку |
| [include/network/PortalServer.h](include/network/PortalServer.h), [WebPortalHtml.h](include/network/WebPortalHtml.h) | Сторінка самої лампи |
| [include/ui/DisplayService.h](include/ui/DisplayService.h) | Що й коли показувати, переходи між екранами |
| [include/ui/ScreenRenderer.h](include/ui/ScreenRenderer.h), [Gfx.h](include/ui/Gfx.h) | Малювання |
| [include/ui/CoverArt.h](include/ui/CoverArt.h) | Обкладинка пісні |
| [include/led/LedService.h](include/led/LedService.h), [LedEffects.h](include/led/LedEffects.h) | Світло |
| [include/hardware/](include/hardware/) | Звук, кнопки, датчики |

## Сервер (`oracle_server/`)

Python, FastAPI, SQLite WAL. Оновлюється з `origin/main` кнопкою в студії або в боті.

| Файл | За що відповідає |
| :--- | :--- |
| [app/api/endpoints_box.py](oracle_server/app/api/endpoints_box.py) | Усе для лампи: `/ws/box`, `/api/v5/box/sync`, платівка, обкладинка, прошивка |
| [app/api/endpoints_control.py](oracle_server/app/api/endpoints_control.py) | Усе для студії: стан, команди, таймер, лампи, захист, вхід у Spotify та Google |
| [app/core/lamp.py](oracle_server/app/core/lamp.py), [app/services/lamp_service.py](oracle_server/app/services/lamp_service.py) | Кілька ламп: хто зараз говорить, ключі, назви. `for_lamp(id)`: місце для майбутнього спілкування ламп |
| [app/core/security.py](oracle_server/app/core/security.py) | Ролі, сесії, підписані посилання |
| [app/services/state_service.py](oracle_server/app/services/state_service.py) | Останні покази й черга команд кожної лампи |
| [app/services/setup_service.py](oracle_server/app/services/setup_service.py) | Кроки першого налаштування, біти `su` для лампи |
| [app/services/bot_service.py](oracle_server/app/services/bot_service.py) | Telegram-бот |
| [app/services/routine_service.py](oracle_server/app/services/routine_service.py) | Будильник, тихі години, таймер |
| [app/services/spotify_service.py](oracle_server/app/services/spotify_service.py) | Spotify: стан, кольори, платівка, обкладинка |
| [app/services/media_service.py](oracle_server/app/services/media_service.py) | Гіфки та фото у формат лампи `MBX5` |
| [app/services/ota_service.py](oracle_server/app/services/ota_service.py) | Прошивка для лампи, перевірка підпису |
| [app/services/database_service.py](oracle_server/app/services/database_service.py) | База; `_PER_LAMP_SETTINGS`: що в кожної лампи своє |
| [app/web/static/](oracle_server/app/web/static/) | Студія: `portal.html`, `portal.css`, `portal.js` без збирання |
| [tests/](oracle_server/tests/) | Тести |
