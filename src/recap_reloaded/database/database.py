import functools
import logging
import sqlite3

from pathlib import Path
from datetime import datetime

from recap_reloaded.database.models import Executable, Game
from recap_reloaded.utils import normalize_exe_path

logger = logging.getLogger(__name__)


class DatabaseError(Exception):
    """The only exception the rest of the app has to handle from this layer."""


def db_operation(error_message, commit=False, integrity_errors=False):
    """Decorator for Database methods that need one connection.

    The wrapped method receives a cursor right after `self`. The decorator opens
    the connection, optionally commits, and always closes it. Any sqlite3 error is
    rolled back, logged and re-raised as DatabaseError(error_message). With
    integrity_errors=True, constraint violations get their own readable message.
    """
    def decorator(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            conn = None
            try:
                conn = self._connect()
                result = method(self, conn.cursor(), *args, **kwargs)
                if commit:
                    conn.commit()
                return result
            except sqlite3.Error as e:
                if conn:
                    conn.rollback()
                if integrity_errors and isinstance(e, sqlite3.IntegrityError):
                    self._raise_integrity_error(e)
                logger.error("%s failed: %s", method.__name__, e)
                raise DatabaseError(error_message) from e
            finally:
                if conn:
                    conn.close()
        return wrapper
    return decorator


class Database:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._create_tables()
        logger.info(f"Database at {self.db_path}")

    def _connect(self):
        # A new connection per call: the GUI and the tracker thread both use the
        # database, and a sqlite3 connection can't be shared between threads.
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys = ON")  # off by default in SQLite
        return conn

    @db_operation("Could not initialize the database.", commit=True)
    def _create_tables(self, cur):
        cur.execute("""
            CREATE TABLE IF NOT EXISTS games (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                developer TEXT,
                notes TEXT,
                banner_file TEXT
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS executables (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL,
                exe_name TEXT NOT NULL,
                full_path TEXT UNIQUE,
                FOREIGN KEY (game_id) REFERENCES games(id)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL,
                start_time DATETIME NOT NULL,
                end_time DATETIME NOT NULL,
                FOREIGN KEY (game_id) REFERENCES games(id)
            )
        """)

    def _validate_game(self, game: Game):
        if not game.name.strip():
            raise DatabaseError("Game name is required.")

        seen_paths = set()
        for exe in game.executables:
            exe_path = Path(exe.path)
            if not exe_path.exists():
                raise DatabaseError(f"Executable does not exist: {exe.path}")
            if not exe_path.is_file():
                raise DatabaseError(f"Executable path is not a file: {exe.path}")
            if exe_path.suffix.lower() != ".exe":
                raise DatabaseError(f"Executable must be a .exe file: {exe.path}")

            normalized_path = normalize_exe_path(exe.path)
            if normalized_path in seen_paths:
                raise DatabaseError("The same executable is listed more than once.")
            seen_paths.add(normalized_path)

    def _validate_executables_available(self, cur, game: Game):
        cur.execute("SELECT game_id, full_path FROM executables")
        existing_paths = {
            normalize_exe_path(full_path): game_id
            for game_id, full_path in cur.fetchall()
            if full_path
        }

        for exe in game.executables:
            existing_game_id = existing_paths.get(normalize_exe_path(exe.path))
            if existing_game_id is not None and existing_game_id != game.id:
                raise DatabaseError("That executable is already assigned to another game.")

    def _raise_integrity_error(self, error: sqlite3.IntegrityError):
        message = str(error).lower()
        if "games.name" in message:
            raise DatabaseError("A game with that name already exists.") from error
        if "executables.full_path" in message:
            raise DatabaseError("That executable is already assigned to another game.") from error
        raise DatabaseError("The database rejected the change.") from error

    @db_operation("Could not save the game.", commit=True, integrity_errors=True)
    def insert_game(self, cur, game: Game) -> Game:
        self._validate_game(game)
        self._validate_executables_available(cur, game)

        cur.execute("INSERT INTO games (name, developer, notes, banner_file) VALUES (?, ?, ?, ?)",
                    (game.name, game.developer, game.notes, game.banner_path))
        game.id = cur.lastrowid

        for exe in game.executables:
            cur.execute("INSERT INTO executables (game_id, exe_name, full_path) VALUES (?, ?, ?)",
                        (game.id, Path(exe.path).name, normalize_exe_path(exe.path)))
            exe.game_id = game.id
            exe.id = cur.lastrowid
        return game

    @db_operation("Could not save the game settings.", commit=True, integrity_errors=True)
    def update_game(self, cur, game: Game) -> Game:
        self._validate_game(game)
        self._validate_executables_available(cur, game)

        cur.execute("""UPDATE games
                    SET name = ?, developer = ?, notes = ?, banner_file = ?
                    WHERE id = ?""",
                    (game.name, game.developer, game.notes, game.banner_path, game.id))

        # simplest way to apply removed/added executables: replace them all
        cur.execute("DELETE FROM executables WHERE game_id = ?", (game.id,))
        for exe in game.executables:
            cur.execute("INSERT INTO executables (game_id, exe_name, full_path) VALUES (?, ?, ?)",
                        (game.id, Path(exe.path).name, normalize_exe_path(exe.path)))
            exe.game_id = game.id
            exe.id = cur.lastrowid
        return game

    @db_operation("Could not load the game.")
    def get_game(self, cur, game_id: int):
        """Return the game without its executables, or None if it doesn't exist."""
        cur.execute("SELECT name, developer, notes, banner_file FROM games WHERE id = ?", (game_id,))
        game_row = cur.fetchone()
        if not game_row:
            return None

        return Game(
            id=game_id,
            name=game_row[0],
            developer=game_row[1],
            notes=game_row[2],
            executables=[],
            banner_path=game_row[3]
        )

    @db_operation("Could not load the game settings.")
    def get_game_full(self, cur, game_id: int):
        """Return the game together with its executables, or None if it doesn't exist."""
        cur.execute("SELECT name, developer, notes, banner_file FROM games WHERE id = ?", (game_id,))
        game_row = cur.fetchone()
        if not game_row:
            return None

        cur.execute("SELECT full_path FROM executables WHERE game_id = ?", (game_id,))
        exe_rows = cur.fetchall()
        if not exe_rows:
            logger.warning(f"Game {game_row[0]} found but no exes.")

        return Game(
            id=game_id,
            name=game_row[0],
            developer=game_row[1],
            notes=game_row[2],
            executables=[Executable(path=exe[0]) for exe in exe_rows],
            banner_path=game_row[3]
        )

    @db_operation("Could not load the game list.")
    def get_all_games(self, cur):
        cur.execute("SELECT id, name, banner_file FROM games")
        return cur.fetchall()

    @db_operation("Could not load playtime.")
    def get_game_playtime(self, cur, game_id) -> int:
        """Total playtime in seconds."""
        cur.execute("""
            SELECT SUM((julianday(s.end_time) - julianday(s.start_time)) * 86400)
            FROM sessions s
            WHERE s.game_id = ?
        """, (game_id,))
        return int(cur.fetchone()[0] or 0)

    @db_operation("Could not load first played date.")
    def get_game_first_time(self, cur, game_id):
        cur.execute("""
            SELECT MIN(s.end_time)
            FROM sessions s
            WHERE s.game_id = ?
                AND s.end_time IS NOT NULL
        """, (game_id,))
        first_time = cur.fetchone()[0]
        if first_time is None:
            return "never"
        return datetime.fromisoformat(first_time).strftime("%B %d, %Y")

    @db_operation("Could not load last played date.")
    def get_game_last_time(self, cur, game_id):
        cur.execute("""
            SELECT MAX(s.end_time)
            FROM sessions s
            WHERE s.game_id = ?
                AND s.end_time IS NOT NULL
        """, (game_id,))
        last_time = cur.fetchone()[0]
        if last_time is None:
            return "never"
        return datetime.fromisoformat(last_time).strftime("%B %d, %Y")

    @db_operation("Could not load average playtime.")
    def get_average_playtime_day(self, cur, game_id):
        """Average seconds per day on which the game was played at least once."""
        cur.execute("""
            SELECT
                SUM(julianday(end_time) - julianday(start_time)) * 86400 as total_seconds,
                COUNT(DISTINCT DATE(start_time)) as unique_days
            FROM sessions
            WHERE game_id = ?
        """, (game_id,))
        total_seconds, unique_days = cur.fetchone()

        if total_seconds is not None and unique_days:
            return float(total_seconds / unique_days)
        return 0

    @db_operation("Could not save play session.", commit=True)
    def insert_session(self, cur, game_id, start_time, end_time):
        # the default sqlite3 datetime adapter is deprecated since Python 3.12,
        # so write the same text format by hand
        if isinstance(start_time, datetime):
            start_time = start_time.isoformat(" ")
        if isinstance(end_time, datetime):
            end_time = end_time.isoformat(" ")

        cur.execute("INSERT INTO sessions (game_id, start_time, end_time) VALUES (?, ?, ?)",
                    (game_id, start_time, end_time))

    @db_operation("Could not load executable tracking data.")
    def get_known_executables(self, cur):
        """Rows for the tracker: game id, lowercase file name and normalized full path."""
        cur.execute("SELECT game_id, exe_name, full_path FROM executables")
        return [
            {
                "game_id": row[0],
                "exe_name": row[1].lower(),
                "full_path": normalize_exe_path(row[2]) if row[2] else "",
            }
            for row in cur.fetchall()
        ]
