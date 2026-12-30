# Файл: oracle_server/app/web/consent_html.py
"""Сторінка, де адмін дозволяє Claude керувати лампами."""
import html
from typing import Mapping

from fastapi.responses import HTMLResponse

_PAGE = """<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>Доступ для Claude</title>
<style>
@font-face {{ font-family: Onest; src: url(/static/fonts/onest.woff2) format("woff2"); font-weight: 100 900; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #1b1714; color: #faf4ea; font: 17px/1.5 Onest, system-ui, sans-serif; }}
main {{ width: 100%; max-width: 27rem; padding: 2rem 1.5rem; }}
h1 {{ font-size: 1.7rem; line-height: 1.2; font-weight: 600; margin: 0 0 .75rem; text-wrap: balance; }}
p {{ margin: 0 0 1.25rem; color: #c3b6a6; }}
b {{ color: #faf4ea; font-weight: 600; }}
.warn {{ color: #f2b8a0; }}
label {{ display: block; margin-bottom: .4rem; }}
input[type=password] {{ width: 100%; padding: .8rem 1rem; border: 1px solid #5b4f44; border-radius: 14px; background: #26201b; color: inherit; font: inherit; }}
button {{ width: 100%; margin-top: 1rem; padding: .85rem 1.5rem; border: 0; border-radius: 999px; background: #eec48f; color: #241a10; font: inherit; font-weight: 600; cursor: pointer; }}
button.no {{ margin-top: .5rem; background: none; color: #c3b6a6; font-weight: 500; }}
:focus-visible {{ outline: 3px solid #eec48f; outline-offset: 3px; }}
</style>
</head>
<body>
<main>
<h1>Дозволити Claude керувати лампами?</h1>
<p>Він зможе бачити їхній стан, надсилати повідомлення й нагадування, ставити таймер, будильник і тихі години, перемикати екран, гіфки й музику.</p>
<p>Прошивка, ключі, гучність, календар і налаштування студії лишаться недоступними.</p>
<p{target_class}>{target}</p>
{error}
<form method="post" action="/oauth/authorize">
{fields}
<label for="password">Пароль адміністратора студії</label>
<input type="password" id="password" name="password" autocomplete="current-password" required autofocus{invalid}>
<button name="answer" value="yes">Дозволити</button>
<button class="no" name="answer" value="no" formnovalidate>Скасувати</button>
</form>
</main>
</body>
</html>"""

# Без form-action: браузери застосовують його й до переадресації після форми, і тоді повернутися до Claude не вийде
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; font-src 'self'; base-uri 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}


def consent_page(query: Mapping[str, str], host: str, on_this_computer: bool, error: str = "", status: int = 200) -> HTMLResponse:
    target = (f"Відповідь отримає програма на <b>цьому комп'ютері</b> ({html.escape(host)}). Дозволяй, лише якщо підключення почав ти сам."
              if on_this_computer else f"Після дозволу повернешся на <b>{html.escape(host)}</b>.")
    return HTMLResponse(
        _PAGE.format(
            target=target,
            target_class=' class="warn"' if on_this_computer else "",
            error=f'<p class="warn" role="alert" id="error">{html.escape(error)}</p>' if error else "",
            invalid=' aria-invalid="true" aria-describedby="error"' if error else "",
            fields="\n".join(f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">' for k, v in query.items()),
        ),
        status_code=status, headers=HEADERS,
    )
