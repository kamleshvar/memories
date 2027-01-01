"""Public archive: landing page, group introductions, galleries and unlock gate."""

from __future__ import annotations

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import select, text

from ..extensions import db, limiter
from ..models import FILTERS, FILTER_ORDER, Group, Media
from ..services.access import (
    access_mode,
    grant_group_access,
    group_is_unlocked,
    group_passwords_enforced,
    is_admin,
    load_visible_group,
)
from ..services.groups import group_stats, list_groups
from ..services.media import (
    filter_counts,
    normalize_filter,
    paginate_media,
    recent_media,
    reel_photos,
    serialize_media,
)
from ..utils import is_safe_redirect, parse_positive_int

bp = Blueprint("gallery", __name__)


def cover_url(group: Group, accessible: bool = True) -> str | None:
    """Versioned URL for a group's protected cover, or None when unavailable."""
    if not accessible or not group.cover_image:
        return None
    stamp_source = group.updated_at or group.created_at
    stamp = int(stamp_source.timestamp()) if stamp_source else 0
    return url_for("media.cover", group_id=group.id, v=stamp)


def _reel_items(limit: int, *, group_id: int | None = None, only_public: bool = True) -> list[dict]:
    """Serialize photographs for the animated reel (with chapter links)."""
    items = []
    for media in reel_photos(limit, group_id=group_id, only_public=only_public):
        item = serialize_media(media)
        item["group_name"] = media.group.name
        item["group_slug"] = media.group.slug
        item["href"] = url_for("gallery.memories", slug=media.group.slug)
        items.append(item)
    return items


def _safe_unlock_next(target: str | None, slug: str) -> str:
    if is_safe_redirect(target) and target.startswith(f"/g/{slug}"):
        return target
    return url_for("gallery.group_intro", slug=slug)


# ---------------------------------------------------------------------------
# Landing
# ---------------------------------------------------------------------------
@bp.get("/")
def home():
    groups = list_groups()
    stats = group_stats([g.id for g in groups])
    cards = []
    for index, group in enumerate(groups, start=1):
        accessible = group_is_unlocked(group)
        cards.append(
            {
                "group": group,
                "index": index,
                "stats": stats.get(group.id, {"photos": 0, "videos": 0, "total": 0}),
                "cover_url": cover_url(group, accessible),
                "accessible": accessible,
            }
        )

    preview = []
    for media in recent_media(6):
        item = serialize_media(media)
        item["group_name"] = media.group.name
        item["group_slug"] = media.group.slug
        preview.append(item)

    hero_photos = [item for item in preview if item["media_type"] == "photo"][:3]
    reel = _reel_items(12)
    totals = {
        "groups": len(groups),
        "photos": sum(stats.get(g.id, {}).get("photos", 0) for g in groups),
        "videos": sum(stats.get(g.id, {}).get("videos", 0) for g in groups),
    }
    return render_template(
        "landing.html",
        cards=cards,
        preview=preview,
        hero_photos=hero_photos,
        reel=reel,
        totals=totals,
    )


# ---------------------------------------------------------------------------
# Group introduction
# ---------------------------------------------------------------------------
@bp.get("/g/<slug>")
def group_intro(slug: str):
    group = load_visible_group(slug)
    if not group_is_unlocked(group):
        return redirect(url_for("gallery.unlock", slug=slug, next=request.full_path.rstrip("?")))

    stats = group_stats([group.id]).get(group.id, {"photos": 0, "videos": 0, "total": 0})
    reel = _reel_items(12, group_id=group.id, only_public=False)
    all_groups = list_groups(include_inactive=is_admin())
    chapter = next((i for i, g in enumerate(all_groups, start=1) if g.id == group.id), None)
    return render_template(
        "group_intro.html",
        group=group,
        stats=stats,
        reel=reel,
        chapter=chapter,
        cover_url=cover_url(group, True),
    )


# ---------------------------------------------------------------------------
# Group unlock (only enforced when the studio enables locked mode)
# ---------------------------------------------------------------------------
@bp.route("/g/<slug>/unlock", methods=["GET", "POST"])
@limiter.limit(lambda: current_app.config["GROUP_UNLOCK_LIMIT"], methods=["POST"])
def unlock(slug: str):
    group = load_visible_group(slug)
    next_url = _safe_unlock_next(request.values.get("next"), slug)

    if not group.password_hash or not group_passwords_enforced() or group_is_unlocked(group):
        return redirect(next_url)

    if request.method == "POST":
        password = request.form.get("password", "")
        if group.check_password(password):
            grant_group_access(group)
            flash(f"Unlocked. Welcome to {group.name}.", "success")
            return redirect(next_url)
        flash("That password doesn’t open this chapter. Try again.", "error")

    return render_template("unlock.html", group=group, next_url=next_url)


# ---------------------------------------------------------------------------
# Memories gallery
# ---------------------------------------------------------------------------
@bp.get("/g/<slug>/memories")
def memories(slug: str):
    group = load_visible_group(slug)
    if not group_is_unlocked(group):
        return redirect(url_for("gallery.unlock", slug=slug, next=request.full_path.rstrip("?")))

    filter_name = normalize_filter(request.args.get("filter"))
    page = parse_positive_int(request.args.get("page"), 1)
    result = paginate_media(group.id, filter_name, page, clamp=True)
    items = [serialize_media(m) for m in result["items"]]
    counts = filter_counts(group.id)
    filters = [
        {"key": key, "label": FILTERS[key], "count": counts.get(key, 0)}
        for key in FILTER_ORDER
    ]
    stats = group_stats([group.id]).get(group.id, {"photos": 0, "videos": 0, "total": 0})
    return render_template(
        "gallery.html",
        group=group,
        items=items,
        result=result,
        filters=filters,
        filter_name=filter_name,
        stats=stats,
        cover_url=cover_url(group, True),
    )


@bp.get("/api/groups/<slug>/memories")
def memories_api(slug: str):
    group = load_visible_group(slug)
    if not group_is_unlocked(group):
        return jsonify({"ok": False, "error": "This gallery is locked."}), 403

    raw_filter = request.args.get("filter", "all")
    if raw_filter not in FILTERS:
        return jsonify({"ok": False, "error": "Unknown filter."}), 400

    page = parse_positive_int(request.args.get("page"), 1)
    raw_per_page = request.args.get("per_page")
    per_page = None
    if raw_per_page is not None:
        per_page = parse_positive_int(raw_per_page, current_app.config["MEMORIES_PER_PAGE"], maximum=current_app.config["MAX_PAGE_SIZE"])
    result = paginate_media(group.id, raw_filter, page, per_page=per_page)
    return jsonify(
        {
            "ok": True,
            "filter": raw_filter,
            "items": [serialize_media(m) for m in result["items"]],
            "pagination": {
                "page": result["page"],
                "per_page": result["per_page"],
                "total": result["total"],
                "pages": result["pages"],
                "has_prev": result["has_prev"],
                "has_next": result["has_next"],
                "next_page": result["next_page"],
            },
        }
    )


# ---------------------------------------------------------------------------
# Utility endpoints
# ---------------------------------------------------------------------------
@bp.get("/robots.txt")
def robots():
    return current_app.response_class(
        "User-agent: *\nDisallow: /\n", mimetype="text/plain"
    )


@bp.get("/healthz")
def healthz():
    try:
        db.session.execute(text("SELECT 1"))
    except Exception:  # pragma: no cover - health check failure path
        db.session.rollback()
        return jsonify({"status": "unavailable"}), 503
    return jsonify({"status": "ok"})
