import sqlite3

from datetime import datetime

import pytest

from recap_reloaded.database.database import DatabaseError
from recap_reloaded.database.models import Executable, Game
from recap_reloaded.utils import normalize_exe_path


def make_game(name, *exe_paths, developer="dev", notes="notes"):
    return Game(
        name=name,
        developer=developer,
        notes=notes,
        executables=[Executable(path=p) for p in exe_paths],
    )


def table_names(db):
    conn = sqlite3.connect(db.db_path)
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    finally:
        conn.close()
    return {row[0] for row in rows}


# --- creating the database and games ---

def test_init_creates_tables(db):
    assert {"games", "executables", "sessions"} <= table_names(db)


def test_insert_game_stores_game_and_executable(db, make_exe):
    exe = make_exe("Witcher3.exe")
    game = db.insert_game(make_game("Witcher", exe))

    assert game.id is not None
    assert game.executables[0].id is not None
    assert game.executables[0].game_id == game.id

    loaded = db.get_game_full(game.id)
    assert loaded.name == "Witcher"
    assert loaded.developer == "dev"
    assert [e.path for e in loaded.executables] == [normalize_exe_path(exe)]


def test_get_game_returns_none_for_unknown_id(db):
    assert db.get_game(12345) is None
    assert db.get_game_full(12345) is None


def test_get_all_games_returns_id_name_banner(db, make_exe):
    game = db.insert_game(make_game("Alpha", make_exe("alpha.exe")))
    assert db.get_all_games() == [(game.id, "Alpha", None)]


def test_game_name_must_not_be_empty(db, make_exe):
    with pytest.raises(DatabaseError, match="name is required"):
        db.insert_game(make_game("   ", make_exe("a.exe")))


def test_duplicate_game_name_is_rejected(db, make_exe):
    db.insert_game(make_game("Same", make_exe("a.exe")))
    with pytest.raises(DatabaseError, match="already exists"):
        db.insert_game(make_game("Same", make_exe("b.exe")))


def test_same_executable_cannot_belong_to_two_games(db, make_exe):
    exe = make_exe("shared.exe")
    db.insert_game(make_game("First", exe))
    with pytest.raises(DatabaseError, match="already assigned"):
        db.insert_game(make_game("Second", exe))


def test_same_executable_twice_in_one_game_is_rejected(db, make_exe):
    exe = make_exe("dup.exe")
    with pytest.raises(DatabaseError, match="more than once"):
        db.insert_game(make_game("Dup", exe, exe))


def test_missing_executable_file_is_rejected(db, tmp_path):
    with pytest.raises(DatabaseError, match="does not exist"):
        db.insert_game(make_game("Ghost", str(tmp_path / "missing.exe")))


def test_non_exe_file_is_rejected(db, tmp_path):
    not_exe = tmp_path / "readme.txt"
    not_exe.write_text("hello")
    with pytest.raises(DatabaseError, match="must be a .exe"):
        db.insert_game(make_game("Text", str(not_exe)))


def test_failed_insert_leaves_no_game_behind(db, make_exe):
    exe = make_exe("shared.exe")
    db.insert_game(make_game("First", exe))
    with pytest.raises(DatabaseError):
        db.insert_game(make_game("Second", exe))
    assert [row[1] for row in db.get_all_games()] == ["First"]


# --- updating games ---

def test_update_game_replaces_fields_and_executables(db, make_exe):
    old_exe = make_exe("old.exe")
    new_exe = make_exe("new.exe")
    game = db.insert_game(make_game("Game", old_exe))

    game.name = "Renamed"
    game.executables = [Executable(path=new_exe)]
    db.update_game(game)

    loaded = db.get_game_full(game.id)
    assert loaded.name == "Renamed"
    assert [e.path for e in loaded.executables] == [normalize_exe_path(new_exe)]


def test_update_cannot_take_executable_of_another_game(db, make_exe):
    exe_a = make_exe("a.exe")
    exe_b = make_exe("b.exe")
    db.insert_game(make_game("A", exe_a))
    game_b = db.insert_game(make_game("B", exe_b))

    game_b.executables = [Executable(path=exe_a)]
    with pytest.raises(DatabaseError, match="already assigned"):
        db.update_game(game_b)


# --- executables used by the tracker ---

def test_known_executables_are_lowercase_names_and_normalized_paths(db, make_exe):
    exe = make_exe("MixedCase.EXE")
    game = db.insert_game(make_game("Mixed", exe))

    assert db.get_known_executables() == [
        {
            "game_id": game.id,
            "exe_name": "mixedcase.exe",
            "full_path": normalize_exe_path(exe),
        }
    ]


# --- sessions and statistics ---

def add_sessions(db, game_id):
    # day 1: 1 h and 30 min, day 2: 1 h  -> 9000 s over 2 days played
    db.insert_session(game_id, datetime(2026, 1, 1, 10, 0, 0), datetime(2026, 1, 1, 11, 0, 0))
    db.insert_session(game_id, datetime(2026, 1, 1, 12, 0, 0), datetime(2026, 1, 1, 12, 30, 0))
    db.insert_session(game_id, datetime(2026, 1, 2, 9, 0, 0), datetime(2026, 1, 2, 10, 0, 0))


def test_statistics_without_sessions(db, make_exe):
    game = db.insert_game(make_game("Empty", make_exe("e.exe")))

    assert db.get_game_playtime(game.id) == 0
    assert db.get_average_playtime_day(game.id) == 0
    assert db.get_game_first_time(game.id) == "never"
    assert db.get_game_last_time(game.id) == "never"


def test_total_playtime_is_in_seconds(db, make_exe):
    game = db.insert_game(make_game("Played", make_exe("p.exe")))
    add_sessions(db, game.id)

    assert db.get_game_playtime(game.id) == 9000


def test_average_playtime_is_per_day_played(db, make_exe):
    game = db.insert_game(make_game("Played", make_exe("p.exe")))
    add_sessions(db, game.id)

    assert db.get_average_playtime_day(game.id) == pytest.approx(4500.0)


def test_first_and_last_time_use_session_end_times(db, make_exe):
    game = db.insert_game(make_game("Played", make_exe("p.exe")))
    add_sessions(db, game.id)

    assert db.get_game_first_time(game.id) == "January 01, 2026"
    assert db.get_game_last_time(game.id) == "January 02, 2026"


def test_statistics_are_kept_per_game(db, make_exe):
    first = db.insert_game(make_game("First", make_exe("1.exe")))
    second = db.insert_game(make_game("Second", make_exe("2.exe")))
    add_sessions(db, first.id)

    assert db.get_game_playtime(first.id) == 9000
    assert db.get_game_playtime(second.id) == 0


def test_session_for_unknown_game_is_rejected(db):
    with pytest.raises(DatabaseError, match="Could not save play session"):
        db.insert_session(999, datetime(2026, 1, 1, 10, 0), datetime(2026, 1, 1, 11, 0))


def test_sqlite_errors_become_database_errors(db, tmp_path):
    # a path inside a folder that doesn't exist can't be opened by sqlite3
    db.db_path = str(tmp_path / "missing_folder" / "recap.db")

    with pytest.raises(DatabaseError, match="Could not load the game list"):
        db.get_all_games()
