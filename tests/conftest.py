import pytest

from recap_reloaded.database.database import Database


@pytest.fixture
def db(tmp_path):
    """A Database backed by a fresh temporary SQLite file."""
    return Database(str(tmp_path / "recap.db"))


@pytest.fixture
def make_exe(tmp_path):
    """Create an empty file with the given name and return its path as a string.

    Database validation requires that an executable exists and ends with .exe.
    """
    def _make(name: str) -> str:
        path = tmp_path / "games" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return str(path)

    return _make
