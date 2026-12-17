from dataclasses import dataclass

@dataclass
class Executable:
    """One .exe file that belongs to a game."""
    path: str
    id: int | None = None
    game_id: int | None = None

@dataclass
class Game:
    """A tracked game with all the executables that count as it running."""
    name: str
    developer: str
    notes: str
    executables: list[Executable]
    id: int | None = None
    banner_path: str | None = None