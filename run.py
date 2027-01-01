"""Backwards-compatible alias for ``app.py``.

``python app.py`` is the canonical entry point.  This file just re-exports the
WSGI application so older commands such as ``flask --app run`` or
``gunicorn run:app`` keep working.
"""

from app import app, main  # noqa: F401  (``app`` is the WSGI callable)

if __name__ == "__main__":
    main()
