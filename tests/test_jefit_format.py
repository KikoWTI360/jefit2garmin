"""A Jefit response in an unexpected format is an error, never "no workouts". Offline."""

import copy
from datetime import date
from zoneinfo import ZoneInfo

import pytest

from jefit2garmin.clients.jefit import JefitClient, JefitError

ROME = ZoneInfo("Europe/Rome")
DAY = date(2026, 10, 12)
SESSION = {
    "id": 5, "date": 1791820800, "total_time": 3600, "unit_system": "metric",  # 2026-10-12 16:00 UTC
    "logs": [{"exercise_id": "d_000000000026", "record_type": "weight_and_reps",
              "log_sets": [{"index": 0, "date": 1791821000, "reps": 10, "weight": 30}]}],
}


def client(body) -> JefitClient:
    c = JefitClient("u", "p")
    c._user_id = 1
    c._get_json = lambda path, params=None: body
    return c


def test_reads_the_known_format():
    assert client({"data": [{"date": "2026-10-12", "has_logs": True}, {"date": "2026-10-13", "has_logs": False}]}
                  ).workout_dates(ROME) == [DAY]
    [session] = client({"data": [SESSION]}).sessions_on(DAY, ROME)
    assert session.logs[0].sets[0].weight == 30


def test_an_empty_calendar_is_not_an_error():
    assert client({"data": []}).workout_dates(ROME) == []


@pytest.mark.parametrize("body", [
    {}, {"data": None}, {"data": {}}, {"days": []},
    {"data": [{"date": "2026-10-12", "hasLogs": True}]},
    {"data": [{"day": "2026-10-12", "has_logs": True}]},
    {"data": ["2026-10-12"]},
])
def test_unexpected_calendar(body):
    with pytest.raises(JefitError, match="expected format"):
        client(body).workout_dates(ROME)


@pytest.mark.parametrize("path", [
    ("id",), ("date",), ("logs",), ("unit_system",),
    ("logs", 0, "exercise_id"), ("logs", 0, "record_type"), ("logs", 0, "log_sets"),
    ("logs", 0, "log_sets", 0, "reps"), ("logs", 0, "log_sets", 0, "weight"),
])
def test_a_missing_session_field(path):
    session = copy.deepcopy(SESSION)
    parent = session
    for key in path[:-1]:
        parent = parent[key]
    del parent[path[-1]]
    with pytest.raises(JefitError, match="expected format"):
        client({"data": [session]}).sessions_on(DAY, ROME)


def test_the_failure_is_logged(caplog):
    with pytest.raises(JefitError):
        client({}).workout_dates(ROME)
    assert "JEFIT FORMAT CHANGED in calendar" in caplog.text
