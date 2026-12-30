"""Нагадування на лампі: приходять вчасно, один раз, переживають перезапуск і не губляться, коли лампа вимкнена."""
import asyncio
import datetime

import pytest

from app.core.lamp import MAIN_LAMP, for_lamp
from app.services import note_service as module
from app.services.bot_service import bot_service
from app.services.database_service import db_service
from app.services.note_service import KYIV, NoteService, moment_of, when_text
from app.services.routine_service import routine_service
from tests.test_claude_mcp import HERS, clean, client, fast, keys, online, queue, use  # noqa: F401


def kyiv(*parts):
    return datetime.datetime(*parts, tzinfo=KYIV).timestamp()


@pytest.fixture(autouse=True)
def day(monkeypatch, clean):  # noqa: F811
    """Середа, 6 січня 2027, 15:00."""
    db_service._get_conn().execute("DELETE FROM lamp_notes")
    db_service._get_conn().commit()
    clock = [kyiv(2027, 1, 6, 15, 0)]

    class Time:
        time = staticmethod(lambda: clock[0])
    monkeypatch.setattr(module, "time", Time)
    monkeypatch.setattr(type(routine_service), "is_quiet_hours_now", lambda _: False)
    return clock


@pytest.fixture()
def told(monkeypatch):
    said = []

    async def tell(self, text, admins_only=False):
        said.append((text, admins_only))
    monkeypatch.setattr(type(bot_service), "tell_lamp_people", tell)
    return said


def test_nearest_time():
    assert when_text(moment_of("18:00")) == "сьогодні о 18:00"
    assert when_text(moment_of("15:00")) == when_text(moment_of("09:05")).replace("09:05", "15:00") == "завтра о 15:00"
    assert when_text(moment_of("08:00", "2027-01-11")) == "пн, 11.01.2027 о 08:00"
    # літній час: той самий час на годиннику, а не та сама кількість годин
    assert moment_of("08:00", "2027-06-01") == datetime.datetime(2027, 6, 1, 5, 0, tzinfo=datetime.timezone.utc).timestamp()


def test_shown_once_and_on_time(day, told):
    online()
    NoteService().add(moment_of("18:00"), "Вимкнути духовку", "Нагадування")
    day[0] = kyiv(2027, 1, 6, 17, 59)
    asyncio.run(NoteService().show_due())
    assert not queue()
    day[0] = kyiv(2027, 1, 6, 18, 0)
    asyncio.run(NoteService().show_due())       # новий об'єкт, наче сервер перезапустився
    asyncio.run(NoteService().show_due())
    shown = [c for c in queue() if "msg" in c]
    assert [(c["sender"], c["msg"], "silent" in c) for c in shown] == [("Нагадування", "Вимкнути духовку", False)]


def test_silent_in_quiet_hours(day, monkeypatch, told):
    online()
    monkeypatch.setattr(type(routine_service), "is_quiet_hours_now", lambda _: True)
    NoteService().add(moment_of("23:30"), "Спати", "Нагадування")
    day[0] = kyiv(2027, 1, 6, 23, 30)
    asyncio.run(NoteService().show_due())
    assert queue()[-1]["silent"] is True


def test_lamp_that_is_off_tells_admin(day, told):
    NoteService().add(moment_of("18:00"), "Купити <хліб>", "Нагадування")
    day[0] = kyiv(2027, 1, 6, 18, 0)
    asyncio.run(NoteService().show_due())
    assert len(told) == 1 and "Купити &lt;хліб&gt;" in told[0][0] and told[0][1] is True


def test_loop_wakes_for_a_nearer_note(monkeypatch, told):
    monkeypatch.undo()
    db_service._get_conn().execute("DELETE FROM lamp_notes")
    online()
    now = module.time.time()

    async def run():
        service = NoteService()
        service.start()
        service.add(now + 500, "далеке", "Н")
        await asyncio.sleep(0.05)
        service.add(module.time.time() + 0.1, "близьке", "Н")
        await asyncio.sleep(0.4)
        service.stop()
    asyncio.run(run())
    assert [c["msg"] for c in queue() if "msg" in c][-1] == "близьке"
    assert [n["text"] for n in NoteService.list()] == ["далеке"]


def test_claude_sets_lists_and_cancels(client, keys):  # noqa: F811
    r = use(client, keys, "remind", text="Вимкнути  духовку", time="18:00")
    assert r["content"][0]["text"] == "Нагадаю сьогодні о 18:00: «Вимкнути духовку»"
    note_id = r["structuredContent"]["id"]
    assert r["structuredContent"]["at"] == "2027-01-06T18:00:00+02:00"
    assert f"Нагадування {note_id}: сьогодні о 18:00" in use(client, keys, "lamp_status")["content"][0]["text"]
    assert not use(client, keys, "cancel_reminder", id=note_id)["isError"]
    assert use(client, keys, "cancel_reminder", id=note_id)["isError"]
    assert not NoteService.list()


@pytest.mark.parametrize("args, why", [
    ({}, "або time"), ({"time": "18:00", "in_minutes": 5}, "або time"), ({"in_minutes": 5, "date": "2027-01-07"}, "time"),
    ({"time": "14:00", "date": "2027-01-06"}, "минув"), ({"time": "14:00", "date": "2027-02-31"}, "дати немає"), ({"time": "14:00", "date": "2029-01-01"}, "рік"),
])
def test_wrong_moment(client, keys, args, why):  # noqa: F811
    r = use(client, keys, "remind", text="x", **args)
    assert r["isError"] and why in r["content"][0]["text"]
    assert not NoteService.list()


def test_lamps_do_not_mix(client, keys, told):  # noqa: F811
    from app.services.lamp_service import lamp_service
    lamp_service._save({"id": HERS, "name": "Її лампа", "chip": "", "key_hash": "", "created_at": 2.0})
    r = use(client, keys, "remind", text="Привіт", time="18:00", lamp="Її лампа")
    assert not r["isError"] and not NoteService.list()
    assert use(client, keys, "cancel_reminder", id=r["structuredContent"]["id"])["isError"]
    db_service.delete_lamp(HERS)
    assert db_service.next_note_at() is None


def test_full_list(client, keys):  # noqa: F811
    for _ in range(module.MAX_NOTES):
        NoteService().add(moment_of("18:00"), "x", "Н")
    assert use(client, keys, "remind", text="x", time="18:00")["isError"]


def test_crash_is_told_once_an_hour(told):
    with for_lamp(MAIN_LAMP):
        db_service.set_setting(f"crash_told:{MAIN_LAMP}", 0)
        asyncio.run(bot_service.tell_crash("8.5.1<b>"))
        asyncio.run(bot_service.tell_crash("8.5.1"))
    assert len(told) == 1 and "8.5.1&lt;b&gt;" in told[0][0] and told[0][1] is True
