"""Чи не ховають блокувальники реклами якусь адресу сайту.

Так уже було: файл quant.js потрапив під чуже правило, і в частини людей зник графік. Списки читаються з мережі й не зберігаються.
"""
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parent
ADGUARD, UBLOCK = "https://filters.adtidy.org/extension/ublock/filters/{}.txt", "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/{}.txt"
LISTS = {
    "EasyPrivacy": "https://easylist.to/easylist/easyprivacy.txt", "EasyList": "https://easylist.to/easylist/easylist.txt",
    "Fanboy": "https://easylist.to/easylist/fanboy-annoyance.txt", "AdGuard": ADGUARD.format(2), "AdGuard, стеження": ADGUARD.format(3),
    "uBlock": UBLOCK.format("filters"), "uBlock, приватність": UBLOCK.format("privacy"),
}
PAGE_FILES = {".html", ".js", ".css", ".webp", ".jpg", ".png", ".svg", ".woff2", ".pdf"}


def addresses():
    files = [f.relative_to(ROOT).as_posix().removesuffix("index.html") for f in ROOT.rglob("*") if f.suffix in PAGE_FILES]
    return ["https://edler.pp.ua/" + path for path in (*files, "result.json", "seen", "mcp")]


def pattern(rule):
    if len(rule) > 2 and rule[0] == rule[-1] == "/":
        return rule[1:-1]
    head = tail = ""
    if rule.startswith("||"):
        head, rule = r"^https?://([^/]+\.)?", rule[2:]
    elif rule.startswith("|"):
        head, rule = "^", rule[1:]
    if rule.endswith("|"):
        tail, rule = "$", rule[:-1]
    return head + re.escape(rule).replace(r"\*", ".*").replace(r"\^", r"(?:[^\w.%-]|$)") + tail


def hits(text, urls):
    """Правила, що діють на власні файли сайту: не чужі, не лише для названих сайтів, не винятки."""
    found, all_urls = [], "\n".join(urls).lower()
    for line in text.splitlines():
        if not line or line[0] in "![" or line.startswith("@@") or re.search(r"#[@?$%]*#", line):
            continue
        rule, options = (line, "") if line[0] == line[-1] == "/" else line.partition("$")[::2]
        options = options.split(",")
        named = any(o.startswith(("domain=", "from=")) and not o.split("=", 1)[1].startswith("~") for o in options)
        if named or {"third-party", "3p"} & set(options) or not rule.strip("*"):
            continue
        # Майже всі правила відпадають за простим порівнянням, без повільного виразу
        if not (rule[0] == rule[-1] == "/") and not all(part in all_urls for part in re.split(r"[*^|]+", rule.lower())):
            continue
        try:
            found += [f"{line}  →  {u}" for u in urls if re.search(pattern(rule), u, re.I)]
        except re.error:
            pass
    return found


def read(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
            return r.read().decode("utf-8", "replace")
    except OSError:
        return ""


def main():
    if not hits("||ads.example^$third-party\n/quant.js", ["https://edler.pp.ua/js/quant.js"]):
        sys.exit("Перевірка зламана: не бачить навіть відомого правила")
    urls, bad = addresses(), 0
    with ThreadPoolExecutor(len(LISTS)) as pool:
        texts = dict(zip(LISTS, pool.map(read, LISTS.values())))
    for name, text in texts.items():
        found = hits(text, urls)
        bad += len(found)
        print(f"{name}: {'список не відкрився' if not text else 'чисто' if not found else ''}", *found, sep="\n  ")
    if not any(texts.values()):
        sys.exit("Жоден список не відкрився")
    print(f"Адрес: {len(urls)}, заховано: {bad}")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
