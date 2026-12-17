from datetime import datetime, timedelta

from recap_reloaded.tracking.game_tracker import match_running_game_ids, update_active_sessions
from recap_reloaded.utils import normalize_exe_path

T0 = datetime(2026, 1, 1, 12, 0, 0)


def exe(game_id, name, path=""):
    """A row shaped like Database.get_known_executables() returns."""
    return {
        "game_id": game_id,
        "exe_name": name.lower(),
        "full_path": normalize_exe_path(path) if path else "",
    }


# --- match_running_game_ids ---

def test_nothing_running_matches_nothing():
    known = [exe(1, "a.exe", "/games/a.exe")]
    assert match_running_game_ids(set(), set(), known) == set()


def test_game_matches_by_full_path():
    known = [exe(1, "a.exe", "/games/a.exe")]
    running_paths = {normalize_exe_path("/games/a.exe")}
    assert match_running_game_ids(set(), running_paths, known) == {1}


def test_game_matches_by_name_when_name_is_unique():
    known = [exe(1, "a.exe", "/games/a.exe")]
    assert match_running_game_ids({"a.exe"}, set(), known) == {1}


def test_shared_name_does_not_match_by_name():
    known = [exe(1, "launcher.exe", "/games/one/launcher.exe"),
             exe(2, "launcher.exe", "/games/two/launcher.exe")]
    assert match_running_game_ids({"launcher.exe"}, set(), known) == set()


def test_shared_name_still_matches_by_exact_path():
    known = [exe(1, "launcher.exe", "/games/one/launcher.exe"),
             exe(2, "launcher.exe", "/games/two/launcher.exe")]
    running_paths = {normalize_exe_path("/games/two/launcher.exe")}
    assert match_running_game_ids({"launcher.exe"}, running_paths, known) == {2}


def test_game_with_several_executables_matches_if_any_runs():
    known = [exe(1, "game.exe", "/games/game.exe"),
             exe(1, "editor.exe", "/games/editor.exe")]
    assert match_running_game_ids({"editor.exe"}, set(), known) == {1}


def test_several_games_running_at_once():
    known = [exe(1, "a.exe", "/g/a.exe"), exe(2, "b.exe", "/g/b.exe"), exe(3, "c.exe", "/g/c.exe")]
    assert match_running_game_ids({"a.exe", "c.exe"}, set(), known) == {1, 3}


# --- update_active_sessions ---

def test_running_game_starts_a_session():
    changes = update_active_sessions({}, {1}, T0)

    assert changes.active == {1: T0}
    assert changes.started == [1]
    assert changes.stopped == []


def test_still_running_game_does_not_start_again():
    later = T0 + timedelta(seconds=10)
    changes = update_active_sessions({1: T0}, {1}, later)

    assert changes.active == {1: T0}  # start time is kept
    assert changes.started == []
    assert changes.stopped == []


def test_closed_game_ends_its_session():
    later = T0 + timedelta(minutes=45)
    changes = update_active_sessions({1: T0}, set(), later)

    assert changes.active == {}
    assert changes.started == []
    assert changes.stopped == [(1, T0, later)]


def test_one_game_can_start_while_another_stops():
    later = T0 + timedelta(seconds=30)
    changes = update_active_sessions({1: T0}, {2}, later)

    assert changes.active == {2: later}
    assert changes.started == [2]
    assert changes.stopped == [(1, T0, later)]


def test_two_games_at_once():
    changes = update_active_sessions({}, {2, 1}, T0)

    assert changes.active == {1: T0, 2: T0}
    assert changes.started == [1, 2]


def test_input_is_not_modified():
    active = {1: T0}
    update_active_sessions(active, set(), T0 + timedelta(minutes=1))
    assert active == {1: T0}


def test_full_session_over_several_polls():
    active = {}
    snapshots = [set(), {1}, {1}, {1}, set(), set()]
    recorded = []
    for i, running in enumerate(snapshots):
        changes = update_active_sessions(active, running, T0 + timedelta(seconds=10 * i))
        active = changes.active
        recorded.extend(changes.stopped)

    assert recorded == [(1, T0 + timedelta(seconds=10), T0 + timedelta(seconds=40))]
    assert active == {}
