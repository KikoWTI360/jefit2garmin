"""The Telegram bot, with Telegram replaced by a fake. Nothing goes over the network."""

import tomllib
from datetime import datetime, timezone

import pytest
import requests

from jefit2garmin import telegram_bot as tb
from jefit2garmin.clients.garmin import GarminExercise, GarminExerciseList
from jefit2garmin.exercise_map import TEMPLATE, ExerciseMap, ExerciseMapError

ME, NEW, FLY = 42, "d_000000000178", "d_000000000045"
NAMES = {
    "BENCH_PRESS": {"INCLINE_DUMBBELL_BENCH_PRESS": "Incline Dumbbell Bench Press",
                    "BARBELL_BENCH_PRESS": "Barbell Bench Press"},
    "FLYE": {"CABLE_CROSSOVER": "Cable Crossover", "DUMBBELL_FLYE": "Dumbbell Fly"},
}
GARMIN = GarminExerciseList(
    {c: {n: GarminExercise(c, n, d, (), ()) for n, d in names.items()} for c, names in NAMES.items()},
    datetime.now(timezone.utc))


class FakeApi:
    def __init__(self, *batches):
        self.batches, self.sent, self.next_id = list(batches), [], 100

    def call(self, method, **params):
        if method == "getUpdates":
            return self.batches.pop(0) if self.batches else []
        if method == "getMe":
            return {"username": "prova_bot"}
        self.sent.append((method, params))
        self.next_id += 1
        return {"message_id": self.next_id}

    def texts(self):
        return [p["text"] for _, p in self.sent if "text" in p]

    def buttons(self):
        markup = [p for _, p in self.sent if "reply_markup" in p][-1]["reply_markup"]
        return {b["text"]: b["callback_data"] for row in markup["inline_keyboard"] for b in row}


def press(data, chat=ME, message=101, update=1):
    return {"update_id": update, "callback_query": {
        "id": "x", "data": data, "message": {"message_id": message, "chat": {"id": chat}}}}


def text(words, chat=ME, update=1, reply_to=None):
    message = {"text": words, "chat": {"id": chat, "type": "private"}}
    if reply_to:
        message["reply_to_message"] = {"message_id": reply_to}
    return {"update_id": update, "message": message}


@pytest.fixture
def map_file(tmp_path):
    path = tmp_path / "exercise_map.toml"
    path.write_text(TEMPLATE.replace("[exercises]\n", "[exercises]\n# mia nota\n"
                                     f'{FLY} = {{ jefit = "Machine Fly", category = "FLYE", name = "" }}\n', 1)
                    + f'\n{NEW} = {{ jefit = "Machine Incline Chest Press", category = "", name = "" }}\n',
                    encoding="utf-8")
    return path


@pytest.fixture
def bot(tmp_path, map_file):
    state = tb.State(tmp_path / "state" / "telegram.json")
    state.chat_id = ME
    return tb.Bot(FakeApi(), state, map_file, GARMIN)


def mapping(path, exercise_id=NEW):
    return ExerciseMap(path, builtin={}).garmin_exercise_for(exercise_id)


def test_new_exercise_is_asked_once_and_a_button_maps_it(bot, map_file):
    before = map_file.read_text()
    bot.ask_about_new()
    bot.ask_about_new()
    assert len(bot.api.texts()) == 1 and "Machine Incline Chest Press" in bot.api.texts()[0]
    bot.api.batches = [[press(bot.api.buttons()["Incline Dumbbell Bench Press"])]]
    assert bot.listen(60) == tb.RUN_NOW
    assert mapping(map_file) == ("BENCH_PRESS", "INCLINE_DUMBBELL_BENCH_PRESS")
    assert len([a for a, b in zip(before.splitlines(), map_file.read_text().splitlines()) if a != b]) == 1
    assert bot.state.options == {} and bot.state.asked == {}


def test_typed_name_and_generic_entry(bot, map_file):
    bot.ask_about_new()
    bot.handle(text("bench"))
    bot.handle(press(bot.api.buttons()["Bench Press (generico)"]))
    assert mapping(map_file) == ("BENCH_PRESS", None)


def test_reply_picks_the_exercise_it_answers(bot, map_file):
    bot.ask(FLY, "Machine Fly")
    first = bot.state.asked[FLY]
    bot.ask(NEW, "Machine Incline Chest Press")
    bot.handle(text("crossover", reply_to=first))
    bot.handle(press(bot.api.buttons()["Cable Crossover"]))
    assert mapping(map_file, FLY) == ("FLYE", "CABLE_CROSSOVER") and mapping(map_file) is None


def test_leave_out_then_change_again(bot, map_file):
    bot.ask_about_new()
    bot.handle(press(bot.api.buttons()["Non inviarlo a Garmin"]))
    assert tomllib.loads(map_file.read_text())["skip"] == {NEW: "Machine Incline Chest Press"}
    bot.handle(press(bot.api.buttons()["Cambia"]))
    bot.handle(press(bot.api.buttons()["Incline Dumbbell Bench Press"]))
    assert mapping(map_file) == ("BENCH_PRESS", "INCLINE_DUMBBELL_BENCH_PRESS")
    assert tomllib.loads(map_file.read_text())["skip"] == {}


def test_change_a_builtin_mapping(bot, map_file):
    bot.handle(text("/cambia barbell bench press"))
    bot.handle(press(bot.api.buttons()["Barbell Bench Press"]))
    bot.handle(press(bot.api.buttons()["Incline Dumbbell Bench Press"]))
    assert mapping(map_file, "d_000000000002") == ("BENCH_PRESS", "INCLINE_DUMBBELL_BENCH_PRESS")


def test_strangers_are_ignored(bot, map_file):
    bot.ask_about_new()
    data, sent = bot.api.buttons()["Incline Dumbbell Bench Press"], len(bot.api.sent)
    bot.handle(press(data, chat=7))
    bot.handle(text("bench", chat=7))
    assert len(bot.api.sent) == sent and mapping(map_file) is None


def test_old_button_and_unknown_text(bot, map_file):
    bot.ask_about_new()
    bot.handle(press("o:999"))
    assert "non vale più" in bot.api.texts()[-1]
    bot.handle(text("zzz"))
    assert "Nessun nome" in bot.api.texts()[-1] and mapping(map_file) is None


def test_refused_login_is_reported_once_other_errors_after_three(bot):
    for _ in range(3):
        bot.report_run(2, "login: the saved Garmin login is missing, expired or refused (x)")
    assert len(bot.api.texts()) == 1 and "--garmin-login" in bot.api.texts()[0]
    bot.report_run(0, "")
    assert "di nuovo" in bot.api.texts()[-1]
    for n in range(3):
        bot.report_run(2, "timeout")
        assert len(bot.api.texts()) == (3 if n == 2 else 2)


def test_state_survives_a_restart(bot):
    bot.ask_about_new()
    again = tb.State(bot.state.path)
    assert vars(again) == vars(bot.state)
    assert bot.state.path.stat().st_mode & 0o777 == 0o600


def test_pairing_needs_the_code(tmp_path, monkeypatch):
    monkeypatch.setattr(tb.secrets, "token_urlsafe", lambda n: "CODICE")
    state = tb.State(tmp_path / "telegram.json")
    assert not tb.pair(FakeApi([text("/start"), text("/start altro", chat=7)]), state, lambda s: None, seconds=0.2)
    assert state.chat_id is None
    assert tb.pair(FakeApi([text("/start altro", chat=7)], [text("/start CODICE", update=5)]), state, lambda s: None)
    assert tb.State(state.path).chat_id == ME and state.offset == 6


def test_token_is_never_in_an_error(monkeypatch):
    def fail(url, **_):
        raise requests.ConnectionError(f"no route to {url}")
    monkeypatch.setattr(requests, "post", fail)
    with pytest.raises(tb.TelegramError) as exc:
        tb.TelegramApi("123:SEGRETO").call("getMe")
    assert "SEGRETO" not in str(exc.value) and exc.value.__suppress_context__


def test_last_error_is_from_the_last_run_only(tmp_path):
    log = tmp_path / "jefit2garmin.log"
    old = ("2027-01-01 10:00:00 INFO    jefit2garmin.cli: === jefit2garmin 1.1.1: (no options)\n"
           "2027-01-01 10:00:01 ERROR   jefit2garmin.cli: auth/login: boom\nTraceback\n")
    log.write_text(old)
    assert tb.last_error(tmp_path) == "auth/login: boom"
    log.write_text(old + "2027-01-01 10:15:00 INFO    jefit2garmin.cli: === jefit2garmin 1.1.1: (no options)\n")
    assert tb.last_error(tmp_path) == ""


def test_unreadable_result_leaves_the_file_alone(map_file):
    exercises = ExerciseMap(map_file, builtin={})
    map_file.write_text(map_file.read_text().replace("[skip]", ""))
    before = map_file.read_text()
    with pytest.raises(ExerciseMapError):
        exercises.set_mapping(NEW, "Machine Incline Chest Press", None, None)
    assert map_file.read_text() == before
