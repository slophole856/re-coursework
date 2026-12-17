import sys

from recap_reloaded.gui.application import Application
from recap_reloaded.log import setup_logging

if __name__ == "__main__":
    setup_logging()

    app = Application()
    if not app.should_run:
        sys.exit(app.startup_exit_code)

    sys.exit(app.exec())
