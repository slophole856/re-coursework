import logging
import sys

from logging.handlers import RotatingFileHandler

from recap_reloaded.config import PROJECT_ROOT

LOG_PATH = PROJECT_ROOT / "recap.log"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup_logging(level: int = logging.INFO, log_path=LOG_PATH):
    """Configure the root logger: console (if there is one) and a rotating file."""
    root = logging.getLogger()
    if getattr(root, "_recap_configured", False):
        return
    root.setLevel(level)
    formatter = logging.Formatter(LOG_FORMAT)

    # the PyInstaller build is windowed, so there may be no stderr at all
    if sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(formatter)
        root.addHandler(console)

    try:
        file_handler = RotatingFileHandler(
            log_path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError:
        logging.getLogger(__name__).warning("Could not open log file %s", log_path)

    root._recap_configured = True
