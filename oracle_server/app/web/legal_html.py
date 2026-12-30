"""Відкриті сторінки «Про лампу», «Приватність» та «Умови»: їх вимагають Google і Spotify для входу через свої акаунти."""

_PAGE = """<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>%(title)s | SmartLamp</title>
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
<p class="date">SmartLamp, оновлено 30 грудня 2026 року</p>
%(body)s
<a class="back" href="/">Відкрити студію</a>
<p class="date"><a href="/about">Про лампу</a>, <a href="/privacy">приватність</a>, <a href="/terms">умови</a></p>
</main>
</body>
</html>"""

ABOUT_HTML = _PAGE % {"title": "SmartLamp, домашня лампа з екраном", "body": """
<p>SmartLamp показує на круглому екрані годинник, погоду в кімнаті, музику, що грає, і найближчу справу з календаря.
Керувати лампою можна зі студії в браузері та через Telegram-бота.</p>

<h2>Що вона вміє</h2>
<ul>
<li><b>Годинник і кімната:</b> час, температура, вологість і тиск.</li>
<li><b>Музика:</b> обкладинка й назва пісні зі Spotify, пауза та перемикання.</li>
<li><b>Календар:</b> найближча подія на екрані та список справ у студії.</li>
<li><b>Повідомлення:</b> тексти, гіфки й голосові від близьких.</li>
</ul>

<h2>Навіщо доступ до Google Календаря</h2>
<p>Підключати календар не обов'язково. Якщо ти його підключиш, SmartLamp читає назву й час майбутніх подій твого
основного календаря, щоб показати їх на лампі, у студії та в боті. Додає або видаляє подію SmartLamp лише на твою
команду. Докладніше в <a href="/privacy">політиці конфіденційності</a>.</p>

<section lang="en">
<h2>In English</h2>
<p>SmartLamp is a home lamp with a round screen. It shows the time, the room climate, the song playing on Spotify and the
next event from your calendar. You control it from a web studio and a Telegram bot.</p>
<p>Connecting Google Calendar is optional. SmartLamp reads the titles and times of upcoming events in your primary
calendar to show them on the lamp, in the studio and in the bot. It adds or deletes an event only when you do so in the
studio or the bot. See the <a href="/privacy">privacy policy</a>.</p>
</section>
"""}

PRIVACY_POLICY_HTML = _PAGE % {"title": "Політика конфіденційності", "body": """
<h2>Коротко</h2>
<p>SmartLamp це домашня лампа з екраном. Дані потрібні лише для її роботи, лежать на сервері, який обслуговує лампу,
не продаються й не йдуть у рекламу чи аналітику.</p>

<h2>Що зберігається</h2>
<ul>
<li><b>Покази лампи:</b> температура, вологість, тиск, рівень Wi-Fi, відключення світла.</li>
<li><b>Музика зі Spotify:</b> назва, виконавець і обкладинка пісні, що грає, щоб показати її на екрані, та керування
відтворенням на твою команду.</li>
<li><b>Google Календар:</b> назва й час найближчих подій, щоб нагадати про них на екрані. Додає або видаляє
подію SmartLamp лише на твою команду.</li>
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
<p>Події з Google Календаря отримує лише Telegram, решта сервісів їх не бачить.</p>

<h2>Дані Google Календаря</h2>
<ul>
<li><b>Доступ:</b> події твоїх власних календарів. SmartLamp користується лише основним і бере з нього назву, дату й час
майбутніх подій.</li>
<li><b>Для чого:</b> показати їх на лампі, у студії та в боті, а також додати чи видалити подію на твою команду.</li>
<li><b>Зберігання:</b> події, прочитані з Google, тримаються в пам'яті сервера й оновлюються кожні кілька хвилин. Події, які ти
створюєш у SmartLamp, записуються і в його базу. Ключ доступу зберігається зашифрованим, доки ти не відключиш календар.</li>
<li><b>Хто бачить:</b> події бачить власник календаря та адміністратор сервера, який обслуговує лампу.</li>
<li><b>Інші сервіси:</b> події отримує лише Telegram, коли календар відкривають у боті. Події, які ти створюєш у SmartLamp, потрапляють
і в резервну копію бази, яку адміністратор зберігає у своєму Telegram.
Для реклами, продажу чи навчання штучного інтелекту ці дані не використовуються.</li>
</ul>

<h2>Доступ до Google та Spotify</h2>
<p>Підключати їх не обов'язково. Вхід відбувається на їхніх сторінках, пароля SmartLamp не бачить, а ключі доступу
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

<section lang="en">
<h2>Google Calendar data, in English</h2>
<ul>
<li><b>Access:</b> events on calendars you own. SmartLamp uses only your primary calendar and takes the title, date and
time of upcoming events.</li>
<li><b>Use:</b> to show them on the lamp, in the studio and in the bot, and to add or delete an event when you ask.</li>
<li><b>Storage:</b> events read from Google stay in server memory and refresh every few minutes. Events you create in
SmartLamp are also saved in its database. The access token is stored encrypted until you disconnect the calendar.</li>
<li><b>Who can see it:</b> the calendar's owner and the administrator of the server that runs the lamp.</li>
<li><b>Sharing:</b> the only other service that receives events is Telegram, when the calendar is opened in the bot.
Events you create in SmartLamp are also part of the database backup, which the administrator keeps in their Telegram. The
data is not sold or used for advertising or to train AI.</li>
<li><b>Deletion:</b> disconnect the calendar in the studio, or revoke access in your
<a href="https://myaccount.google.com/permissions">Google account</a>.</li>
</ul>
<p>SmartLamp's use of information received from Google APIs adheres to the
<a href="https://developers.google.com/terms/api-services-user-data-policy">Google API Services User Data Policy</a>,
including the Limited Use requirements.</p>
</section>
"""}

TERMS_OF_SERVICE_HTML = _PAGE % {"title": "Умови використання", "body": """
<h2>Що це</h2>
<p>SmartLamp це домашня лампа: світло, годинник, погода в кімнаті, музика, таймер, розклад і повідомлення. Керувати нею
можна зі студії в браузері та через Telegram-бота. Користуючись ними, ти погоджуєшся з цими умовами.</p>

<h2>Твоя частина</h2>
<ul>
<li>Користуйся лампою й студією для власних потреб, а не для заробітку на них.</li>
<li>Що підключати, вирішуєш ти: Spotify і календар не обов'язкові.</li>
<li>Бережи доступ до свого Telegram і пароль від студії: хто їх має, той керує лампою.</li>
</ul>

<h2>Інші сервіси</h2>
<p>Для Spotify, Google і Telegram діють їхні власні правила. SmartLamp використовує лише офіційний доступ у межах твого
дозволу й не відповідає за збої на їхньому боці.</p>

<h2>Без гарантій</h2>
<p>Сервіс надається «як є». Лампа та сервер час від часу оновлюються, тоді зв'язок може ненадовго зникати. Не покладайся
на SmartLamp там, де пропущений сигнал може комусь зашкодити.</p>

<h2>Зміни</h2>
<p>Чинна редакція завжди на цій сторінці.</p>
"""}
