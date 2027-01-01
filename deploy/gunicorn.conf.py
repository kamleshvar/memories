"""Gunicorn configuration for The Year We Lived.

Used by systemd:

    gunicorn --config deploy/gunicorn.conf.py app:app

Every value can be overridden through the environment.  The defaults bind to
loopback only; Nginx (or Cloudflare Tunnel) is expected to terminate TLS and
proxy to 127.0.0.1:8000.
"""

from __future__ import annotations

import multiprocessing
import os

# --- Socket -----------------------------------------------------------------
bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:8000")
backlog = 2048

# --- Workers ----------------------------------------------------------------
# Threads keep memory low on small VPS instances while still allowing large
# uploads and ffmpeg/Pillow work to overlap.  SQLite handles the short writes.
workers = int(
    os.environ.get(
        "GUNICORN_WORKERS", str(min(4, multiprocessing.cpu_count() * 2 + 1))
    )
)
worker_class = os.environ.get("GUNICORN_WORKER_CLASS", "gthread")
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
worker_tmp_dir = "/dev/shm"

# --- Timeouts ---------------------------------------------------------------
# A 500 MB upload or a long video conversion over a phone connection can take
# minutes.  Nginx uses matching proxy_read_timeout / proxy_send_timeout values.
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "900"))
graceful_timeout = 30
keepalive = 5

# --- Logging ----------------------------------------------------------------
accesslog = os.environ.get("GUNICORN_ACCESS_LOG", "-")
errorlog = os.environ.get("GUNICORN_ERROR_LOG", "-")
loglevel = os.environ.get("GUNICORN_LOG_LEVEL", "info")
capture_output = True
access_log_format = '%({x-forwarded-for}i)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s" %(D)sus'

# --- Reverse proxy trust ----------------------------------------------------
# Gunicorn is only reachable on loopback; Nginx/Cloudflare set the forwarded
# headers that Werkzeug's ProxyFix consumes (TRUST_PROXY_COUNT).
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")
secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}
proxy_protocol = False
proxy_allow_ips = "127.0.0.1"

# Reuse the listening socket cleanly across restarts; do not daemonize (systemd
# supervises the process).
reuse_port = False
daemon = False
pidfile = None


def on_starting(server):  # pragma: no cover - operational logging only
    server.log.info(
        "The Year We Lived starting: bind=%s workers=%s threads=%s timeout=%ss",
        bind,
        workers,
        threads,
        timeout,
    )
