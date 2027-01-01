"""Settings from the environment, and Garmin logins with saved tokens only. Offline."""

from datetime import date, timedelta

import pytest
from garminconnect import GarminConnectAuthenticationError, GarminConnectTooManyRequestsError
from garminconnect.client import Client

from jefit2garmin import cli
from jefit2garmin.clients import garmin
from jefit2garmin.clients.garmin import GarminClient, GarminError, GarminLoginNeededError
from jefit2garmin.settings import CONFIG_TEMPLATE, Settings

ENV = {"JEFIT_USERNAME": "u", "JEFIT_PASSWORD": "p", "TIME_ZONE": "Europe/Rome"}


def test_environment_alone_is_enough(tmp_path):
    s = Settings.load(tmp_path / "config.toml", {**ENV, "SYNC_DELAY_MINUTES": "45", "SYNC_NOT_BEFORE": "2027-01-01",
                                                 "SYNC_WINDOW_DAYS": ""})
    assert (s.sync_delay, s.not_before, s.window_days) == (timedelta(minutes=45), date(2027, 1, 1), 28)
    assert str(s.time_zone) == "Europe/Rome"
    assert s.garmin_password is None
    assert not s.create_activities


def test_defaults(tmp_path):
    assert Settings.load(tmp_path / "config.toml", ENV).sync_delay == timedelta(minutes=120)


def test_environment_wins_over_the_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG_TEMPLATE.replace('username = ""', 'username = "other"'), encoding="utf-8")
    s = Settings.load(path, ENV)
    assert (s.jefit_username, str(s.time_zone)) == ("u", "Europe/Rome")


@pytest.mark.parametrize("change", [
    {"JEFIT_PASSWORD": ""}, {"TIME_ZONE": ""}, {"TIME_ZONE": "Europe/Roma"},
    {"SYNC_DELAY_MINUTES": "2h"}, {"SYNC_DELAY_MINUTES": "-1"}, {"SYNC_NOT_BEFORE": "1/1/2027"},
])
def test_wrong_settings_are_reported(tmp_path, change):
    with pytest.raises(ValueError):
        Settings.load(tmp_path / "config.toml", {**ENV, **change})


@pytest.fixture
def no_password_login(monkeypatch):
    """Fail the test if the library starts a login with password."""
    monkeypatch.setattr(Client, "login", lambda *a, **k: pytest.fail("tried a login with password"))


def test_missing_tokens_ask_for_a_new_login(tmp_path, no_password_login):
    with pytest.raises(GarminLoginNeededError, match="--garmin-login"):
        GarminClient(None, None, tmp_path / "tokens").login()


def test_refused_tokens_ask_for_a_new_login(tmp_path, no_password_login, monkeypatch):
    monkeypatch.setattr(Client, "load", lambda self, path: None)

    def refused(self):
        raise GarminConnectAuthenticationError("401")

    monkeypatch.setattr(garmin.Garmin, "_load_profile_and_settings", refused)
    with pytest.raises(GarminLoginNeededError):
        GarminClient(None, None, tmp_path / "tokens").login()


def test_a_rate_limited_login_is_not_repeated(tmp_path, monkeypatch):
    calls = []

    def limited(self, tokenstore):
        calls.append(tokenstore)
        raise GarminConnectTooManyRequestsError("429")

    monkeypatch.setattr(garmin.Garmin, "login", limited)
    with pytest.raises(GarminError):
        GarminClient("e", "p", tmp_path / "tokens").login()
    assert len(calls) == 1


def test_garmin_login_needs_a_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", open("/dev/null"))
    assert cli.main(["--config", str(tmp_path / "config.toml"), "--garmin-login"]) == 2
    assert "needs a terminal" in capsys.readouterr().err


def test_garmin_login_stores_no_password(tmp_path, monkeypatch):
    monkeypatch.setattr(garmin.Garmin, "login", lambda self, tokenstore: None)
    config = tmp_path / "config.toml"
    assert cli.garmin_login(config, ask=lambda _: "me@example.com", ask_secret=lambda _: "s3cret-value") == 0
    assert not any(b"s3cret-value" in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


def test_garmin_login_with_nothing_typed_is_not_sent(tmp_path, monkeypatch):
    monkeypatch.setattr(garmin.Garmin, "login", lambda *a: pytest.fail("tried to log in"))
    assert cli.garmin_login(tmp_path / "config.toml", ask=lambda _: "me@example.com", ask_secret=lambda _: "") == 2


def test_garmin_login_logs_why_it_failed(tmp_path, monkeypatch):
    def refused(self, tokenstore):
        raise GarminConnectAuthenticationError("401 Unauthorized")

    monkeypatch.setattr(garmin.Garmin, "login", refused)
    assert cli.garmin_login(tmp_path / "config.toml", ask=lambda _: "me@example.com", ask_secret=lambda _: "s3cret") == 2
    logged = (tmp_path / "logs" / "jefit2garmin.log").read_text(encoding="utf-8")
    assert "401 Unauthorized" in logged and "s3cret" not in logged
