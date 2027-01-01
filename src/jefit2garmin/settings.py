"""Settings from config.toml and the environment, and the options given on the command line.

Users edit config.toml, never this file; the first run creates it from CONFIG_TEMPLATE below.
Environment variables (see ENV_KEYS) win over config.toml, which can then be left out: that is
how the Docker setup works. The Garmin password is deliberately not read from the environment:
without one in config.toml only saved login tokens are used (see GarminClient.login).
The folder config.toml is in (userdata/ by default) holds everything of the user's:

    userdata/
      config.toml          the user's settings
      exercise_map.toml    the user's exercise mapping
      logs/                jefit2garmin.log, rotated at 1 MB (kept by --reset)
      state/               the app's own files; --reset deletes this folder
        sync_state.db, garmin_exercises.md, jefit_cache.json, garmin_cache.json, garmin_tokens/
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# What a new config.toml starts as (written by the first run).
CONFIG_TEMPLATE = """\
# jefit2garmin settings. Fill in your Jefit and Garmin logins; everything else is optional.
# This file holds your passwords: keep it private (userdata/ is kept out of git).

# Time zone for activities jefit2garmin creates in Garmin Connect.
time_zone = "America/Los_Angeles"

# Optional: cached copies of the Jefit and Garmin exercise lists and your Jefit routines are
# downloaded again once older than this many days. Remove the # to change it.
# cache_max_days = 30

[jefit]
username = ""
password = ""

[garmin]
email = ""
password = ""

# --- Optional. Remove the # in front of a line to change it from the default shown. ---

[sync]
# Days looked at on a run without --date/--since/--until.
# window_days = 28

# Minutes to wait after a workout ends before syncing it.
# sync_delay_minutes = 120

# Never sync workouts before this day on a run without --date/--since/--until/--latest.
# not_before = 2026-01-01

# Create an activity in Garmin Connect when the watch recorded none. Off by default: the
# workout waits for the watch's activity.
# create_activities = false

# With create_activities: hours to wait for the watch before creating an activity.
# create_after_hours = 24

# Ask before one run creates more activities than this (--yes skips the question).
# confirm_creates_over = 5

# Name given to activities jefit2garmin creates.
# activity_name = "Strength"
"""

# The optional [sync] keys and the type each must have. Defaults are on Settings below.
SYNC_KEYS = {"window_days": int, "sync_delay_minutes": int, "not_before": date, "create_activities": bool,
             "create_after_hours": int, "confirm_creates_over": int, "activity_name": str}
KINDS = {int: "a whole number", str: "text in quotes", bool: "true or false", date: "a date (YYYY-MM-DD)"}

# Environment variable -> (section, key) in config.toml; section "" is the top level.
ENV_KEYS = {
    "JEFIT_USERNAME": ("jefit", "username"),
    "JEFIT_PASSWORD": ("jefit", "password"),
    "TIME_ZONE": ("", "time_zone"),
    "SYNC_DELAY_MINUTES": ("sync", "sync_delay_minutes"),
    "SYNC_WINDOW_DAYS": ("sync", "window_days"),
    "SYNC_NOT_BEFORE": ("sync", "not_before"),
}


def _add_environment(data: dict, env: Mapping[str, str]) -> None:
    """Put the ENV_KEYS that are set (and not empty) into `data`, as if config.toml had them."""
    for variable, (section, key) in ENV_KEYS.items():
        value: str | int | date = env.get(variable, "").strip()
        if not value:
            continue
        kind = SYNC_KEYS[key] if section == "sync" else str
        try:
            value = date.fromisoformat(value) if kind is date else kind(value)
        except ValueError:
            raise ValueError(f"{variable} must be {KINDS[kind]}, not {value!r}") from None
        (data.setdefault(section, {}) if section else data)[key] = value


@dataclass(frozen=True)
class Settings:
    """Everything read from config.toml and the environment."""

    jefit_username: str
    jefit_password: str
    garmin_email: str | None  # None: only saved login tokens are used
    garmin_password: str | None
    time_zone: ZoneInfo
    data_dir: Path  # the folder config.toml is in (userdata/)
    cache_max_days: int = 30  # cached exercise lists and routines older than this are downloaded again

    # [sync] in config.toml; these are the defaults when a key is left out
    window_days: int = 28  # days looked at on every run
    sync_delay_minutes: int = 120  # a workout is synced only this long after it ended
    not_before: date | None = None  # a run without date options leaves older workouts alone
    create_activities: bool = False  # create an activity when the watch recorded none
    create_after_hours: int = 24  # give the watch this long to sync before creating an activity
    confirm_creates_over: int = 5  # ask before a run creates more activities than this
    activity_name: str = "Strength"  # name of activities the app creates

    @classmethod
    def load(cls, config_file: Path, env: Mapping[str, str] = os.environ) -> Settings:
        """Read config.toml (if there is one) and the environment.

        Raises:
            ValueError: A setting is missing or wrong; the message names it.
        """
        data = tomllib.loads(config_file.read_text(encoding="utf-8-sig")) if config_file.exists() else {}
        _add_environment(data, env)
        if not all(str(data.get("jefit", {}).get(key, "")).strip() for key in ("username", "password")):
            raise ValueError("fill in your Jefit username and password: JEFIT_USERNAME and JEFIT_PASSWORD "
                             f"in the environment (.env), or under [jefit] in {config_file}")
        garmin = data.get("garmin", {})
        if not all(str(garmin.get(key, "")).strip() for key in ("email", "password")):
            garmin = {"email": None, "password": None}  # only saved login tokens
        if "time_zone" not in data:
            raise ValueError(f"set TIME_ZONE in the environment, or time_zone in {config_file}")
        try:
            time_zone = ZoneInfo(data["time_zone"])
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone {data['time_zone']!r} (example: Europe/Rome)") from exc
        cache_max_days = data.get("cache_max_days", cls.cache_max_days)
        if not isinstance(cache_max_days, int) or isinstance(cache_max_days, bool) or cache_max_days < 0:
            raise ValueError(f"{config_file}: cache_max_days must be a whole number of 0 or more, not {cache_max_days!r}")

        sync = data.get("sync", {})
        for key, value in sync.items():
            if key not in SYNC_KEYS:
                raise ValueError(f"{config_file}: unknown setting [sync] {key} (known: {', '.join(SYNC_KEYS)})")
            if type(value) is not SYNC_KEYS[key]:  # exact: True is an int, a datetime is a date
                raise ValueError(f"{config_file}: [sync] {key} must be {KINDS[SYNC_KEYS[key]]}, not {value!r}")
            if value == "" or isinstance(value, int) and value < 0:
                raise ValueError(f"{config_file}: [sync] {key} can't be {value!r}")

        return cls(
            jefit_username=data["jefit"]["username"],
            jefit_password=data["jefit"]["password"],
            garmin_email=garmin["email"],
            garmin_password=garmin["password"],
            time_zone=time_zone,
            data_dir=config_file.resolve().parent,
            cache_max_days=cache_max_days,
            **sync,
        )

    @property
    def sync_delay(self) -> timedelta:
        return timedelta(minutes=self.sync_delay_minutes)

    @property
    def create_after(self) -> timedelta:
        return timedelta(hours=self.create_after_hours)

    @property
    def cache_max_age(self) -> timedelta:
        return timedelta(days=self.cache_max_days)

    # The user's files, next to config.toml
    @property
    def exercise_map_file(self) -> Path:
        return self.data_dir / "exercise_map.toml"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"  # kept by --reset

    # The app's own files; --reset deletes this whole folder
    @property
    def state_dir(self) -> Path:
        return self.data_dir / "state"

    @property
    def sync_state_file(self) -> Path:
        return self.state_dir / "sync_state.db"

    @property
    def garmin_reference_file(self) -> Path:
        return self.state_dir / "garmin_exercises.md"

    @property
    def garmin_token_dir(self) -> Path:
        return self.state_dir / "garmin_tokens"


@dataclass(frozen=True)
class Options:
    """What the command line asked for."""

    since: date | None = None  # first day to sync; None with `until` None = the default window
    until: date | None = None  # last day to sync
    latest: bool = False  # only the most recent Jefit workout
    no_wait: bool = False  # don't wait sync_delay_minutes after a workout
    dry_run: bool = False  # show what would change; write nothing to Garmin or the sync record
    assume_yes: bool = False  # don't ask before creating many activities
    overwrite_garmin_edits: bool = False  # replace sets even if they were edited in Garmin Connect
    refresh_caches: bool = False  # download the exercise lists and routines again, whatever their age
