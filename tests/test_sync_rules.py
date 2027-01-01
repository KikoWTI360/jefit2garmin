"""What a run does with a workout: waiting, never creating, and what a dry run shows. Offline."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from jefit2garmin.app import Action, App
from jefit2garmin.clients.garmin import Activity, GarminExercise, GarminExerciseList, GarminLoginNeededError
from jefit2garmin.clients.jefit import Exercise, JefitExerciseList, _session
from jefit2garmin.settings import Options, Settings

NOW = datetime.now(timezone.utc).replace(microsecond=0)
BENCH = "d_000000000026"


def jefit_session(ended: datetime, session_id: int = 1):
    """A half-hour workout: two bench press sets of 10 x 30 kg.

    Jefit sends pounds (66.1387) even though the account is metric.
    """
    start = ended - timedelta(minutes=30)
    sets = [{"index": i, "date": int(t.timestamp()), "reps": 10, "weight": 66.1387}
            for i, t in enumerate((start + timedelta(minutes=5), ended))]
    return _session({
        "id": session_id, "date": int(start.timestamp()), "total_time": 1800, "unit_system": "metric",
        "logs": [{"exercise_id": BENCH, "record_type": "weight_and_reps", "log_sets": sets}],
    })


class FakeJefit:
    def __init__(self, sessions, zone=ZoneInfo("Europe/Rome")):
        self.by_day = {}
        for s in sessions:
            self.by_day.setdefault(s.started_at.astimezone(zone).date(), []).append(s)

    def workout_dates(self, tz):
        return sorted(self.by_day)

    def sessions_on(self, day, tz):
        return self.by_day[day]

    def exercise_list(self):
        bench = Exercise(BENCH, "Dumbbell Bench Press", "weight_and_reps", (), (), (), {})
        return JefitExerciseList({BENCH: bench}, NOW)

    def exercise(self, exercise_id, seen_at=None):
        return self.exercise_list().get(exercise_id)


class FakeGarmin:
    """Any call that isn't here (create, delete) fails the test."""

    logged_in = True

    def __init__(self, activities):
        self.activities = activities
        self.sets = {a.id: [{"setType": "ACTIVE"}, {"setType": "REST"}] for a in activities}
        self.written = []

    def exercise_list(self, refresh=False):
        bench = GarminExercise("BENCH_PRESS", "DUMBBELL_BENCH_PRESS", "Dumbbell Bench Press", (), ())
        return GarminExerciseList({"BENCH_PRESS": {bench.name: bench}}, datetime.now(timezone.utc))

    def strength_activities(self, start, end):
        return self.activities

    def exercise_sets(self, activity_id):
        return self.sets[activity_id]

    def replace_exercise_sets(self, activity_id, sets):
        self.written.append((activity_id, sets))


def watch_activity(ended: datetime, activity_id: int = 77) -> Activity:
    start = ended - timedelta(minutes=35)
    return Activity(activity_id, "Strength", "strength_training", start, 35 * 60, {"averageHR": 120.0})


def run(tmp_path, sessions, activities, options=Options(), **settings):
    lines = []
    app = App(
        Settings("u", "p", None, None, ZoneInfo("Europe/Rome"), tmp_path, **settings),
        options, out=lines.append, ask=lambda _: pytest.fail("asked a question"),
    )
    app.jefit, app.garmin = FakeJefit(sessions), FakeGarmin(activities)
    app.exercise_map.builtin = {BENCH: app.exercise_map.builtin[BENCH]}
    report = app.run()
    return report, app.garmin, "\n".join(lines)


def test_waits_120_minutes_after_the_end_of_the_workout(tmp_path):
    ended = NOW - timedelta(minutes=110)
    report, garmin, out = run(tmp_path, [jefit_session(ended)], [watch_activity(ended)])
    assert report.counts == {Action.WAIT: 1}
    assert not garmin.written
    assert "120 minutes after the end" in out


def test_syncs_once_the_wait_is_over(tmp_path):
    ended = NOW - timedelta(minutes=121)
    report, garmin, _ = run(tmp_path, [jefit_session(ended)], [watch_activity(ended)])
    assert report.counts == {Action.UPDATE: 1}
    assert [activity_id for activity_id, _ in garmin.written] == [77]


def test_wait_can_be_configured_and_skipped(tmp_path):
    ended = NOW - timedelta(minutes=20)
    sessions, activities = [jefit_session(ended)], [watch_activity(ended)]
    assert run(tmp_path / "a", sessions, activities, sync_delay_minutes=10)[0].counts == {Action.UPDATE: 1}
    assert run(tmp_path / "b", sessions, activities, Options(no_wait=True))[0].counts == {Action.UPDATE: 1}


def test_never_creates_an_activity_however_old_the_workout_is(tmp_path):
    ended = NOW - timedelta(days=10)
    report, garmin, out = run(tmp_path, [jefit_session(ended)], [])
    assert report.counts == {Action.WAIT: 1}
    assert not garmin.written
    assert "nothing created" in out


def test_dry_run_shows_target_exercises_reps_and_weights_and_writes_nothing(tmp_path):
    ended = NOW - timedelta(days=1)
    report, garmin, out = run(tmp_path, [jefit_session(ended)], [watch_activity(ended)], Options(dry_run=True))
    assert report.counts == {Action.UPDATE: 1}
    assert not garmin.written
    assert "(77)" in out and "average heart rate 120" in out
    assert "would replace the 1 sets" in out
    assert "BENCH_PRESS/DUMBBELL_BENCH_PRESS" in out
    assert "10 reps x 30 kg, 10 reps x 30 kg" in out


def test_latest_takes_only_the_last_workout(tmp_path):
    first, last = NOW - timedelta(days=5), NOW - timedelta(days=2)
    _, garmin, _ = run(tmp_path, [jefit_session(first, 1), jefit_session(last, 2)],
                       [watch_activity(first, 71), watch_activity(last, 72)], Options(latest=True))
    assert [activity_id for activity_id, _ in garmin.written] == [72]


def test_not_before_leaves_older_workouts_alone(tmp_path):
    first, last = NOW - timedelta(days=5), NOW - timedelta(days=2)
    limit = (last - timedelta(days=1)).date()
    _, garmin, _ = run(tmp_path, [jefit_session(first, 1), jefit_session(last, 2)],
                       [watch_activity(first, 71), watch_activity(last, 72)], not_before=limit)
    assert [activity_id for activity_id, _ in garmin.written] == [72]


def test_lost_garmin_login_stops_the_run(tmp_path, monkeypatch):
    def refused(self, *_):
        raise GarminLoginNeededError("write exercise sets: expired")

    monkeypatch.setattr(FakeGarmin, "replace_exercise_sets", refused)
    ended = NOW - timedelta(days=1)
    with pytest.raises(GarminLoginNeededError):
        run(tmp_path, [jefit_session(ended)], [watch_activity(ended)])


@pytest.fixture(autouse=True)
def make_folders(tmp_path):
    for name in "ab":
        (tmp_path / name).mkdir()
