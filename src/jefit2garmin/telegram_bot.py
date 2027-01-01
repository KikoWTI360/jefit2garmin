"""Optional Telegram bot: asks which Garmin exercise a new Jefit exercise is, and reports failures.

The scheduler calls wait() between two runs, so nothing else is writing exercise_map.toml then.
It long-polls Telegram, which needs no open port. Only the chat linked with pair() is answered.
The messages are in Italian.

The bot token is part of every request's address, so the text of a `requests` error is never
logged or shown.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

from .clients.garmin import GarminClient, GarminError, GarminExerciseList
from .exercise_map import ExerciseMap, ExerciseMapError, words_match
from .settings import Settings

log = logging.getLogger(__name__)

RUN_NOW = 10  # wait()'s result when an exercise was mapped: sync without waiting any longer
POLL_S = 50  # how long Telegram holds a request open when there is nothing new
RETRY_S = 30  # pause after Telegram couldn't be reached
MORE_ANSWERS_S = 120  # after an answer, time for the other exercises before syncing
PAIR_S = 600
FAILURES_BEFORE_ALERT = 3  # other errors than a refused login often go away by themselves
MAX_BUTTONS = 6

# In the log's last error -> what to tell the user; these don't go away by themselves
ALERTS = (
    ("saved Garmin login", "L'accesso a Garmin è scaduto. Sul NAS, nella cartella del progetto:\n"
                           "docker compose run --rm cli --garmin-login"),
    ("check username and password", "Jefit rifiuta il login. Sul NAS, nella cartella del progetto:\n"
                                    "sh docker/jefit-login.sh\ndocker compose up -d"),
    ("JEFIT FORMAT CHANGED", "Jefit ha cambiato formato: il programma va aggiornato."),
)


class TelegramError(Exception):
    """Telegram refused a request or couldn't be reached. Never contains the token."""


class TelegramApi:
    def __init__(self, token: str) -> None:
        self._base = f"https://api.telegram.org/bot{token}/"

    def call(self, method: str, **params: Any) -> Any:
        try:
            response = requests.post(self._base + method, json=params, timeout=params.get("timeout", 0) + 15)
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise TelegramError(f"{method}: {type(exc).__name__}") from None  # its text has the token
        if not body.get("ok"):
            raise TelegramError(f"{method}: {body.get('error_code')} {body.get('description')}")
        return body["result"]


class State:
    """What the bot remembers, in state/telegram.json."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            data = {}
        self.chat_id: int | None = data.get("chat_id")
        self.offset: int = data.get("offset", 0)  # first update not handled yet
        self.asked: dict[str, int] = data.get("asked", {})  # exercise ID -> its latest message
        self.current: str | None = data.get("current")  # the exercise a typed name is for
        self.options: dict[str, list] = data.get("options", {})  # button -> [exercise ID, category, name]
        self.next_option: int = data.get("next_option", 1)
        self.failures: int = data.get("failures", 0)  # failed runs in a row
        self.alerted: bool = data.get("alerted", False)

    def save(self) -> None:
        data = {k: v for k, v in vars(self).items() if k != "path"}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".new")
        new.touch(mode=0o600)
        new.write_text(json.dumps(data), encoding="utf-8")
        os.replace(new, self.path)


def state_file(settings: Settings) -> Path:
    return settings.state_dir / "telegram.json"


# --- linking the chat ------------------------------------------------------------------------------


def pair(api: TelegramApi, state: State, out: Callable[[str], None] = print, seconds: float = PAIR_S) -> bool:
    """Link the chat that opens a one-time link; nobody else can know its code."""
    name = api.call("getMe")["username"]
    code = secrets.token_urlsafe(12)
    out(f"Apri questo link sul telefono e premi Avvia (vale {round(seconds / 60)} minuti):\n\n"
        f"  https://t.me/{name}?start={code}\n")
    deadline = time.monotonic() + seconds
    offset = 0
    while time.monotonic() < deadline:
        for update in api.call("getUpdates", offset=offset, timeout=min(POLL_S, 25)):
            offset = update["update_id"] + 1
            message = update.get("message") or {}
            chat = message.get("chat", {})
            given = (message.get("text") or "").removeprefix("/start ").strip()
            if chat.get("type") == "private" and secrets.compare_digest(given.encode(), code.encode()):
                state.chat_id, state.offset = chat["id"], offset
                state.asked, state.options, state.current = {}, {}, None
                state.save()
                api.call("sendMessage", chat_id=chat["id"], text=HELP)
                out("Collegato.")
                return True
    out("Tempo scaduto: nessuno ha aperto il link.")
    return False


HELP = ("Collegato a jefit2garmin.\n\n"
        "Ti scrivo quando un esercizio Jefit non ha un corrispondente su Garmin e quando il "
        "servizio si blocca.\n\n"
        "Per cambiare un abbinamento scrivi /cambia e parte del nome Jefit, ad esempio: /cambia fly")


# --- between two runs ------------------------------------------------------------------------------


class Bot:
    def __init__(self, api: TelegramApi, state: State, map_file: Path, garmin: GarminExerciseList) -> None:
        self.api, self.state, self.map_file, self.garmin = api, state, map_file, garmin
        self.changes = 0  # exercises mapped since the last run

    # -- messages out -----------------------------------------------------------------------

    def send(self, text: str, buttons: list[tuple[str, str]] = (), replace: int | None = None) -> int:
        """Send a message, or replace the text and buttons of one. Returns its ID."""
        params = {"chat_id": self.state.chat_id, "text": text,
                  "reply_markup": {"inline_keyboard": [[{"text": t, "callback_data": d}] for t, d in buttons]}}
        if replace is None:
            return self.api.call("sendMessage", **params)["message_id"]
        try:
            self.api.call("editMessageText", message_id=replace, **params)
        except TelegramError as exc:
            if "not modified" not in str(exc):
                return self.send(text, buttons)  # too old to edit
        return replace

    def unmapped(self) -> dict[str, str]:
        """Exercises waiting for an answer: ID -> Jefit name."""
        return {e.exercise_id: e.jefit_label for e in ExerciseMap(self.map_file).entries.values() if not e.category}

    def ask_about_new(self) -> None:
        waiting = self.unmapped()
        self.state.asked = {k: v for k, v in self.state.asked.items() if k in waiting}
        for exercise_id, label in waiting.items():
            if exercise_id not in self.state.asked:
                self.ask(exercise_id, label)
                self.state.save()

    def ask(self, exercise_id: str, label: str) -> None:
        found = self.search(label)
        text = (f"Esercizio da abbinare: {label}\n\n"
                + ("Scegli il nome Garmin" if found else "Non trovo nomi Garmin simili")
                + ", oppure scrivimi parte del nome in inglese (ad esempio: incline bench).")
        message = self.send(text, self.buttons(exercise_id, found))
        self.state.asked[exercise_id] = message
        self.state.current = exercise_id

    def buttons(self, exercise_id: str, found: list[tuple[str, str]]) -> list[tuple[str, str]]:
        out = []
        for category, name in found:
            key = str(self.state.next_option)
            self.state.next_option += 1
            self.state.options[key] = [exercise_id, category, name]
            out.append((self.display(category, name), f"o:{key}"))
        return [*out, ("Non inviarlo a Garmin", f"s:{exercise_id}")]

    def display(self, category: str, name: str) -> str:
        return self.garmin.display(category, name) if name else f"{category.replace('_', ' ').title()} (generico)"

    def search(self, text: str) -> list[tuple[str, str]]:
        """Garmin exercises for a name, best first, then the generic entry of their categories."""
        scored = sorted(((words_match(text, e.display), e) for e in self.garmin.all()),
                        key=lambda pair: (-pair[0], len(pair[1].display)))
        best = [e for score, e in scored[:MAX_BUTTONS] if score >= 0.4]
        categories = list(dict.fromkeys(e.category for e in best))
        by_name = [c for c in self.garmin.categories if words_match(text, c.replace("_", " ")) >= 0.4]
        generic = list(dict.fromkeys([*by_name[:2], *categories[:2]]))
        return [(e.category, e.name) for e in best] + [(c, "") for c in generic]

    def report_run(self, exit_code: int, last_error: str) -> None:
        """Tell the user once when runs start failing, and once when they work again."""
        state = self.state
        if exit_code == 0:
            if state.alerted:
                self.send("Il servizio funziona di nuovo.")
            state.failures, state.alerted = 0, False
        else:
            state.failures += 1
            advice = next((text for sign, text in ALERTS if sign in last_error), None)
            if not state.alerted and (advice or state.failures >= FAILURES_BEFORE_ALERT):
                self.send("Sincronizzazione ferma.\n\n" + (advice or f"Ultimo errore: {last_error[:300] or 'non noto'}"))
                state.alerted = True
        state.save()

    # -- messages in ------------------------------------------------------------------------

    def handle(self, update: dict) -> None:
        press, message = update.get("callback_query"), update.get("message")
        source = (press or {}).get("message") or message or {}
        if source.get("chat", {}).get("id") != self.state.chat_id:
            return  # a stranger: no answer
        if press:
            self.pressed(press.get("data") or "", source["message_id"])
            try:
                self.api.call("answerCallbackQuery", callback_query_id=press["id"])
            except TelegramError:
                pass  # only stops the button's spinner; refused when the press is old
        elif message.get("text"):
            self.typed(message["text"].strip(), (message.get("reply_to_message") or {}).get("message_id"))

    def pressed(self, data: str, message_id: int) -> None:
        kind, _, value = data.partition(":")
        if kind == "o" and value in self.state.options:
            self.choose(*self.state.options[value], message_id)
        elif kind == "s":
            self.choose(value, None, None, message_id)
        elif kind == "c" and (label := self.label(value)):
            self.ask(value, label)
        else:
            self.send("Questo pulsante non vale più. Scrivi /cambia e parte del nome Jefit.")

    def choose(self, exercise_id: str, category: str | None, name: str | None, message_id: int) -> None:
        """Write the answer to exercise_map.toml; no category = leave the exercise out."""
        label = self.label(exercise_id)
        if label is None or category and not self.garmin.is_valid(category, name):
            self.send("Abbinamento non più valido. Scrivi /cambia e parte del nome Jefit.")
            return
        ExerciseMap(self.map_file).set_mapping(exercise_id, label, category, name)
        log.info("mapped from Telegram: %s %s -> %s/%s", exercise_id, label, category, name)
        state = self.state
        state.options = {k: v for k, v in state.options.items() if v[0] != exercise_id}
        state.asked.pop(exercise_id, None)
        if state.current == exercise_id:
            state.current = next(reversed(state.asked), None)
        self.changes += 1
        result = self.display(category, name or "") if category else "non inviato a Garmin"
        self.send(f"{label} → {result}\n\nSalvato. Gli allenamenti recenti si aggiornano tra poco.",
                  [("Cambia", f"c:{exercise_id}")], replace=message_id)

    def typed(self, text: str, reply_to: int | None) -> None:
        if text.startswith("/cambia"):
            self.offer_change(text.removeprefix("/cambia").strip())
            return
        if text.startswith("/"):
            self.send(HELP)
            return
        exercise_id = next((k for k, v in self.state.asked.items() if v == reply_to), self.state.current)
        label = exercise_id and self.label(exercise_id)
        if not label:
            self.send("Nessun esercizio in attesa.\n\nPer cambiarne uno: /cambia e parte del nome Jefit.")
            return
        found = self.search(text)
        if not found:
            self.send(f"Nessun nome Garmin simile a \"{text[:60]}\". Prova in inglese, ad esempio: cable fly.")
            return
        self.state.asked[exercise_id] = self.send(f"Per {label} intendi:", self.buttons(exercise_id, found))
        self.state.current = exercise_id

    def offer_change(self, text: str) -> None:
        names = self.labels()
        found = [(label, f"c:{k}") for k, label in names.items() if text and text.lower() in label.lower()]
        if found:
            self.send("Quale cambio?", found[:10])
        else:
            self.send("Scrivi /cambia e parte del nome Jefit, ad esempio: /cambia fly" if not text
                      else f"Nessun esercizio Jefit con \"{text[:60]}\" tra quelli abbinati.")

    def labels(self) -> dict[str, str]:
        """Every exercise with a mapping: ID -> Jefit name, the user's own file first."""
        exercises = ExerciseMap(self.map_file)
        names = {e.exercise_id: e.jefit_label for e in exercises.entries.values()} | exercises.skipped
        return names | {e.exercise_id: e.jefit_label for e in exercises.builtin.values() if e.exercise_id not in names}

    def label(self, exercise_id: str) -> str | None:
        return self.labels().get(exercise_id)

    # -- the loop ---------------------------------------------------------------------------

    def listen(self, seconds: float) -> int:
        """Answer messages for this long, or less when a new mapping is ready to sync."""
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            try:
                updates = self.api.call("getUpdates", offset=self.state.offset, timeout=int(min(POLL_S, left)))
            except TelegramError as exc:
                log.warning("Telegram: %s", exc)
                time.sleep(min(RETRY_S, max(0, deadline - time.monotonic())))
                continue
            before = self.changes
            for update in updates:
                self.state.offset = update["update_id"] + 1
                try:
                    self.handle(update)
                except (TelegramError, ExerciseMapError) as exc:
                    log.warning("Telegram: %s", exc)
                self.state.save()
            if self.changes > before:
                if not self.unmapped():
                    return RUN_NOW
                deadline = min(deadline, time.monotonic() + MORE_ANSWERS_S)
        return RUN_NOW if self.changes else 0


def wait(settings: Settings, token: str, seconds: float, exit_code: int) -> int:
    """What the scheduler does between two runs. Never fails and never ends early without reason.

    Returns:
        RUN_NOW when an exercise was mapped, else 0.
    """
    end = time.monotonic() + seconds
    try:
        state = State(state_file(settings))
        if state.chat_id is not None:
            garmin = GarminClient(None, None, settings.garmin_token_dir, cache_dir=settings.state_dir,
                                  max_cache_age=settings.cache_max_age).exercise_list()
            bot = Bot(TelegramApi(token), state, settings.exercise_map_file, garmin)
            for step in (lambda: bot.report_run(exit_code, last_error(settings.log_dir)), bot.ask_about_new):
                try:
                    step()
                except (TelegramError, ExerciseMapError) as exc:
                    log.warning("Telegram: %s", exc)  # tried again after the next run
            return bot.listen(end - time.monotonic())
    except (GarminError, ExerciseMapError) as exc:
        log.warning("Telegram bot paused until the next run: %s", exc)
    except Exception:
        log.exception("Telegram bot paused until the next run")
    time.sleep(max(0, end - time.monotonic()))
    return 0


def last_error(log_dir: Path) -> str:
    """The last run's last error in the log, without its time and logger name."""
    try:
        lines = (log_dir / "jefit2garmin.log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        if found := re.match(r"\S+ \S+ ERROR\s+\S+: (.*)", line):
            return found[1]
        if ": === jefit2garmin" in line:  # where the run started
            break
    return ""
