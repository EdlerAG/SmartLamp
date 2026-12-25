# Файл: oracle_server/app/web/notice_html.py
"""Коротка сторінка-відповідь після входу у Spotify чи Google."""
import html

from fastapi.responses import HTMLResponse

_PAGE = """<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
@font-face {{ font-family: Onest; src: url(/static/fonts/onest.woff2) format("woff2"); font-weight: 100 900; }}
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #1b1714; color: #faf4ea;
  font: 17px/1.5 Onest, system-ui, sans-serif; text-align: center; }}
main {{ max-width: 24rem; padding: 2rem; }}
svg {{ width: 72px; height: 72px; color: {color}; }}
h1 {{ font-size: 1.6rem; font-weight: 600; margin: 1rem 0 .5rem; }}
p {{ margin: 0 0 1.75rem; color: #c3b6a6; }}
a {{ display: inline-block; padding: .8rem 1.5rem; border-radius: 999px; background: #eec48f; color: #241a10;
  font-weight: 600; text-decoration: none; }}
</style>
</head>
<body>
<main>
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="{icon}"/></svg>
<h1>{title}</h1>
<p>{text}</p>
<a href="/">Відкрити студію</a>
</main>
{script}
</body>
</html>"""


def notice_page(title: str, text: str, ok: bool = True) -> HTMLResponse:
    return HTMLResponse(
        _PAGE.format(
            title=html.escape(title),
            text=html.escape(text),
            color="#86c898" if ok else "#ee6458",
            icon="M7.5 12.5l3 3 6-6.5" if ok else "M12 7v6M12 16.5v.01",
            script="<script>setTimeout(() => location.replace('/'), 2500);</script>" if ok else "",
        ),
        status_code=200 if ok else 400,
    )
