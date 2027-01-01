"""Application factory for The Year We Lived."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import click
from flask import Flask, current_app, g, jsonify, render_template, request
from flask_wtf.csrf import CSRFError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from werkzeug.exceptions import BadRequest, Forbidden, HTTPException, NotFound
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config

from .extensions import csrf, db, limiter, migrate

logger = logging.getLogger(__name__)

DEV_SECRET = "dev-only-change-me-please-0000000000000000"

CSP_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "font-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'"
)


# ---------------------------------------------------------------------------
# Database bootstrap helpers
# ---------------------------------------------------------------------------
def _apply_admin_credentials(app: Flask) -> None:
    """Keep the single administrator row in sync with environment secrets."""
    from .models import Admin

    password_hash = (app.config.get("ADMIN_PASSWORD_HASH") or "").strip()
    plain = app.config.get("ADMIN_PASSWORD") or ""
    if not password_hash and not plain:
        raise RuntimeError("ADMIN_PASSWORD or ADMIN_PASSWORD_HASH must be configured.")

    admin = db.session.get(Admin, 1)
    if admin is None:
        admin = Admin(id=1, password_hash=password_hash or generate_password_hash(plain))
        db.session.add(admin)
        try:
            db.session.commit()
        except IntegrityError:
            # Another worker inserted the singleton first; fall through to sync.
            db.session.rollback()
            admin = db.session.get(Admin, 1)
        else:
            return

    if admin is None:  # pragma: no cover - defensive
        raise RuntimeError("Administrator account could not be initialised.")

    if password_hash:
        if admin.password_hash != password_hash:
            admin.password_hash = password_hash
            db.session.commit()
    elif not check_password_hash(admin.password_hash, plain):
        admin.set_password(plain)
        db.session.commit()


def _ensure_default_settings() -> None:
    from .models import ACCESS_OPEN, Setting

    if db.session.get(Setting, "access_mode") is None:
        db.session.add(Setting(key="access_mode", value=ACCESS_OPEN))
        try:
            db.session.commit()
        except IntegrityError:  # pragma: no cover - concurrent first boot
            db.session.rollback()


def ensure_admin(app: Flask) -> None:
    """Idempotently create/sync the administrator and default settings."""
    _apply_admin_credentials(app)
    _ensure_default_settings()


def _validate_production_config(app: Flask) -> None:
    cfg = app.config
    problems: list[str] = []
    secret = cfg.get("SECRET_KEY") or ""
    if secret == DEV_SECRET or len(secret) < 32:
        problems.append("SECRET_KEY must be a random value of at least 32 characters.")
    admin_hash = (cfg.get("ADMIN_PASSWORD_HASH") or "").strip()
    admin_plain = cfg.get("ADMIN_PASSWORD") or ""
    if not admin_hash and (not admin_plain or admin_plain == "2k26"):
        problems.append(
            "Set ADMIN_PASSWORD_HASH (recommended) or a strong, non-default ADMIN_PASSWORD."
        )
    if not cfg.get("SESSION_COOKIE_SECURE"):
        problems.append("SESSION_COOKIE_SECURE must be true behind HTTPS in production.")
    if problems:
        raise RuntimeError("Unsafe production configuration:\n - " + "\n - ".join(problems))


def _register_cli(app: Flask) -> None:
    @app.cli.command("init-db")
    def init_db_command() -> None:
        """Create all tables and sync the administrator account."""
        db.create_all()
        ensure_admin(app)
        click.echo("Database initialised. Administrator credentials synced from environment.")

    @app.cli.command("sync-admin")
    def sync_admin_command() -> None:
        """Apply ADMIN_PASSWORD / ADMIN_PASSWORD_HASH to the administrator row."""
        ensure_admin(app)
        click.echo("Administrator credentials synced from environment.")

    @app.cli.command("ping-db")
    def ping_db_command() -> None:
        """Check the database connection."""
        db.session.execute(text("SELECT 1"))
        click.echo("Database connection OK.")

    @app.cli.command("set-access-mode")
    @click.argument("mode", type=click.Choice(["open", "locked"]))
    def set_access_mode_command(mode: str) -> None:
        """Switch between OPEN preview and LOCKED (group passwords enforced)."""
        from .services.access import set_access_mode

        set_access_mode(mode)
        if mode == "locked":
            click.echo("Access mode is now: locked. Groups with a password require it.")
        else:
            click.echo("Access mode is now: open. Every active group is publicly readable.")

    @app.cli.command("dedupe-media")
    @click.option("--apply", is_flag=True, help="Delete the duplicates (default: report only).")
    @click.option("--group", "group_slug", default=None, help="Limit the scan to one group slug.")
    def dedupe_media_command(apply: bool, group_slug: str | None) -> None:
        """Find (and optionally remove) duplicate photographs inside each group.

        Matches both byte-identical copies and the same frame saved twice in a
        different format.  The oldest copy is kept; stored files of removed
        duplicates are deleted too.  Without --apply nothing is changed.
        """
        from sqlalchemy import select

        from .models import Group
        from .services.dedupe import dedupe_group

        stmt = select(Group).order_by(Group.id)
        if group_slug:
            stmt = stmt.where(Group.slug == group_slug)
        groups = list(db.session.scalars(stmt).all())
        if group_slug and not groups:
            raise click.ClickException(f"No group with slug “{group_slug}”.")

        total = 0
        for group in groups:
            duplicates = dedupe_group(group, apply=apply)
            if not duplicates:
                continue
            total += len(duplicates)
            click.echo(
                f"{group.name} (/{group.slug}): {len(duplicates)} duplicate"
                f"{'s' if len(duplicates) != 1 else ''}"
            )
            for entry in duplicates:
                keep, dupe = entry["keep"], entry["duplicate"]
                click.echo(
                    f"  - {dupe.original_filename or dupe.filename} (id {dupe.id}) "
                    f"duplicates {keep.original_filename or keep.filename} (id {keep.id}) "
                    f"— {entry['reason']}"
                )
        if not total:
            click.echo("No duplicate photographs found.")
        elif apply:
            click.echo(
                f"Removed {total} duplicate{'s' if total != 1 else ''} and their stored files. "
                "The source folders were not touched."
            )
        else:
            click.echo(
                f"Found {total} duplicate{'s' if total != 1 else ''}. "
                "Run again with --apply to remove them."
            )

    @app.cli.command("import-folder")
    @click.argument("folder", type=click.Path(exists=True, file_okay=False, path_type=Path))
    @click.option("--group", "group_name", required=True, help="Group name. Created when it does not exist.")
    @click.option("--password", default=None, help="Group password (optional; overrides an existing one).")
    @click.option("--description", default=None, help="Group description (optional).")
    @click.option(
        "--category",
        default="general",
        show_default=True,
        type=click.Choice(["general", "funny", "special", "unforgettable"]),
    )
    @click.option("--date", "captured_at", default=None, help="Force YYYY-MM-DD for every file (default: EXIF or file date).")
    @click.option("--cover", "cover_path", default=None, type=click.Path(exists=True, dir_okay=False, path_type=Path), help="Image to use as the group cover.")
    @click.option("--recursive", is_flag=True, help="Also scan sub-folders.")
    def import_folder_command(folder, group_name, password, description, category, captured_at, cover_path, recursive) -> None:
        """Import photographs and videos from a folder into a group.

        The source folder is only read; files are copied into managed storage.
        Re-running skips files whose name is already present in the group.
        """
        from werkzeug.datastructures import FileStorage

        from .services.importer import import_folder

        try:
            if cover_path is not None:
                with open(cover_path, "rb") as cover_handle:
                    cover = FileStorage(stream=cover_handle, filename=cover_path.name, content_type=None)
                    result = import_folder(
                        folder,
                        group_name,
                        password=password,
                        description=description,
                        category=category,
                        captured_at=captured_at,
                        cover=cover,
                        recursive=recursive,
                    )
            else:
                result = import_folder(
                    folder,
                    group_name,
                    password=password,
                    description=description,
                    category=category,
                    captured_at=captured_at,
                    cover=None,
                    recursive=recursive,
                )
        except Exception as exc:  # noqa: BLE001 - CLI surfaces a readable message
            from .services.groups import GroupValidationError
            from .services.storage import UploadError

            if isinstance(exc, (ValueError, GroupValidationError, UploadError)):
                raise click.ClickException(str(exc)) from exc
            raise

        group = result["group"]
        click.echo(
            f"Imported {len(result['imported'])} of {result['total_supported']} supported files "
            f"from {result['source']} into “{group.name}” (/{group.slug})."
        )
        if result["skipped"]:
            click.echo(f"Skipped {len(result['skipped'])}:")
            for name, reason in result["skipped"][:12]:
                click.echo(f"  - {name}: {reason}")
            if len(result["skipped"]) > 12:
                click.echo(f"  … and {len(result['skipped']) - 12} more")
        if result["failed"]:
            click.echo(f"Failed {len(result['failed'])}:")
            for name, reason in result["failed"]:
                click.echo(f"  - {name}: {reason}")


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------
def _wants_json() -> bool:
    return (
        request.path.startswith("/admin/api/")
        or request.path.startswith("/api/")
        or request.accept_mimetypes.best == "application/json"
    )


def _error_response(code: int, title: str, message: str, *, headers: dict | None = None):
    if _wants_json():
        response = jsonify({"ok": False, "error": message, "code": code})
        response.status_code = code
    else:
        response = current_app.make_response(
            (render_template("errors/error.html", code=code, title=title, message=message), code)
        )
    if headers:
        response.headers.update(headers)
    return response


def _register_error_handlers(app: Flask) -> None:
    @app.errorhandler(CSRFError)
    def handle_csrf(error):  # noqa: ARG001
        message = "Your security token is missing or expired. Go back, refresh the page and try again."
        if _wants_json():
            response = jsonify({"ok": False, "error": message, "code": 400})
            response.status_code = 400
        else:
            response = app.make_response(
                (render_template("errors/error.html", code=400, title="That request didn’t make sense.", message=message), 400)
            )
        return response

    @app.errorhandler(BadRequest)
    def handle_400(error):  # noqa: ARG001
        return _error_response(
            400,
            "That request didn’t make sense.",
            "Something in the request was malformed or incomplete. Go back and try again.",
        )

    @app.errorhandler(Forbidden)
    def handle_403(error):  # noqa: ARG001
        return _error_response(
            403,
            "This memory is locked.",
            "You don’t have access to this part of the archive. Unlock the right group from its page.",
        )

    @app.errorhandler(NotFound)
    def handle_404(error):  # noqa: ARG001
        return _error_response(
            404,
            "This page has slipped out of the archive.",
            "The address may be wrong, or the chapter may have been moved or removed.",
        )

    @app.errorhandler(405)
    def handle_405(error):  # noqa: ARG001
        return _error_response(
            405,
            "That action isn’t allowed here.",
            "Return to the previous page and try a different action.",
        )

    @app.errorhandler(413)
    def handle_413(error):  # noqa: ARG001
        db.session.rollback()
        from .utils import human_size

        limit_label = human_size(app.config["MAX_CONTENT_LENGTH"])
        return _error_response(
            413,
            "That upload is too large.",
            f"The total upload must stay under {limit_label}. Try sending fewer or smaller files at once.",
        )

    @app.errorhandler(429)
    def handle_429(error):  # noqa: ARG001
        return _error_response(
            429,
            "Slow down for a moment.",
            "Too many attempts were made from this connection. Wait a minute, then try again.",
        )

    @app.errorhandler(500)
    def handle_500(error):  # noqa: ARG001
        db.session.rollback()
        logger.exception("Unhandled server error on %s", request.path)
        return _error_response(
            500,
            "Something went wrong on our side.",
            "The archive hit an unexpected problem. Nothing was lost — please try again in a moment.",
        )

    @app.errorhandler(Exception)
    def handle_unexpected(error):
        if isinstance(error, HTTPException):
            return error.get_response()
        db.session.rollback()
        logger.exception("Unhandled exception on %s", request.path)
        return _error_response(
            500,
            "Something went wrong on our side.",
            "The archive hit an unexpected problem. Nothing was lost — please try again in a moment.",
        )


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------
def create_app(config_object=None) -> Flask:
    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(Config)
    if config_object is not None:
        if isinstance(config_object, dict):
            app.config.update(config_object)
        else:
            app.config.from_object(config_object)

    base_dir = Path(__file__).resolve().parent.parent
    app.config["BASE_DIR"] = str(base_dir)
    app.config["INSTANCE_DIR"] = str(base_dir / "instance")
    Path(app.config["INSTANCE_DIR"]).mkdir(parents=True, exist_ok=True)
    app.config["STORAGE_ROOT"] = str(Path(app.config["STORAGE_ROOT"]).expanduser().resolve())

    app.config["APP_ENV"] = str(app.config.get("APP_ENV", "development")).lower()
    if app.config["APP_ENV"] == "production":
        _validate_production_config(app)

    proxy_count = int(app.config.get("TRUST_PROXY_COUNT", 0) or 0)
    if proxy_count > 0:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxy_count, x_proto=proxy_count, x_host=proxy_count, x_port=0)

    # Extensions
    db.init_app(app)
    migrate.init_app(app, db, directory=str(base_dir / "migrations"), render_as_batch=True)
    csrf.init_app(app)
    limiter.init_app(app)

    # Local storage directories (never under /static).
    from .services.storage import storage_dirs

    with app.app_context():
        storage_dirs()

    # Request-scoped caches live on ``g``.  When an application context is
    # already active (tests, embedded use), Flask reuses it for every request,
    # so reset these values explicitly at the start of each request.
    @app.before_request
    def _reset_request_caches():
        g.pop("_twl_access_mode", None)
        g.pop("csrf_token", None)

    # Blueprints
    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .gallery import bp as gallery_bp
    from .media import bp as media_bp
    from .models import ACCESS_OPEN, Admin, Setting  # noqa: F401  (register models)

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(gallery_bp)
    app.register_blueprint(media_bp, url_prefix="/media")

    _register_error_handlers(app)
    _register_cli(app)

    # Database bootstrap (after blueprints so CLI sees everything).
    if app.config.get("AUTO_CREATE_TABLES"):
        with app.app_context():
            db.create_all()
    if app.config.get("SYNC_ADMIN_ON_STARTUP"):
        with app.app_context():
            try:
                ensure_admin(app)
            except (OperationalError, ProgrammingError):
                db.session.rollback()
                logger.warning(
                    "Database tables are not initialised yet. Run: flask --app run db upgrade"
                )

    # Template helpers ------------------------------------------------------
    from .utils import (
        format_date,
        format_date_short,
        format_duration,
        human_size,
    )

    app.add_template_filter(format_date, "date_long")
    app.add_template_filter(format_date_short, "date_short")
    app.add_template_filter(format_duration, "duration")
    app.add_template_filter(human_size, "filesize")

    @app.context_processor
    def inject_site_context():
        from .services.access import access_mode, is_admin

        try:
            mode = access_mode()
        except (OperationalError, ProgrammingError):  # during migrations / before init
            db.session.rollback()
            mode = ACCESS_OPEN
        return {
            "site": {
                "name": app.config["SITE_NAME"],
                "year": app.config["SITE_YEAR"],
                "domain": app.config["SITE_DOMAIN"],
            },
            "access_mode": mode,
            "is_admin_session": is_admin(),
            "current_year": time.gmtime().tm_year,
        }

    @app.after_request
    def set_security_headers(response):
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        headers.setdefault("Content-Security-Policy", CSP_POLICY)
        headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
        if app.config["APP_ENV"] == "production" and request.is_secure:
            headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if (
            response.mimetype in {"text/html", "application/json"}
            and not request.path.startswith("/static/")
        ):
            headers["Cache-Control"] = "no-store"
        return response

    return app
