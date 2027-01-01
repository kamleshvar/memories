"""Run The Year We Lived.

Local development / quick start::

    python app.py                       # http://127.0.0.1:5000
    PORT=8080 python app.py             # custom port
    flask --app app init-db             # first run / fresh clone
    flask --app app db upgrade          # apply migrations (production)
    flask --app app import-folder <dir> --group "Friends" --password "…"

Production (Gunicorn)::

    gunicorn -c deploy/gunicorn.conf.py app:app
"""

from __future__ import annotations

import os

from yearbook import create_app, ensure_admin
from yearbook.extensions import db

app = create_app()


def prepare_database() -> None:
    """Create missing tables and sync the single administrator account.

    Safe to run repeatedly.  Production deployments normally use
    ``flask --app app db upgrade`` for schema changes instead.
    """
    with app.app_context():
        db.create_all()
        ensure_admin(app)


def main() -> None:
    prepare_database()
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "0") == "1",
        threaded=True,
    )


if __name__ == "__main__":
    main()
