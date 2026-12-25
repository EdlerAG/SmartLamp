# Файл: oracle_server/app/core/ical.py
"""Невеликий розбір iCalendar (RFC 5545) для «найближчих подій»: часові пояси, повтори, винятки, цілоденні події."""
from __future__ import annotations

import calendar
import datetime as dt
import re
from typing import Any, Dict, Iterator, List, Optional, Tuple
from zoneinfo import ZoneInfo

_WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
# Exchange та Outlook пишуть назви поясів Windows замість IANA
_WINDOWS_TZ = {
    "FLE Standard Time": "Europe/Kyiv",
    "E. Europe Standard Time": "Europe/Chisinau",
    "GTB Standard Time": "Europe/Bucharest",
    "Central European Standard Time": "Europe/Warsaw",
    "Central Europe Standard Time": "Europe/Budapest",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "GMT Standard Time": "Europe/London",
    "UTC": "UTC",
}
_MAX_STEPS = 6000  # запобіжник для дивних правил повтору


def _unfold(text: str) -> List[str]:
    return re.sub(r"\r?\n[ \t]", "", text).replace("\r\n", "\n").split("\n")


def _unescape(value: str) -> str:
    out = re.sub(r"\\([nN,;\\])", lambda m: " " if m.group(1) in "nN" else m.group(1), value)
    return re.sub(r"\s+", " ", out).strip()


def _split_line(line: str) -> Tuple[str, Dict[str, str], str]:
    """NAME;PARAM="a:b";X=Y:value → (NAME, params, value) з урахуванням лапок."""
    quoted, cut = False, -1
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            cut = i
            break
    if cut < 0:
        return "", {}, ""
    head, value = line[:cut], line[cut + 1:]
    parts = re.findall(r'(?:[^;"]|"[^"]*")+', head)
    params = {}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        params[k.upper()] = v.strip('"')
    return parts[0].upper(), params, value


def _zone(name: str, default: dt.tzinfo) -> dt.tzinfo:
    if not name:
        return default
    try:
        return ZoneInfo(_WINDOWS_TZ.get(name, name.lstrip("/")))
    except Exception:
        return default


def _parse_dt(value: str, params: Dict[str, str], default: dt.tzinfo) -> Optional[Tuple[dt.datetime, bool]]:
    """Повертає (момент із поясом, чи це цілоденна дата)."""
    value = value.strip()
    try:
        if re.fullmatch(r"\d{8}", value):
            return dt.datetime.strptime(value, "%Y%m%d").replace(tzinfo=default), True
        if re.fullmatch(r"\d{8}T\d{6}Z", value):
            return dt.datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc), False
        if re.fullmatch(r"\d{8}T\d{6}", value):
            tz = _zone(params.get("TZID", ""), default)
            return dt.datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=tz), False
    except ValueError:
        pass
    return None


def _month_day(year: int, month: int, day: int) -> Optional[int]:
    last = calendar.monthrange(year, month)[1]
    day = last + 1 + day if day < 0 else day
    return day if 1 <= day <= last else None


def _month_candidates(year: int, month: int, rule: Dict[str, str], start_day: int) -> List[int]:
    last = calendar.monthrange(year, month)[1]
    if rule.get("BYMONTHDAY"):
        found = [_month_day(year, month, int(x)) for x in rule["BYMONTHDAY"].split(",")]
        days = sorted({d for d in found if d})
    elif rule.get("BYDAY"):
        picked = set()
        for token in rule["BYDAY"].split(","):
            m = re.fullmatch(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)", token.strip().upper())
            if not m:
                continue
            all_days = [d for d in range(1, last + 1) if dt.date(year, month, d).weekday() == _WEEKDAYS[m.group(2)]]
            if m.group(1):
                n = int(m.group(1))
                if n and abs(n) <= len(all_days):
                    picked.add(all_days[n - 1 if n > 0 else n])
            else:
                picked.update(all_days)
        days = sorted(picked)
    else:
        days = [start_day] if start_day <= last else []
    if rule.get("BYSETPOS") and days:
        chosen = []
        for pos in (int(x) for x in rule["BYSETPOS"].split(",")):
            if pos and abs(pos) <= len(days):
                chosen.append(days[pos - 1 if pos > 0 else pos])
        days = sorted(set(chosen))
    return days


def _dates(rule: Dict[str, str], first: dt.date) -> Iterator[dt.date]:
    """Дати повторів за правилом, починаючи з first (час доби додається окремо, тож літній час не зсуває подію)."""
    freq = rule.get("FREQ", "")
    step = max(1, int(rule.get("INTERVAL", "1") or 1))
    if freq == "DAILY":
        only = {_WEEKDAYS[d[-2:]] for d in rule.get("BYDAY", "").upper().split(",") if d[-2:] in _WEEKDAYS}
        day = first
        while True:
            if not only or day.weekday() in only:
                yield day
            day += dt.timedelta(days=step)
    elif freq == "WEEKLY":
        days = sorted({_WEEKDAYS[d[-2:]] for d in rule.get("BYDAY", "").upper().split(",") if d[-2:] in _WEEKDAYS})
        days = days or [first.weekday()]
        week = first - dt.timedelta(days=first.weekday())
        while True:
            for wd in days:
                day = week + dt.timedelta(days=wd)
                if day >= first:
                    yield day
            week += dt.timedelta(weeks=step)
    elif freq == "MONTHLY":
        year, month = first.year, first.month
        while year < 9990:
            for d in _month_candidates(year, month, rule, first.day):
                day = dt.date(year, month, d)
                if day >= first:
                    yield day
            total = year * 12 + month - 1 + step
            year, month = divmod(total, 12)
            month += 1
    elif freq == "YEARLY":
        months = [int(x) for x in rule.get("BYMONTH", "").split(",") if x.strip().isdigit()] or [first.month]
        year = first.year
        while year < 9990:
            for month in sorted(months):
                for d in _month_candidates(year, month, rule, first.day):
                    day = dt.date(year, month, d)
                    if day >= first:
                        yield day
            year += step
    else:
        yield first


def _occurrences(ev: Dict[str, Any], since: dt.datetime, until: dt.datetime, tz: dt.tzinfo) -> List[dt.datetime]:
    start: dt.datetime = ev["start"]
    if not ev["rrule"]:
        moments = [start] + ev["rdates"]
    else:
        rule = dict(p.split("=", 1) for p in ev["rrule"].upper().split(";") if "=" in p)
        count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else 0
        end = None
        if rule.get("UNTIL"):
            parsed = _parse_dt(rule["UNTIL"], {}, start.tzinfo or tz)
            if parsed:
                end = parsed[0] + (dt.timedelta(days=1) if parsed[1] else dt.timedelta(0))
        moments, made = list(ev["rdates"]), 0
        for steps, day in enumerate(_dates(rule, start.date())):
            at = dt.datetime.combine(day, start.time(), tzinfo=start.tzinfo)
            made += 1
            if steps > _MAX_STEPS or at > until or (end and at > end) or (count and made > count):
                break
            if at >= since:
                moments.append(at)
    skip = {x.timestamp() for x in ev["exdates"]}
    return sorted({m for m in moments if since <= m <= until and m.timestamp() not in skip})


def parse_events(text: str, now: dt.datetime, tz: dt.tzinfo, days_ahead: int = 120) -> List[Dict[str, Any]]:
    """
    Майбутні події календаря, відсортовані за часом.
    Подія, що почалась менш ніж 30 хвилин тому, ще вважається актуальною; цілоденна видима весь свій день.
    """
    raw: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    depth = 0
    for line in _unfold(text):
        name, params, value = _split_line(line)
        if name == "BEGIN":
            if value.strip().upper() == "VEVENT":
                cur, depth = {"summary": "", "start": None, "all_day": False, "rrule": "", "uid": "",
                              "rdates": [], "exdates": [], "recur_id": None, "status": ""}, 0
            elif cur is not None:
                depth += 1  # VALARM та інші вкладені блоки мають власні SUMMARY/DTSTART
            continue
        if name == "END":
            if value.strip().upper() == "VEVENT":
                if cur and cur["start"]:
                    raw.append(cur)
                cur = None
            elif cur is not None:
                depth -= 1
            continue
        if cur is None or depth > 0:
            continue
        if name == "SUMMARY":
            cur["summary"] = _unescape(value)
        elif name == "UID":
            cur["uid"] = value.strip()
        elif name == "STATUS":
            cur["status"] = value.strip().upper()
        elif name == "RRULE":
            cur["rrule"] = value.strip()
        elif name == "DTSTART":
            parsed = _parse_dt(value, params, tz)
            if parsed:
                cur["start"], cur["all_day"] = parsed
        elif name == "RECURRENCE-ID":
            parsed = _parse_dt(value, params, tz)
            cur["recur_id"] = parsed[0] if parsed else None
        elif name in ("EXDATE", "RDATE"):
            key = "exdates" if name == "EXDATE" else "rdates"
            for piece in value.split(","):
                parsed = _parse_dt(piece, params, tz)
                if parsed:
                    cur[key].append(parsed[0])

    # Перенесене окреме повторення замінює своє місце в серії
    masters = {ev["uid"]: ev for ev in raw if ev["uid"] and not ev["recur_id"]}
    for ev in raw:
        if ev["recur_id"] and ev["uid"] in masters:
            masters[ev["uid"]]["exdates"].append(ev["recur_id"])

    since, until = now - dt.timedelta(minutes=30), now + dt.timedelta(days=days_ahead)
    today = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    out: List[Dict[str, Any]] = []
    for ev in raw:
        if ev["status"] == "CANCELLED":
            continue
        try:
            moments = _occurrences(ev, today if ev["all_day"] else since, until, tz)
        except (ValueError, OverflowError, KeyError):
            continue
        for at in moments[:60]:
            out.append({
                "uid": ev["uid"],
                "summary": ev["summary"] or "Подія без назви",
                "start": at.astimezone(tz),
                "all_day": ev["all_day"],
            })
    out.sort(key=lambda x: x["start"])
    return out
