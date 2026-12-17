"""Tests of GameTracker._tracking_loop with a fake database and fake processes."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from recap_reloaded.database.database import DatabaseError
from recap_reloaded.tracking import game_tracker
from recap_reloaded.tracking.game_tracker import GameTracker
from recap_reloaded.utils import normalize_exe_path

GAME_PATH = "/games/notepad.exe"


class FakeDb:
    def __init__(self, fail_inserts=0):
        self.sessions = []
        self.fail_inserts = fail_inserts
        self.games = {1: SimpleNamespace(id=1, name="Notepad")}

    def get_known_executables(self):
        return [{"game_id": 1, "exe_name": "notepad.exe", "full_path": normalize_exe_path(GAME_PATH)}]

    def get_game(self, game_id):
        return self.games.get(game_id)

    def insert_session(self, game_id, start_time, end_time):
        if self.fail_inserts > 0:
            self.fail_inserts -= 1
            raise DatabaseError("disk is busy")
        self.sessions.append((game_id, start_time, end_time))


def run_loop(tracker, monkeypatch, snapshots):
    """Run the tracking loop once per snapshot, then stop it.

    Each snapshot is the set of running exe paths for one polling cycle.
    """
    remaining = list(snapshots)

    def fake_processes():
        paths = remaining.pop(0)
        return set(), {normalize_exe_path(p) for p in paths}

    def fake_wait(_seconds):
        if not remaining:
            tracker.stop_event.set()

    monkeypatch.setattr(game_tracker, "get_running_processes", fake_processes)
    monkeypatch.setattr(tracker.stop_event, "wait", fake_wait)
    tracker._tracking_loop()


@pytest.fixture
def events():
    return {"started": [], "stopped": []}


def make_tracker(db, events):
    tracker = GameTracker(db)
    tracker.game_started.connect(lambda game_id, name: events["started"].append((game_id, name)))
    tracker.game_stopped.connect(lambda game_id, name: events["stopped"].append((game_id, name)))
    return tracker


def test_session_is_saved_when_game_closes(monkeypatch, events):
    db = FakeDb()
    tracker = make_tracker(db, events)

    run_loop(tracker, monkeypatch, [[], [GAME_PATH], [GAME_PATH], []])

    assert len(db.sessions) == 1
    game_id, start, end = db.sessions[0]
    assert game_id == 1
    assert start <= end
    assert events["started"] == [(1, "Notepad")]
    assert events["stopped"] == [(1, "Notepad")]
    assert tracker.active_sessions == {}


def test_running_game_is_not_saved_until_it_closes(monkeypatch, events):
    db = FakeDb()
    tracker = make_tracker(db, events)

    run_loop(tracker, monkeypatch, [[GAME_PATH], [GAME_PATH]])

    assert db.sessions == []
    assert list(tracker.active_sessions) == [1]
    assert events["started"] == [(1, "Notepad")]
    assert events["stopped"] == []


def test_failed_save_is_retried_on_next_close(monkeypatch, events):
    db = FakeDb(fail_inserts=1)
    tracker = make_tracker(db, events)

    # game closes (save fails and the session stays active), then the loop
    # sees the game as closed again and saves the same session
    run_loop(tracker, monkeypatch, [[GAME_PATH], [], []])

    assert len(db.sessions) == 1
    assert db.sessions[0][0] == 1
    assert tracker.active_sessions == {}
    assert events["stopped"] == [(1, "Notepad")]


def test_open_session_is_saved_on_stop():
    db = FakeDb()
    tracker = GameTracker(db)
    started_at = datetime(2026, 1, 1, 12, 0, 0)
    tracker.active_sessions[1] = started_at

    tracker.stop()

    assert len(db.sessions) == 1
    game_id, start, end = db.sessions[0]
    assert (game_id, start) == (1, started_at)
    assert end >= started_at
    assert tracker.active_sessions == {}


def test_stop_twice_saves_only_once():
    db = FakeDb()
    tracker = GameTracker(db)
    tracker.active_sessions[1] = datetime(2026, 1, 1, 12, 0, 0)

    tracker.stop()
    tracker.stop()

    assert len(db.sessions) == 1
