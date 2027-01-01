# The Year We Lived — 2026

A private, cinematic memories archive for a group of friends: photo and video
galleries organised into chapters (groups), with a slow animated photo reel, a
full-screen lightbox, downloads of original photos and videos, and a
password-protected Studio for uploading and curating everything.

Built with Flask, SQLite and vanilla JavaScript (GSAP + ScrollTrigger for
public motion, no build step). The design is deliberately monochrome — black,
white and warm grey, serif headlines, polaroid framing — and respects
`prefers-reduced-motion`.

---

## Current archive (this machine)

| | |
|---|---|
| Chapter | **Friends** (`/g/friends`) — 57 photographs, no videos |
| Group password | `friends who are growing together` |
| Access mode | `locked` (the password is required; unlock lasts 12 hours per browser) |
| Studio password | `2k26` (development default — change before going public, see below) |
| Source folder | `/home/kamleshvar/memories` — left untouched; files were copied into `storage/` |

The archive was imported with the folder importer and then scanned for
duplicates. Two duplicates were removed automatically:

* `Pasted image (48).png` — byte-identical to `Pasted image (47).png`
* `Pasted image (34).png` — pixel-identical 800×600 copy of `IMG_20260227_155144103_HDR_AE.jpg`

The originals in `/home/kamleshvar/memories` were not modified or deleted.
The folder contained only photographs (JPG, PNG and 2 HEIC), no videos.

---

## Quick start (development)

```bash
cd cherished-memories
python -m venv .venv && source .venv/bin/activate      # Python 3.12+
pip install -r requirements.txt
cp .env.example .env                                    # edit SECRET_KEY at least

flask --app app db upgrade                              # create/upgrade schema
python app.py                                           # http://127.0.0.1:5000
```

`HOST`, `PORT` and `FLASK_DEBUG` control the development server. For example
`PORT=8080 python app.py`.

Useful pages:

| URL | What it is |
|---|---|
| `/` | Landing page: hero, The Collective (chapters), **The Reel**, Scenes |
| `/g/<slug>` | Chapter intro with its own photo reel and cover |
| `/g/<slug>/memories` | Chapter gallery with filters, masonry and paging |
| `/g/<slug>/unlock` | Password gate when locked mode is on |
| `/admin/login` | Studio login (password `2k26` in development) |
| `/healthz` | JSON health check for monitoring (`{"status":"ok"}`) |

If the database or tables are missing, `python app.py` creates them and syncs the
admin account on start-up (`SYNC_ADMIN_ON_STARTUP=true` by default). In
production use migrations instead (see Deployment).

---

## Features

### Public

* **Animated photo reel** — every chapter intro and the landing page (after
  The Collective) play a slow Ken Burns slideshow: blurred ambient backdrop,
  cross-fades, alternating drift direction, counter, caption, chapter link,
  previous / pause-play / next buttons, progress bar and a film-strip of
  thumbnails. Autoplay runs only while the reel is on screen and the tab is
  visible; arrow keys, touch swipe, thumbnails and the toggle all work. With
  `prefers-reduced-motion: reduce` it starts paused on the first frame and only
  plays when the visitor presses play. Reels sample up to 12 photographs
  evenly, oldest first, and respect locked mode (photos from locked chapters
  never appear until that chapter is unlocked). A single photograph renders as
  a still reel without a film strip.
* **Chapters** — the landing page lists every active group with cover,
  chapter number, description, photo/video counts and lock state.
* **Gallery** — All / Photographs / Videos / Funny / Special / Unforgettable
  filters, CSS-column masonry, lazy-loaded thumbnails, "Load more" pagination
  with `history.replaceState` (filters and page survive reload and Back/Forward),
  and a JSON API at `/api/groups/<slug>/memories`.
* **Lightbox** — keyboard navigation (`←`, `→`, `Esc`), zoom, swipe on touch,
  captions and dates, HTML5 video playback with HTTP Range seeking, and a
  **Download** button for the original file (photographs and videos both).
* **Downloads** — `GET /media/<id>/download` streams the stored original
  (`Content-Disposition: attachment`, private/no-store). It uses the same
  authorisation as media itself: admins can always download; visitors must be
  able to see the chapter (active group, password unlocked when in locked
  mode). Downloads never expose locked or hidden chapters.

### Studio (admin)

* One administrator account (`ADMIN_PASSWORD_HASH` preferred, or
  `ADMIN_PASSWORD` hashed at start-up), optional admin session idle/absolute
  timeouts, CSRF on every form and rate-limited login.
* Groups: create, edit, set cover, description and password, hide/show
  (inactive groups disappear from public pages) and delete.
* Uploads: drag-and-drop / multi-file upload of JPEG, PNG, WebP, GIF, **HEIC/HEIF**,
  MP4, M4V and WebM. HEIC photos are converted to full-resolution JPEG originals;
  thumbnails and gallery display variants are WebP. Videos get an extracted
  poster frame and a WebP thumbnail (via bundled `imageio-ffmpeg`; nothing to
  install). Originals are preserved byte-for-byte for photos that are already
  JPEG/PNG/WebP/GIF and for all videos.
* Media library: search/filter, edit caption, category, date and category flags,
  delete (removes all stored variants), set group cover.
* Settings: switch **Access mode** between `open` and `locked`.

### Access modes

* **open** — every active chapter is publicly readable (no group passwords).
  Useful for a private preview behind an unlisted domain.
* **locked** — visitors see the landing page, chapter intro covers and
  descriptions, but a chapter listing opens the password gate until the correct
  group password is entered. Unlock is stored server-side in the signed session
  for 12 hours (`GROUP_UNLOCK_HOURS`). Chapters without a password stay open.
  The photo reel only includes photographs from chapters the visitor can open.

Switch mode from the Studio → Settings page or the CLI:

```bash
flask --app app set-access-mode locked
flask --app app set-access-mode open
```

The site is currently in `locked` mode. The Friends password is
`friends who are growing together`.

---

## Importing a folder of memories

```bash
flask --app app import-folder /home/kamleshvar/memories \
  --group "Friends" \
  --password "friends who are growing together" \
  --description "The people who were there for all of it." \
  --cover /home/kamleshvar/memories/IMG_20260227_141019519_HDR_PORTRAIT.jpg
```

Options: `--category general|funny|special|unforgettable`, `--date YYYY-MM-DD`
(forces one capture date), `--recursive` (also scan sub-folders).

Behaviour:

* **Read-only**: source files are only read; supported files are copied into
  `storage/` (originals) and `storage/thumbnails/`. Nothing in the source
  folder is renamed, moved or deleted.
* **Idempotent**: the group is matched by slug and reused. Files whose name
  stem already exists in the group are skipped as "Already in this group".
* **Duplicate-safe**: a file that is byte-identical *or* visually identical
  (same picture re-saved in another format) to anything already in the group is
  skipped as "Duplicate of a memory already in this group".
* **Dates**: EXIF `DateTimeOriginal` / `DateTime` when present, otherwise the
  file's modification date. `--date` overrides both.
* Videos: MP4, M4V and WebM are imported. `.mov` files are reported as
  unsupported — convert them to MP4 first
  (`ffmpeg -i clip.mov -c:v libx264 -pix_fmt yuv420p clip.mp4`) and re-run.

### Finding and removing duplicates

```bash
flask --app app dedupe-media                 # dry run: report only
flask --app app dedupe-media --apply         # delete duplicates + their files
flask --app app dedupe-media --group friends # limit to one chapter
```

Two layers of comparison are used, scoped **within each group** (the same
frame may legitimately belong to two chapters; cross-chapter copies are never
removed):

1. **Exact** — identical SHA-256 of the stored original.
2. **Visual** — 64-bit difference hash within 2 bits *and* 16×16 RGB thumbprint
   RMSE ≤ 2.0. This catches the same photograph saved twice in different formats
   or at different JPEG qualities without merging merely similar frames.

The oldest record (lowest id) is kept; newer copies are deleted together with
their original, thumbnail and display files. The command is idempotent (`No
duplicate photographs found.` on a clean archive) and never touches source
folders outside storage.

---

## Configuration

All settings are environment variables, optionally loaded from `.env` in the
project root (see `.env.example`). The most important ones:

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `development` | `production` enables strict start-up checks and HTTPS URL building |
| `SECRET_KEY` | dev placeholder | ≥32 random chars; generate with `python -c "import secrets; print(secrets.token_hex(48))"` |
| `ADMIN_PASSWORD_HASH` | empty | Preferred. Generate with `python -c "from werkzeug.security import generate_password_hash as g; print(g('…'))"` |
| `ADMIN_PASSWORD` | `2k26` | Development default; hashed at start-up. Must be changed in production if no hash is set |
| `SITE_DOMAIN` | `kamleshvar.online` | Used for canonical URLs / metadata |
| `DATABASE_URL` | `sqlite:///instance/memories.db` | Absolute form: `sqlite:////var/www/cherished-memories/instance/memories.db` |
| `STORAGE_ROOT` | `./storage` | Where originals, thumbnails and covers are stored |
| `SESSION_COOKIE_SECURE` | `false` | Must be `true` in production (HTTPS only) |
| `SESSION_HOURS`, `ADMIN_IDLE_MINUTES`, `ADMIN_ABSOLUTE_HOURS`, `GROUP_UNLOCK_HOURS` | `8`, `60`, `12`, `12` | Session / unlock lifetimes |
| `ADMIN_LOGIN_LIMIT`, `GROUP_UNLOCK_LIMIT` | `5 per minute;20 per hour`, `8 per minute;30 per hour` | Flask-Limiter expressions |
| `RATELIMIT_STORAGE_URI` | `memory://` | Per-process by default — use `redis://127.0.0.1:6379` with multiple workers |
| `MAX_UPLOAD_TOTAL_MB`, `MAX_PHOTO_MB`, `MAX_VIDEO_MB`, `MAX_COVER_MB` | `600`, `25`, `500`, `20` | Upload limits (friendly 413 page/JSON when exceeded) |
| `MAX_FILES_PER_UPLOAD` | `30` | Files per upload batch |
| `MEMORIES_PER_PAGE` | `12` | Gallery page size (max 24) |
| `TRUST_PROXY_COUNT` | `1` | Number of proxies whose `X-Forwarded-*` headers are trusted |
| `SYNC_ADMIN_ON_STARTUP` | `true` | Apply `ADMIN_PASSWORD(_HASH)` whenever the app starts |
| `AUTO_CREATE_TABLES` | `false` | Create missing tables automatically (dev convenience) |
| `BACKUP_DIR` | `./backups` | Used by `deploy/backup.py` |

Start-up validation: with `APP_ENV=production` the app refuses to boot if
`SECRET_KEY` is the dev default or shorter than 32 characters, if the admin
password is still `2k26` (with no hash), or if `SESSION_COOKIE_SECURE` is not
true.

---

## Tests

```bash
pytest -q
```

The suite covers access control (open/locked, unlock, hidden groups), admin
auth and CSRF, rate limiting, uploads (photos, videos, HEIC, fake HEIC, size
limits), gallery API/filters/pagination, public error pages, downloads and the
folder importer, the photo reel, duplicate detection/removal, and
backup/restore. Playwright is not required for the test suite.

Manual/browser checks performed for this release: reel autoplay, pause/play,
next/prev, thumbnails, keyboard and swipe on desktop and 390×844 mobile;
reduced-motion starts paused; lightbox downloads for photographs and videos on
the real archive and on an open-mode demo copy.

---

## Production deployment

Target: Ubuntu/Debian VPS, project at `/var/www/cherished-memories`, Gunicorn
on loopback `127.0.0.1:8000`, Nginx terminating TLS.

1. **System packages**

   ```bash
   sudo apt update
   sudo apt install -y python3-venv python3-pip nginx certbot python3-certbot-nginx
   sudo adduser --system --group --home /var/www/cherished-memories www-data   # already exists on most systems
   ```

2. **Code and virtualenv**

   ```bash
   sudo mkdir -p /var/www/cherished-memories && sudo chown -R www-data:www-data /var/www/cherished-memories
   # copy the project into /var/www/cherished-memories
   cd /var/www/cherished-memories
   sudo -u www-data python3 -m venv .venv
   sudo -u www-data .venv/bin/pip install -r requirements.txt
   ```

3. **`.env` for production**

   ```ini
   APP_ENV=production
   SECRET_KEY=<96-char random hex>
   ADMIN_PASSWORD_HASH=<werkzeug hash of a strong password>
   ADMIN_PASSWORD=
   SITE_DOMAIN=kamleshvar.online
   DATABASE_URL=sqlite:////var/www/cherished-memories/instance/memories.db
   STORAGE_ROOT=/var/www/cherished-memories/storage
   SESSION_COOKIE_SECURE=true
   RATELIMIT_STORAGE_URI=redis://127.0.0.1:6379   # optional but recommended with several workers
   TRUST_PROXY_COUNT=1
   ```

   `chmod 600 .env` and make sure it is owned by `www-data`. Do not reuse the
   development `2k26` password.

4. **Database**

   ```bash
   sudo -u www-data .venv/bin/flask --app app db upgrade
   sudo -u www-data .venv/bin/flask --app app sync-admin   # apply the password hash immediately
   ```

   Move an existing archive with `instance/memories.db` and `storage/` (or use
   the backup script below).

5. **systemd service**

   ```bash
   sudo cp deploy/cherished-memories.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now cherished-memories
   sudo systemctl status cherished-memories
   journalctl -u cherished-memories -f
   ```

   The unit runs Gunicorn (`deploy/gunicorn.conf.py`: `gthread`, 4 threads per
   worker, 900 s timeout for large uploads, loopback bind only) with a hardened
   sandbox and write access only to `instance/` and `storage/`.

6. **Nginx + HTTPS**

   ```bash
   sudo cp deploy/nginx.conf /etc/nginx/sites-available/cherished-memories
   sudo ln -s /etc/nginx/sites-available/cherished-memories /etc/nginx/sites-enabled/
   sudo rm -f /etc/nginx/sites-enabled/default
   sudo nginx -t && sudo systemctl reload nginx
   sudo certbot --nginx -d kamleshvar.online -d www.kamleshvar.online
   ```

   The Nginx config redirects HTTP→HTTPS, keeps ACME challenges reachable,
   serves `/static/` directly, disables request/response buffering for
   `/admin/api/`, `/media/` and `/api/` (so large uploads, video seeking and
   downloads stream), allows 620 MB bodies (the app enforces 600 MB with a
   friendly 413), and sets matching 900 s timeouts. Replace `kamleshvar.online`
   with your domain if different. Behind Cloudflare's proxy, enable the
   `real_ip` module snippet included at the top of the file so rate limits see
   visitor IPs; otherwise set `TRUST_PROXY_COUNT=0` if Nginx is not in front.

   If you use Cloudflare Tunnel instead of opening ports 80/443, point the
   tunnel at `http://127.0.0.1:8000`, keep `TRUST_PROXY_COUNT=1`, and skip the
   certbot step; still set `SESSION_COOKIE_SECURE=true`.

7. **Smoke check**

   ```bash
   curl -s https://kamleshvar.online/healthz        # {"status":"ok"}
   curl -sI https://kamleshvar.online/ | head -5
   curl -s -o /dev/null -w '%{http_code}\n' https://kamleshvar.online/admin/login
   ```

   Check that `/g/friends` shows the password gate in locked mode and that
   uploading a photo and downloading its original work through the public site.

### Updates

```bash
cd /var/www/cherished-memories
sudo -u www-data .venv/bin/pip install -r requirements.txt
sudo -u www-data .venv/bin/flask --app app db upgrade
sudo systemctl restart cherished-memories
```

### Rolling back the admin password / access mode

```bash
flask --app app set-access-mode open     # or locked
flask --app app sync-admin               # after editing .env and restarting
```

---

## Backup and restore

`deploy/backup.py` uses SQLite's online backup API (safe while the service is
running, includes WAL content), verifies the snapshot, and packs the database
plus the whole `storage/` tree into `backups/cherished-memories-<timestamp>.tar.gz`.
It keeps the newest 14 archives by default.

```bash
# Create a backup (uses DATABASE_URL, STORAGE_ROOT and BACKUP_DIR from .env/env)
python deploy/backup.py backup
python deploy/backup.py backup --keep 30

# Restore (STOP the service first)
sudo systemctl stop cherished-memories
python deploy/backup.py restore backups/cherished-memories-20260101-030000.tar.gz --yes
sudo systemctl start cherished-memories
```

Restore first validates every member path and the database's
`PRAGMA integrity_check`, takes a safety archive named
`cherished-memories-pre-restore-<timestamp>.tar.gz` unless
`--no-safety-backup` is given, swaps in the old database and `storage/`, and
removes stale `-wal` / `-shm` / `-journal` files. Without `--yes` it refuses to
touch anything.

Nightly cron example (03:15, run as `www-data`, log to syslog):

```cron
15 3 * * * cd /var/www/cherished-memories && .venv/bin/python deploy/backup.py backup --keep 14 >> /var/log/cherished-memories-backup.log 2>&1
```

Copy `backups/` off the server regularly (rsync, restic, object storage) —
a backup on the same disk is not a disaster plan. `backups/` is git-ignored.

---

## Security notes

* Passwords are stored only as Werkzeug hashes; the admin password is never
  rendered into HTML/JS. The group password gate compares hashes server-side.
* Session cookies are `HttpOnly`, `SameSite=Lax`, and `Secure` in production;
  admin sessions also expire after idle and absolute timeouts.
* CSRF tokens protect login, unlock, uploads and every Studio form (including
  the JSON upload API via the `X-CSRFToken` header). Failed CSRF returns a
  friendly 400 page/JSON.
* Login and unlock endpoints are rate-limited per IP; uploads are validated by
  real content sniffing (magic bytes / Pillow) rather than file extension, with
  size limits at app and proxy level.
* Media routes re-check authorisation on every request (admin, active group,
  unlocked group); paths are resolved from database filenames only, so ID
  enumeration and path traversal do not expose files. Hidden groups (inactive)
  and their media/covers return 404 to visitors.
* Downloads set `Content-Disposition: attachment` with a sanitised filename and
  `Cache-Control: private, no-store`.
* A strict Content-Security-Policy (`default-src 'self'`, no inline scripts),
  `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` and
  `Permissions-Policy` are sent by the app.
* Custom 400/403/404/413/429/500 pages (JSON for API paths) avoid leaking
  internals.
* Uploaded files are stored outside static directories and only served through
  the authorised `/media/...` routes.
* Keep `.env` private (mode 600), never commit it, and rotate `SECRET_KEY`
  (which invalidates sessions) if it leaks.

---

## Project layout

```
app.py                     canonical entry point: WSGI app + `python app.py`
run.py                     alias re-exporting app/main
config.py                  env-driven configuration
yearbook/
  __init__.py              app factory, CLI commands, error handlers, CSP
  models.py                Admin, Group, Media, Setting
  auth/                    Studio login/logout (rate limited)
  admin/                   Studio pages, upload API, media/group management
  gallery/                 landing, chapter intro, gallery, API, unlock, healthz
  media/                   protected original / thumbnail / display / stream / download / covers
  services/                storage pipeline, uploads, media queries, access, importer, dedupe
  templates/               Jinja templates (public pages, Studio, errors, reel partial)
  static/css/main.css      monochrome design system, reel, lightbox, responsive, reduced motion
  static/js/               public.js (motion), gallery.js (filters + lightbox), reel.js, admin.js
  static/vendor/           GSAP + ScrollTrigger (self-hosted)
migrations/                Flask-Migrate / Alembic history
deploy/
  gunicorn.conf.py         Gunicorn config (loopback, gthread, 900 s timeout)
  cherished-memories.service  systemd unit (www-data, sandboxed)
  nginx.conf               HTTPS reverse proxy, streaming, upload headroom
  backup.py                backup / restore tool
storage/                   runtime media: photos/, videos/, thumbnails/, covers/
instance/                  SQLite database (runtime, git-ignored)
backups/                   backup archives (runtime, git-ignored)
tests/                     pytest suite
```

## Commands reference

```bash
flask --app app db upgrade                     # apply migrations
flask --app app init-db                        # create tables + sync admin (fresh dev DB)
flask --app app sync-admin                     # apply ADMIN_PASSWORD(_HASH) to the admin row
flask --app app ping-db                        # check the database connection
flask --app app set-access-mode open|locked    # switch access policy
flask --app app dedupe-media [--apply] [--group SLUG]
flask --app app import-folder FOLDER --group NAME [--password …] [--description …]
                                               [--category general|funny|special|unforgettable]
                                               [--date YYYY-MM-DD] [--cover PATH] [--recursive]
python deploy/backup.py backup [--keep N]
python deploy/backup.py restore ARCHIVE --yes [--no-safety-backup]
gunicorn --config deploy/gunicorn.conf.py app:app
```

## Troubleshooting

* **"Unsafe production configuration" on start** — set a long random
  `SECRET_KEY`, a strong `ADMIN_PASSWORD_HASH` (or non-`2k26` password) and
  `SESSION_COOKIE_SECURE=true` in `.env`.
* **413 on large uploads** — raise `MAX_UPLOAD_TOTAL_MB` (and
  `client_max_body_size` in Nginx) or upload in smaller batches.
* **A `.mov` file was skipped by the importer** — convert it to MP4 first.
* **Login says the security token expired** — refresh the page and retry; the
  CSRF token is bound to the session and expires after 12 hours.
* **Too many requests** — wait for the rate-limit window or adjust
  `ADMIN_LOGIN_LIMIT` / `GROUP_UNLOCK_LIMIT`; with several workers use Redis
  for `RATELIMIT_STORAGE_URI` so limits are shared.
* **Videos have no poster/thumbnail** — the bundled `imageio-ffmpeg` binary
  performs the extraction; check the application log for `ffmpeg` errors and
  make sure the upload is a valid MP4/WebM.
* **A restored site shows old data** — stop the service before restoring, and
  make sure you restored the archive that matches the database and storage you
  expect (the script prints the safety-backup path it created).
