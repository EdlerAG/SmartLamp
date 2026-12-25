<p align="center"><img src="docs/img/hero.png" alt="MagicBox: лампа з круглим екраном" width="100%"></p>

<p align="center">
  <img src="https://img.shields.io/badge/ESP32--S3-PlatformIO-eec48f?style=flat-square&labelColor=1b1714&logo=espressif&logoColor=eec48f" alt="ESP32-S3, PlatformIO">
  <img src="https://img.shields.io/badge/сервер-FastAPI-eec48f?style=flat-square&labelColor=1b1714&logo=fastapi&logoColor=eec48f" alt="Сервер на FastAPI">
  <img src="https://img.shields.io/badge/музика-Spotify-eec48f?style=flat-square&labelColor=1b1714&logo=spotify&logoColor=eec48f" alt="Музика зі Spotify">
  <img src="https://img.shields.io/badge/бот-Telegram-eec48f?style=flat-square&labelColor=1b1714&logo=telegram&logoColor=eec48f" alt="Telegram-бот">
</p>

<p align="center">
  <a href="#що-вона-вміє">Можливості</a> ·
  <a href="#перший-запуск">Перший запуск</a> ·
  <a href="#студія">Студія</a> ·
  <a href="#залізо">Залізо</a> ·
  <a href="#зібрати-свою">Зібрати свою</a> ·
  <a href="#безпека">Безпека</a>
</p>

**MagicBox** це саморобна лампа-шкатулка на ESP32-S3. На круглому екрані вона показує годинник, погоду в кімнаті, музику зі Spotify, повідомлення з Telegram і найближчу справу з календаря. Керувати нею можна дотиком, з телефона або через бота.

## Що вона вміє

<p align="center"><img src="docs/img/screens.png" alt="Екрани лампи: годинник, обкладинка, платівка, повідомлення, таймер" width="100%"></p>

<table>
<tr>
<td width="334"><img src="docs/img/music.gif" alt="Обкладинка пісні розкривається й лягає на платівку" width="300"></td>
<td>

**Музика.** Обкладинка нової пісні розкривається на весь екран, а потім лягає на платівку, що крутиться. Кольори екрана й світла беруться з самої обкладинки. Кришка ставить паузу, права кнопка вмикає наступну пісню.

**Свої гіфки.** Завантаж гіфку або фото зі студії чи просто надішли боту, і вони оживуть на екрані.

**Повідомлення.** Текст і голосові з Telegram приходять просто на лампу.

**Щоденне.** Температура, вологість і тиск у кімнаті, погода надворі, будильник, тихі години, таймер до трьох годин.

</td>
</tr>
</table>

## Перший запуск

<p align="center"><img src="docs/img/first-run.png" alt="Кроки першого запуску" width="100%"></p>

1. **Звук.** Лампа одразу питає, чи вмикати звуки.
2. **Wi-Fi.** Наведи камеру на QR-код: телефон під'єднається до лампи й сам відкриє сторінку вибору мережі. Якщо пароль не підійшов, це одразу видно і на телефоні, і на лампі. Зберігається лише той пароль, що спрацював.
3. **Telegram.** Другий QR-код відкриває бота.
4. **За бажанням:** Spotify, Google Календар, тиша вночі. Повернутися до цього списку можна командою `/setup`.

**Інший Wi-Fi:** утримуй обидві бічні кнопки 10 секунд. Старої мережі лампа не забуде, доки не під'єднається до нової.

### Кілька ламп і людей

Прошивка в усіх ламп та сама. Щойно нова під'єднається до Wi-Fi, вона з'явиться в студії. Спершу онови до v8.2 ту лампу, що вже працює: старіші прошивки не називають себе, і сервер може переплутати її з новою.

**Чия лампа.** Вона стає тієї людини, яка першою відкрила код на її екрані. Адміністратор може вибрати це й сам: студія → «Ще» → «Лампи» → «Чия».

**Що в кожної своє:** Spotify, Google Календар, гіфки, звуки, будильник, тихі години, характер помічника, історія та сповіщення. Людина бачить і керує лише своєю лампою. Адміністратор бачить усі й перемикається між ними вгорі студії або командою `/lamp` у боті.

**Spotify для другої людини.** Додай ім'я й пошту її акаунта Spotify у [кабінеті розробника](https://developer.spotify.com/dashboard): твій додаток → User Management. Без цього Spotify впустить її, але музики не віддасть. Там вистачає місця для п'яти людей, крім тебе. Керувати музикою з лампи Spotify дозволяє лише з Premium.

## Студія

<p align="center"><img src="docs/img/studio.png" alt="Студія на комп'ютері й телефоні" width="100%"></p>

Студія відкривається кнопкою в боті або в браузері й працює на телефоні та комп'ютері. Там світло, музика, гіфки, календар, будильник, назви ламп і перевірка захисту.

## Кнопки

| Екран | Ліва | Кришка | Права |
|---|---|---|---|
| **Годинник** | наступний екран<br>*довго:* нічний режим | наступне світло<br>*довго:* вимкнути світло | яскравість<br>*довго:* звук дотику |
| **Гіфка** | наступний екран<br>*довго:* таймер | наступне світло<br>*довго:* вимкнути світло | годинник поверх гіфки |
| **Музика й повідомлення** | наступний екран<br>*довго:* світло в кольорах музики | пауза або «прочитано»<br>*довго:* вимкнути світло | наступна пісня<br>*довго:* попередня |
| **Таймер** | −5 хв, на ходу −1 хв<br>*довго:* вихід | старт і пауза<br>*довго:* зупинити | +5 хв, на ходу +1 хв<br>*довго:* зупинити |

Обидві бічні 10 секунд: точка доступу лампи, щоб змінити Wi-Fi. Якщо світло вже вимкнене, довгий дотик до кришки вмикає «Не турбувати».

<details>
<summary><b>Режими світла</b></summary>

| ID | Константа (`Types.h`) | Назва |
|---|---|---|
| `0` | `MODE_WARM_COZY` | Теплий затишок (нативний White канал) |
| `1` | `MODE_CANDLE` | Жива свічка |
| `2` | `MODE_AMBER_EMBER` | Бурштинова свічка |
| `3` | `MODE_FIREPLACE` | Камін з іскрами |
| `4` | `MODE_SUNSET_VIBE` | Захід сонця |
| `5` | `MODE_SAKURA_NEON` | Сакура Неон |
| `6` | `MODE_AURORA_WAVE` | Північне сяйво |
| `7` | `MODE_OCEAN_BREEZE` | Океанський бриз |
| `8` | `MODE_CYBER_RUNNER` | Кібер-комета |
| `9` | `MODE_RAINBOW_FLOW` | Веселка |
| `10` | `MODE_LIGHT_OFF` | Вимкнено |
| `11` | `MODE_SPOTIFY_AMBI` | Кольори музики |
| `12` | `MODE_CUSTOM` | Свій колір |

</details>

## Залізо

| Що | Модель |
|---|---|
| Мікроконтролер | ESP32-S3-DevKitC-1, 16 MB Flash, 8 MB PSRAM |
| Екран | GC9A01, круглий, 240×240 |
| Звук | MAX98357A (I2S) і динамік |
| Світло | SK6812 RGBW, 60 світлодіодів: 36 знизу, 24 ззаду |
| Датчики | SHT31 (температура, вологість), BMP280 (тиск) |
| Кнопки | три сенсорні TTP223: ліва, кришка, права |

<details>
<summary><b>Схема підключення</b></summary>

```text
  ┌──────────────────────────────────────────────────────────────┐
  │                 ESP32-S3-DevKitC-1 Pin Mapping               │
  ├──────────────────────┬─────────────┬─────────────────────────┤
  │ Модуль периферії     │ GPIO        │ Призначення             │
  ├──────────────────────┼─────────────┼─────────────────────────┤
  │ GC9A01 IPS Дисплей   │ GPIO 10     │ SPI CS                  │
  │ (80 MHz 4-wire SPI)  │ GPIO 11     │ SPI MOSI                │
  │                      │ GPIO 12     │ SPI SCLK                │
  │                      │ GPIO 13     │ DC                      │
  │                      │ GPIO 14     │ RST                     │
  │                      │ GPIO 2      │ Backlight PWM           │
  ├──────────────────────┼─────────────┼─────────────────────────┤
  │ MAX98357A I2S ЦАП    │ GPIO 15     │ I2S BCLK                │
  │ (Живлення 5V)        │ GPIO 16     │ I2S LRC                 │
  │                      │ GPIO 17     │ I2S DOUT                │
  ├──────────────────────┼─────────────┼─────────────────────────┤
  │ SK6812 RGBW (60 LED) │ GPIO 5      │ RMT0 Data (36 дно + 24) │
  ├──────────────────────┼─────────────┼─────────────────────────┤
  │ Сенсорні кнопки      │ GPIO 4      │ Лівий сенсор            │
  │ (TTP223)             │ GPIO 6      │ Сенсор кришки           │
  │                      │ GPIO 7      │ Правий сенсор           │
  ├──────────────────────┼─────────────┼─────────────────────────┤
  │ I2C Шина (400 kHz)   │ GPIO 8      │ SDA (SHT31 + BMP280)    │
  │                      │ GPIO 9      │ SCL (SHT31 + BMP280)    │
  └──────────────────────┴─────────────┴─────────────────────────┘
```

</details>

## Як це влаштовано

```mermaid
flowchart LR
  subgraph lamp["Лампа, ESP32-S3"]
    ui["Ядро 1<br>екран, світло, кнопки"]
    net["Ядро 0<br>Wi-Fi, звук, датчики"]
    ui <--> net
  end
  subgraph server["Сервер, FastAPI"]
    api["Стан ламп, черга команд"]
    db[("SQLite")]
    api <--> db
  end
  net <-->|WebSocket| api
  api <--> studio["Студія"]
  api <--> bot["Telegram-бот"]
  api <--> spotify["Spotify"]
  api <--> cal["Google Календар"]
```

* **Без зв'язку лампа не зупиняється:** годинник, світло й датчики працюють, а покази вивантажуються на сервер, коли зв'язок повернеться.
* **Невдале оновлення не страшне:** нова прошивка проходить випробування. Якщо вона падає або не бачить сервера, лампа сама повертається на попередню.
* **Версії живуть в одному місці:** `SMARTLAMP_FW_VERSION` у [`include/Config.h`](include/Config.h) і `Settings.VERSION` у [`oracle_server/app/core/config.py`](oracle_server/app/core/config.py).

<details>
<summary><b>Структура репозиторію</b></summary>

```text
SmartLamp/
├── include/
│   ├── Config.h                    # Глобальні константи, SMARTLAMP_FW_VERSION, піни
│   ├── Secrets.example.h           # Шаблон локальних секретів (скопіювати у Secrets.h)
│   ├── cloud/
│   │   ├── OracleCloudService.h    # WebSocket /ws/box, HTTP fallback, OTA, MBX/Vinyl
│   │   ├── CloudOtaService.h       # Оновлення по Wi-Fi: SHA-256 і підпис
│   │   ├── SignedImage.h           # Приймає прошивку й перевіряє її підпис
│   │   ├── StandaloneOta.h         # Відкат на попередню прошивку
│   │   └── TgJsonUtils.h           # UTF-8 декодер та URL-енкодер без heap-фрагментації
│   ├── core/
│   │   ├── AppState.h              # Потокобезпечний стан системи (portMUX_TYPE)
│   │   ├── BootSafetyGuard.h       # Anti-brick захист і авто-відкат прошивки
│   │   ├── BootJournal.h           # Останні запуски: чому почалися й чи довго тривали
│   │   ├── SteadyPower.h           # Поки світиться екран, ядра не засинають: струм рівний
│   │   ├── CommandRouter.h         # Маршрутизатор команд і JSON-телеметрія
│   │   ├── DeviceId.h              # Чим одна лампа відрізняється від іншої
│   │   ├── StorageService.h        # NVS Preferences + LittleFS (/default_saver.mbx)
│   │   └── Types.h                 # Екрани, режими світла, події, MbxHeader
│   ├── hardware/
│   │   ├── AudioService.h          # I2S плеєр + Pre-Armed Zero-Latency DMA кліки
│   │   ├── ClickAudioSamples.h     # PCM-семпли 44.1 kHz (Apple Tock, Wood Tap, Soft Pop)
│   │   ├── I2sDiagnostics.h        # Автономний інструмент профілювання I2S DMA (0 B у prod)
│   │   ├── InputService.h          # Антибрязкіт TTP223 + Wi-Fi Reset combo
│   │   └── SensorService.h         # Драйвери SHT31 + BMP280 + відновлення шини I2C
│   ├── led/
│   │   ├── LedEffects.h            # Процедурні RGBW-ефекти + Touch Ripple
│   │   └── LedService.h            # RMT контролер із slew-rate захистом і лімітом струму
│   ├── network/
│   │   ├── NetworkService.h        # Wi-Fi менеджер, NTP, Blackout Eco-режим
│   │   ├── PortalAuth.h            # Код з екрана для сторінки лампи в домашній мережі
│   │   ├── PortalServer.h          # Сторінка лампи: Wi-Fi, світло, прошивка
│   │   ├── WebPortalHtml.h         # Сама сторінка, працює без інтернету
│   │   ├── RadioPower.h            # Поруч із роутером передавач тихіший
│   │   └── WifiScanner.h           # Асинхронне сканування Wi-Fi мереж
│   └── ui/
│       ├── SongArt.h               # Платівка, обкладинка й кольори пісні одним пакетом (два буфери в PSRAM)
│       ├── SongSwitch.h            # Коли показати нову пісню: лише цілою, наступну з черги одразу
│       ├── DisplayDriver.h         # LovyanGFX SPI 80 MHz DMA для GC9A01
│       ├── DisplayService.h        # Стани екрана, переходи, вимір часу кадру
│       ├── FramePace.h             # Плавна яскравість і нерухомий екран, який не передають удруге
│       ├── FramePusher.h           # Передає кадр з ядра 0 рівномірно, поки ядро 1 малює наступний
│       ├── Gfx.h                   # Згладжені лінії, кільця, обертання платівки
│       ├── HallmarkTheme.h         # Кольори
│       ├── LampFonts.h             # Шрифт Onest (дані: LampFontData.h)
│       ├── ScreenPace.h            # Як часто малювати кожне вікно: лише коли на ньому щось міняється
│       └── ScreenRenderer.h        # Усі екрани
├── oracle_server/
│   ├── main.py                     # FastAPI + uvloop + супервізор бота
│   ├── deploy_native.sh            # Скрипт налаштування systemd сервісу
│   └── app/
│       ├── api/                    # endpoints_box.py (/ws/box), endpoints_control.py
│       ├── core/                   # config.py, events.py, memory_guard.py, security.py
│       ├── domain/                 # schemas.py (Pydantic-контракти)
│       ├── services/               # bot, spotify, media, ota, routine, calendar, db, ai
│       └── web/                    # portal_html.py + static/ (portal.html, portal.js, css)
├── docs/img/                       # Картинки для README
├── tools/
│   ├── ota_signing.py              # Ключ і підпис прошивки
│   ├── lamp_preview/               # Екрани лампи на комп'ютері, без плати
│   ├── firmware_tests/             # Перевірка підпису прошивки на комп'ютері
│   └── gen_lamp_fonts.py           # Генератор шрифтів
├── src/
│   └── main.cpp                    # Точка входу, FreeRTOS таски, CPU Governor
└── platformio.ini                  # Конфігурація PlatformIO ESP32-S3
```

Докладніше, що де шукати: [CONTEXT_MAP.md](CONTEXT_MAP.md).

</details>

## Зібрати свою

### 1. Сервер (Linux)

```bash
git clone https://github.com/EdlerAG/SmartLamp.git
cd SmartLamp/oracle_server
cp .env.example .env        # впиши свої ключі та паролі
bash deploy_native.sh       # встановить залежності й запустить службу
```

З прикладними паролями сервер у режимі `production` не запуститься. Для входу в Spotify і Google потрібна адреса з HTTPS.

### 2. Ключ для підпису прошивки

У репозиторії лежить відкритий ключ цієї лампи. Для своєї створи власний:

```bash
python tools/ota_signing.py init
```

### 3. Прошивка

```bash
cp include/Secrets.example.h include/Secrets.h   # адреса сервера й ключ лампи
pio run -t upload
```

Перший раз потрібен кабель. Далі `pio run`, а готовий файл `.pio/build/esp32-s3-devkitc-1/firmware.bin` можна надіслати на лампу зі студії.

## Безпека

* **По Wi-Fi приймаються лише підписані прошивки** (ECDSA P-256). Приватний ключ лежить поза проєктом, у `~/.smartlamp/ota_signing_key.pem`. Збережи його копію: без нього оновити лампу можна тільки кабелем або через її власну точку доступу.
* **У кожної лампи свій ключ.** Загальний `MAGICBOX_KEY` потрібен лише для знайомства.
* **Сторінка лампи в домашній мережі** просить код з екрана, а точка доступу має випадковий пароль.
* **Токени Spotify і Google** зберігаються на сервері зашифрованими, у кожної лампи свої.
* **Чужа лампа недоступна:** сервер сам вирішує, яку лампу показати людині, і не зважає на номер, який надіслав її браузер.
* **Студія → «Ще» → «Захист»** показує слабкі місця: простий пароль, з'єднання без HTTPS, стару прошивку.

Порядок оновлення: спершу сервер, потім лампа.

## Перевірка без лампи

```bash
pip install ziglang pillow pytest cryptography
python tools/lamp_preview/preview.py          # усі екрани в .pio/lamp_preview/sheet.png
python tools/lamp_preview/preview.py bench    # скільки часу малюється кадр
python tools/lamp_preview/readme_images.py    # картинки для цієї сторінки
python -m pytest tools/firmware_tests         # підпис прошивки
cd oracle_server && python -m pytest tests    # сервер
```

Екрани на картинках намальовано тим самим кодом, що працює на лампі. Обкладинки пісень на них вигадані. Шрифт [Onest](tools/fonts/Onest-OFL.txt), ліцензія OFL.
