"""HTTP surface the frame and a browser talk to.

GET  /frame.json   {hash, size, sleep_minutes, ...}: cheap; the frame compares hash
GET  /frame.png    the poster as a 4-bit indexed PNG whose indices are panel inks
GET  /preview.png  the same poster in the inks' real-world colours, for browsers
GET  /alert.json   {id, [mode, min_gap_s]}: what the frame polls between wakes
GET  /ota/almanac_frame.py   the signed frame release (404 if none)
GET  /healthz      ok
POST /shuffle      pick a different photo for the rest of today
POST /mode?set=radar|normal   radar mode (button C; see radar.py)
POST /dismiss      hide the warning map in force, or show it again (button D)
GET  /             a small status page with the preview

Add ?at=2026-11-10T21:30 to any GET to render for another moment (debugging).
make_handler(app) builds the request handler class for an Almanac.
"""

import io
import json
from datetime import datetime
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from . import radar as radar_mod
from .palette import to_preview

RADAR_FIRST_FRAME_WAIT_S = 20  # how long POST /mode?set=radar waits for a first frame


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "inky-almanac/1.0"

        def _send(self, status, body, ctype, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, status=HTTPStatus.OK):
            self._send(status, json.dumps(obj).encode(), "application/json")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            url = urlparse(self.path)
            at = parse_qs(url.query).get("at", [None])[0]
            try:
                now = app.now(at)
            except ValueError:
                return self._json({"error": "bad ?at="}, HTTPStatus.BAD_REQUEST)
            try:
                if url.path == "/frame.json":
                    if not at:
                        app.saw_frame(self.client_address[0])
                    return self._json(app.frame_info(now))
                if url.path == "/frame.png":
                    want = parse_qs(url.query).get("h", [None])[0]
                    if want:
                        p = app.by_hash(want)
                        if p is None:  # gone (shuffled or evicted): the frame re-reads /frame.json
                            return self._json({"error": "unknown hash"}, HTTPStatus.NOT_FOUND)
                    else:
                        p = app.poster(now)
                    return self._send(HTTPStatus.OK, p["png"], "image/png", {"ETag": p["hash"]})
                if url.path == "/preview.png":
                    buf = io.BytesIO()
                    to_preview(app.poster(now)["canvas"]).save(buf, "PNG")
                    return self._send(HTTPStatus.OK, buf.getvalue(), "image/png")
                if url.path == "/ota/almanac_frame.py":
                    try:
                        body = (app.ota_dir / "almanac_frame.py").read_bytes()
                    except OSError:
                        return self._json({"error": "no release"}, HTTPStatus.NOT_FOUND)
                    return self._send(HTTPStatus.OK, body, "text/x-python")
                if url.path == "/alert.json":
                    return self._json(app.alert_info(now))
                if url.path == "/healthz":
                    return self._send(HTTPStatus.OK, b"ok\n", "text/plain")
                if url.path == "/":
                    info = app.frame_info(now)
                    info["conditions"] = app.poster(now)["conditions"]
                    if app.last_seen:
                        seen = datetime.fromtimestamp(app.last_seen[0], app.tz)
                        info["frame_last_seen"] = f"{seen:%a %H:%M} from {app.last_seen[1]}"
                    else:
                        info["frame_last_seen"] = "not since the server started"
                    return self._send(HTTPStatus.OK, _index(info).encode(), "text/html; charset=utf-8")
            except Exception as e:  # never let one bad render kill the server
                self.log_error("render failed: %r", e)
                return self._json({"error": "render failed"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self):
            url = urlparse(self.path)
            if url.path in ("/shuffle", "/mode", "/dismiss"):
                origin = self.headers.get("Origin")
                if origin and urlparse(origin).netloc != self.headers.get("Host"):
                    return self._json({"error": "cross-origin"}, HTTPStatus.FORBIDDEN)
            if url.path == "/mode":
                mode = parse_qs(url.query).get("set", [None])[0]
                if mode not in radar_mod.MODES:
                    return self._json({"error": "set=radar or set=normal"}, HTTPStatus.BAD_REQUEST)
                if mode == radar_mod.RADAR and not app.radar_available:
                    return self._json({"error": "no radar configured"}, HTTPStatus.CONFLICT)
                try:
                    app.set_mode(mode, wait_s=RADAR_FIRST_FRAME_WAIT_S)
                except Exception as e:
                    self.log_error("mode change failed: %r", e)
                    return self._json({"error": "mode change failed"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                if "text/html" in self.headers.get("Accept", ""):
                    return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", {"Location": "/"})
                return self._json({"mode": mode})
            if url.path == "/dismiss":
                try:
                    state = app.toggle_dismiss(app.now())
                except Exception as e:
                    self.log_error("dismiss failed: %r", e)
                    return self._json({"error": "dismiss failed"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                if "text/html" in self.headers.get("Accept", ""):
                    return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", {"Location": "/"})
                return self._json({"warning_map": state})
            if url.path == "/shuffle":
                try:
                    n = app.shuffle(app.now())
                except Exception as e:
                    self.log_error("shuffle failed: %r", e)
                    return self._json({"error": "shuffle failed"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                if "text/html" in self.headers.get("Accept", ""):
                    return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", {"Location": "/"})
                return self._json({"shuffle": n})
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    return Handler


def _index(info):
    rows = "".join(f"<tr><th>{escape(str(k))}</th><td>{escape(str(v))}</td></tr>" for k, v in info.items())
    return f"""<!doctype html><meta charset=utf-8><title>Inky Almanac</title>
<style>body{{font:15px system-ui;margin:2em;max-width:820px}}img{{width:800px;border:1px solid #888}}
th{{text-align:left;padding-right:1em}}</style>
<h1>Inky Almanac</h1><img src="/preview.png" alt="poster preview">
<table>{rows}</table>
<form method=post action=/shuffle><button>Different photo</button></form>
<form method=post action="/mode?set={"normal" if info.get("mode") == "radar" else "radar"}"><button>{
"Back to the photo" if info.get("mode") == "radar" else "Radar mode"}</button></form>
{"" if not info.get("warning_map") else '<form method=post action=/dismiss><button>' + (
"Show the warning map" if info["warning_map"] == "dismissed" else "Dismiss the warning map") + "</button></form>"}
<p>The frame picks up a change at its next wake (or press A on the frame).</p>"""
