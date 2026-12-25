"""Сторінки «Приватність» та «Умови»: їх вимагають Google і Spotify для входу через свої акаунти."""

_PAGE = """<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>%(title)s | MagicBox</title>
<style>
@font-face { font-family: Onest; src: url(/static/fonts/onest.woff2) format("woff2"); font-weight: 100 900; font-display: swap; }
* { box-sizing: border-box; margin: 0; }
body { background: radial-gradient(90%% 420px at 50%% -60px, #5a3a22, transparent) no-repeat, #1b1714; color: #faf4ea;
  font: 17px/1.6 Onest, system-ui, sans-serif; padding: 48px 20px 64px; }
main { max-width: 42rem; margin: 0 auto; }
h1 { font-size: 2rem; font-weight: 600; line-height: 1.2; }
h2 { font-size: 1.25rem; font-weight: 600; margin: 2.25rem 0 .6rem; }
p, li { color: #d9cfc1; }
p + p { margin-top: .8rem; }
ul { padding-left: 1.25rem; }
li + li { margin-top: .5rem; }
b { color: #faf4ea; font-weight: 600; }
a { color: #eec48f; }
.date { color: #c3b6a6; font-size: .9375rem; margin-top: .4rem; }
.back { display: inline-block; margin-top: 2.5rem; padding: .8rem 1.5rem; border-radius: 999px; background: #eec48f;
  color: #241a10; font-weight: 600; text-decoration: none; }
</style>
</head>
<body>
<main>
<h1>%(title)s</h1>
<p class="date">MagicBox, оновлено 25 грудня 2026 року</p>
%(body)s
<a class="back" href="/">Відкрити студію</a>
</main>
</body>
</html>"""

PRIVACY_POLICY_HTML = _PAGE % {"title": "Політика конфіденційності", "body": """
<h2>Коротко</h2>
<p>MagicBox це домашня лампа з екраном, приватний некомерційний проєкт. Дані потрібні лише для її роботи, лежать на
приватному сервері власника, не продаються й не йдуть у рекламу чи аналітику.</p>

<h2>Що зберігається</h2>
<ul>
<li><b>Покази лампи:</b> температура, вологість, тиск, рівень Wi-Fi, відключення світла.</li>
<li><b>Музика зі Spotify:</b> назва, виконавець і обкладинка пісні, що грає, щоб показати її на екрані, та керування
відтворенням на твою команду.</li>
<li><b>Google Календар:</b> назва й час найближчих подій, щоб нагадати про них на екрані. Додає або видаляє
подію MagicBox лише на твою команду.</li>
<li><b>Те, що ти надсилаєш лампі:</b> повідомлення, гіфки, фото й голосові.</li>
</ul>

<h2>Куди звертається сервер</h2>
<p>Деякі можливості працюють через інші сервіси, і кожен отримує лише те, без чого не впорається:</p>
<ul>
<li><b>Telegram:</b> усе, що проходить через бота.</li>
<li><b>Open-Meteo:</b> приблизні координати, щоб дізнатися погоду.</li>
<li><b>Gemini від Google:</b> покази датчиків, погода й твоя примітка, коли ти просиш пораду на день.</li>
<li><b>Озвучення:</b> текст, який лампа має прочитати вголос.</li>
<li><b>Deezer:</b> назва пісні, щоб дізнатися її темп.</li>
<li><b>Сповіщення в браузері,</b> якщо їх увімкнено: через службу твого браузера, у зашифрованому вигляді.</li>
</ul>
<p>Події з Google Календаря нікому з них не передаються, крім нагадувань, які бот надсилає тобі в Telegram.</p>

<h2>Доступ до Google та Spotify</h2>
<p>Підключати їх не обов'язково. Вхід відбувається на їхніх сторінках, пароля MagicBox не бачить, а ключі доступу
зберігає зашифрованими. Використання даних, отриманих через Google API, відповідає
<a href="https://developers.google.com/terms/api-services-user-data-policy">правилам Google щодо даних користувачів</a>,
зокрема вимогам обмеженого використання.</p>

<h2>Як усе видалити</h2>
<ul>
<li>Відключи Spotify чи календар у студії, вкладка «Ще».</li>
<li>Відклич доступ у налаштуваннях <a href="https://myaccount.google.com/permissions">Google</a> або
<a href="https://www.spotify.com/account/apps/">Spotify</a>.</li>
<li>Команда /reset у боті відключає ці акаунти або стирає всі дані разом із прив'язкою лампи.</li>
</ul>
"""}

TERMS_OF_SERVICE_HTML = _PAGE % {"title": "Умови використання", "body": """
<h2>Що це</h2>
<p>MagicBox це домашня лампа: світло, годинник, погода в кімнаті, музика, таймер, розклад і повідомлення. Керувати нею
можна зі студії в браузері та через Telegram-бота. Користуючись ними, ти погоджуєшся з цими умовами.</p>

<h2>Твоя частина</h2>
<ul>
<li>Сервіс для особистого, некомерційного користування.</li>
<li>Що підключати, вирішуєш ти: Spotify і календар не обов'язкові.</li>
<li>Бережи доступ до свого Telegram і пароль від студії: хто їх має, той керує лампою.</li>
</ul>

<h2>Інші сервіси</h2>
<p>Для Spotify, Google і Telegram діють їхні власні правила. MagicBox використовує лише офіційний доступ у межах твого
дозволу й не відповідає за збої на їхньому боці.</p>

<h2>Без гарантій</h2>
<p>Сервіс надається «як є». Лампа та сервер час від часу оновлюються, тоді зв'язок може ненадовго зникати. Не покладайся
на MagicBox там, де пропущений сигнал може комусь зашкодити.</p>

<h2>Зміни</h2>
<p>Чинна редакція завжди на цій сторінці.</p>
"""}
