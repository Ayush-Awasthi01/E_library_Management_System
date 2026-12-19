"""WSGI entry point for Gunicorn and Waitress."""

import os

from init_db import main as init_db
from library import create_app

app = create_app()

# Some existing services run only 'gunicorn app:app'. Keep their startup command
# and run the same versioned migrations without parsing Gunicorn's arguments.
if os.getenv("LIBRARY_INIT_ON_START") == "1":
    init_db([])

if __name__ == "__main__":
    app.run(port=5055)
