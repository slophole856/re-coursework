import logging
import threading

from datetime import datetime
from typing import NamedTuple

from PySide6.QtCore import QObject, Signal

from recap_reloaded.database.database import DatabaseError
from recap_reloaded.utils import get_running_processes, normalize_exe_path

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 10


class SessionChanges(NamedTuple):
    """Result of one tracking step (see update_active_sessions)."""
    active: dict[int, datetime]
    started: list[int]
    stopped: list[tuple[int, datetime, datetime]]


def match_running_game_ids(running_names, running_paths, known_exes) -> set[int]:
    """Return the ids of games that have a running executable.

    running_names: lowercase process names; running_paths: normalized exe paths;
    known_exes: rows with "game_id", "exe_name" and "full_path".
    A game matches by the full path of an executable. Without a stored path, it
    matches by executable name, but only if that name belongs to exactly one game.
    """
    exe_name_game_ids = {}
    for known_exe in known_exes:
        exe_name = known_exe["exe_name"]
        exe_name_game_ids.setdefault(exe_name, set()).add(known_exe["game_id"])

    running_game_ids = set()
    for known_exe in known_exes:
        full_path = known_exe["full_path"]
        exe_name = known_exe["exe_name"]

        if full_path and normalize_exe_path(full_path) in running_paths:
            running_game_ids.add(known_exe["game_id"])
        elif len(exe_name_game_ids.get(exe_name, set())) == 1 and exe_name in running_names:
            running_game_ids.add(known_exe["game_id"])

    return running_game_ids


def update_active_sessions(active: dict[int, datetime], running_game_ids: set[int], now: datetime) -> SessionChanges:
    """Compare the sessions in progress with the games running right now.

    A running game without an active session starts one at `now`. An active
    session whose game is no longer running ends at `now`. The input dict is not
    modified.
    """
    new_active = dict(active)
    started = []
    stopped = []

    for game_id in sorted(running_game_ids):
        if game_id not in new_active:
            new_active[game_id] = now
            started.append(game_id)

    for game_id in list(new_active):
        if game_id not in running_game_ids:
            stopped.append((game_id, new_active.pop(game_id), now))

    return SessionChanges(new_active, started, stopped)


class GameTracker(QObject):
    """Polls running processes in a background thread and records play sessions.

    The GUI listens to game_started and game_stopped (Observer pattern).
    """
    game_started = Signal(int, str)
    game_stopped = Signal(int, str)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.active_sessions = {}
        self.active_sessions_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.lifecycle_lock = threading.Lock()
        self.started = False
        self.stopped = False
        self.thread = threading.Thread(target=self._tracking_loop, daemon=True)

    def start(self):
        with self.lifecycle_lock:
            if self.started or self.stopped:
                return
            self.started = True
            self.thread.start()

    def stop(self):
        with self.lifecycle_lock:
            if self.stopped:
                return
            self.stopped = True

        self.stop_event.set()  # wakes the loop immediately, no waiting out the interval
        if self.started:
            self.thread.join(timeout=12)

        # games still running at exit get a session that ends now
        with self.active_sessions_lock:
            active_sessions = list(self.active_sessions.items())
            self.active_sessions.clear()

        for game_id, start_time in active_sessions:
            try:
                self.db.insert_session(game_id, start_time, datetime.now())
            except DatabaseError as e:
                logger.error("Could not save the session of game %s on exit: %s", game_id, e)

    def _tracking_loop(self):
        while not self.stop_event.is_set():
            running_names, running_paths = get_running_processes()
            try:
                known_exes = self.db.get_known_executables()
            except DatabaseError as e:
                logger.error("Could not read known executables: %s", e)
                self.stop_event.wait(POLL_INTERVAL_SECONDS)
                continue

            running_game_ids = match_running_game_ids(running_names, running_paths, known_exes)

            with self.active_sessions_lock:
                changes = update_active_sessions(self.active_sessions, running_game_ids, datetime.now())
                self.active_sessions = changes.active

            for game_id in changes.started:
                try:
                    game = self.db.get_game(game_id)
                except DatabaseError as e:
                    logger.error("Could not load game %s: %s", game_id, e)
                    continue
                if game is not None:
                    logger.info(f"Started tracking game {game.name}")
                    self.game_started.emit(game_id, game.name)

            for game_id, start_time, end_time in changes.stopped:
                try:
                    self.db.insert_session(game_id, start_time, end_time)
                except DatabaseError as e:
                    logger.error("Could not save the session of game %s: %s", game_id, e)
                    with self.active_sessions_lock:
                        self.active_sessions.setdefault(game_id, start_time)
                    continue

                try:
                    game = self.db.get_game(game_id)
                except DatabaseError as e:
                    logger.error("Could not load game %s: %s", game_id, e)
                    continue

                if game is not None:
                    logger.info(f"Ended tracking game {game.name}")
                    self.game_stopped.emit(game_id, game.name)

            self.stop_event.wait(POLL_INTERVAL_SECONDS)
