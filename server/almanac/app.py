"""HTTP service the frame polls.

GET  /frame.json   {hash, size, sleep_minutes, ...}: cheap; the frame compares hash
GET  /frame.png    the poster as a 4-bit indexed PNG whose indices are panel inks
GET  /preview.png  the same poster in the inks' real-world colours, for browsers
GET  /alert.json   {id, [mode, min_gap_s]}: what the frame polls between wakes
POST /shuffle      pick a different photo for the rest of today
POST /mode?set=radar|normal   radar mode (button C; see radar.py)
POST /dismiss      hide the warning map in force, or show it again (button D)
GET  /             a small status page with the preview

Add ?at=2026-11-10T21:30 to any GET to render for another moment (debugging).
"""

import hashlib
from html import escape
import io
import json
import threading
import time
from datetime import datetime
from pathlib import Path
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from . import conditions, facts, observed, providers, radar as radar_mod, schedule
from .config import Config
from .anchor import anchor_temps
from .domain import apply_outlook
from .providers.cache import offline
from .palette import to_preview
from .render import render


ALERT_POLL_MINUTES = 2  # how often a USB-powered frame asks /alert.json
ALERT_REFRESH_S = 90  # how often the renderer re-reads the hazard feeds
OBS_CHECK_S = 60  # how often to ask the observations provider (it rate-limits itself)
DEFAULT_FORECAST_TTL_S = 20 * 60  # for a forecast provider that doesn't say
RADAR_CHECK_S = 60  # how often the radar fetcher wakes in radar mode (the provider keeps to its cadence)
RADAR_FIRST_FRAME_WAIT_S = 20  # how long POST /mode?set=radar waits for a first frame
LIVE_SLACK_S = 120  # a `now` this close to the clock is live, not a ?at= render


class Almanac:
    def __init__(self, cfg, *, weather_loader=None, photo_loader=None, conditions_loader=None, bom_loader=None,
                 observations_loader=None, radar_loader=None):
        self.cfg = cfg
        self.tz = ZoneInfo(cfg.timezone)
        self.cfg.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._cache = {}
        # Requests read caches only (the providers get the offline
        # transport); refresh_feeds() (a background thread in production)
        # does the network work, so a slow or dead feed can never make the
        # frame's 60 s poll time out.
        p = self.providers = providers.build(cfg, get_text=offline)
        self._weather = weather_loader or (lambda: p.forecast.forecast() if p.forecast else None)
        self._photo = photo_loader or (lambda day, shuffle: p.photos.photo_for(day, shuffle) if p.photos else None)
        self._bom = bom_loader or (lambda: p.outlook.outlook() if p.outlook else {})
        self._conditions = conditions_loader or (
            lambda day, tomorrow, from_hour: conditions.load(cfg, day, tomorrow, from_hour=from_hour, providers=p)
        )
        self._observations = observations_loader or (
            lambda now: observed.summarise(p.observations.logs(), now) if p.observations else None
        )
        self.ota_dir = Path(__file__).resolve().parents[1] / "ota"  # signed frame release
        self._seen_path = cfg.cache_dir / "frame-last-seen.json"
        try:  # (unix time, client address) of the frame's last poll
            self.last_seen = tuple(json.loads(self._seen_path.read_text()))
        except (OSError, ValueError):
            self.last_seen = None
        self.on_change = []  # callbacks run after /shuffle (USB mode pushes at once)
        self._held_fact = None  # (since, minutes, id, drawn state, slot): see _fact_alert
        self._held_lock = threading.Lock()
        # Radar mode (button C). The request path only reads the radar
        # provider's store; the radar thread in main() fetches, and only in
        # radar mode (radar_tick).
        radar = radar_loader or (lambda now: p.radar.latest(now.timestamp()) if p.radar else None)
        self.radar = radar_mod.RadarMode(cfg.cache_dir / "radar-mode.json", (cfg.latitude, cfg.longitude), radar)
        self.radar_available = radar_loader is not None or p.radar is not None
        self.radar_wanted = threading.Event()  # wakes the radar thread
        self.radar_fetched = threading.Event()  # set after each radar fetch attempt

    # -- a dismissed warning map (button D) survives restarts
    def _dismiss_path(self):
        return self.cfg.cache_dir / "dismissed-warning.json"

    def dismissed_key(self):
        try:
            return json.loads(self._dismiss_path().read_text()).get("key") or ""
        except (OSError, ValueError, AttributeError):
            return ""

    def _set_dismissed(self, key):
        """Save (or clear, with "") the dismissal. Raises OSError: a press
        that didn't stick must not be reported as done."""
        if key:
            tmp = self._dismiss_path().with_suffix(".tmp")
            tmp.write_text(json.dumps({"key": key}))
            tmp.replace(self._dismiss_path())
        else:
            self._dismiss_path().unlink(missing_ok=True)

    def _forget_dismissal(self, now, why):
        if not self._live(now):
            return  # a ?at= render never changes state
        try:
            self._set_dismissed("")
        except OSError as e:
            print(f"dismissal not cleared ({why}): {e!r}", flush=True)

    def apply_dismissal(self, cond, now):
        """Hide a dismissed warning map (in place): the photo comes back, and
        the warning shows as a badge over it. Returns "shown", "dismissed",
        or "" when there is no warning map. A dismissal holds while the
        warnings covering home stay the same (bom_warning_maps.warning_key) and
        lapses once none is in force, so the next one always shows."""
        warning = getattr(cond, "warning", None)
        held = self.dismissed_key()
        if warning is None:
            # All clear only on usable BOM data: during a feed outage the
            # warning just isn't visible, and must come back still dismissed.
            if held and "BOM" not in (cond.unavailable or []) and not any(
                    h.specific and h.source == "BOM" for h in cond.hazards):
                self._forget_dismissal(now, "no warning in force")
            return ""
        if held and held == warning.key:
            cond.warning = None
            return "dismissed"
        if held:
            # A different set of warnings: this dismissal is over. Kept, it
            # would silently hide the map again once the set changed back.
            self._forget_dismissal(now, "different warnings")
        return "shown"

    def toggle_dismiss(self, now):
        """Button D: dismiss the warning map in force, or bring a dismissed
        one back. Returns the new state ("dismissed", "shown" or "")."""
        day, is_tomorrow = schedule.poster_day(now, self.cfg.tomorrow_from_hour)
        cond = self.conditions(day, is_tomorrow, now)
        warning = getattr(cond, "warning", None)
        if warning is None:
            return ""
        state = "shown" if self.dismissed_key() == warning.key else "dismissed"
        self._set_dismissed(warning.key if state == "dismissed" else "")
        with self._lock:
            self._cache.clear()
        for callback in self.on_change:
            callback()
        return state

    # -- shuffle state survives restarts, resets each day
    def _shuffle_path(self):
        return self.cfg.cache_dir / "shuffle.json"

    def shuffle_count(self, day):
        try:
            s = json.loads(self._shuffle_path().read_text())
            return s["n"] if s.get("day") == day.isoformat() else 0
        except (OSError, ValueError, KeyError):
            return 0

    def shuffle(self, now):
        day, _ = schedule.poster_day(now, self.cfg.tomorrow_from_hour)
        n = self.shuffle_count(day) + 1
        tmp = self._shuffle_path().with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": day.isoformat(), "n": n}))
        tmp.replace(self._shuffle_path())
        with self._lock:
            self._cache.clear()
        for callback in self.on_change:
            callback()
        return n

    def saw_frame(self, address):
        self.last_seen = (time.time(), address)
        try:
            self._seen_path.write_text(json.dumps(self.last_seen))
        except OSError:
            pass

    def now(self, at=None):
        if at:
            return datetime.fromisoformat(at).replace(tzinfo=self.tz)
        return datetime.now(self.tz)

    def forecast(self):
        """The model forecast with the official daily outlook over it: its
        daily numbers replace the model's, and the model's hourly
        temperatures are anchored to its max and min (anchor.py), so the
        chart, the coming hour and the facts agree with the header.
        Cache-only (the loaders read disk caches), so cheap enough for the
        frame's alert poll."""
        forecast = self._weather()
        if forecast is not None:
            try:  # official daily numbers over the model's (optional)
                days = self._bom()
                for d, b in days.items():
                    apply_outlook(forecast.day(d), b)
                anchor_temps(forecast, days)
            except Exception as e:
                print(f"outlook overlay failed: {e!r}", flush=True)
        return forecast

    def observed(self, now):
        """What the stations have seen (observed.Observed), or None. Cache-only."""
        try:  # observations are optional; never let them take the poster down
            return self._observations(now)
        except Exception as e:
            print(f"observations failed: {e!r}", flush=True)
            return None

    def poster(self, now):
        """Render (or reuse this hour's render of) the poster for `now`."""
        day, is_tomorrow = schedule.poster_day(now, self.cfg.tomorrow_from_hour)
        shuffle = self.shuffle_count(day)
        forecast = self.forecast()
        obs = self.observed(now)
        cond, alert, view = self._alert(now, day, is_tomorrow, forecast, obs)
        # The alert is part of the key: a warning issued mid-hour (or an
        # urgent fact about the coming hour) must make a new poster now, not
        # at the next slot.
        # The dismissal is part of the key too: a render that read the
        # conditions before a D press must not be served after it.
        key = (schedule.slot(now), day, shuffle, alert, getattr(cond, "warning_state", ""))
        with self._lock:
            hit = self._cache.get(key)
            if hit:
                return hit
            photo = self._photo(day, shuffle) if view is None else None
            canvas = render(now=now, poster_day=day, is_tomorrow=is_tomorrow, forecast=forecast, photo=photo, cfg=self.cfg, cond=cond,
                            observed=obs, radar=False if view is None else view.radar)
            buf = io.BytesIO()
            canvas.save(buf, "PNG", bits=4, optimize=True)
            png = buf.getvalue()
            entry = {
                "png": png,
                "canvas": canvas,
                "hash": hashlib.sha256(png).hexdigest()[:16],
                "photo": None if photo is None else f"{photo.title} ({photo.credit})",
                "conditions": cond,
                "alert": alert,
                "mode": radar_mod.NORMAL if view is None else radar_mod.RADAR,
                "warning_map": getattr(cond, "warning_state", ""),
                "day": day.isoformat(),
                "tomorrow": is_tomorrow,
                "rendered_at": time.time(),
            }
            # Keep a few recent renders so /frame.png?h= can always serve the
            # exact bytes a /frame.json answer described, even across the hour.
            self._cache[key] = entry
            while len(self._cache) > 6:
                self._cache.pop(next(iter(self._cache)))
            return entry

    def conditions(self, day, is_tomorrow, now):
        try:  # badges are optional; never let them take the poster down
            return self._conditions(day, is_tomorrow, None if is_tomorrow else now.hour)
        except Exception as e:
            print(f"conditions failed: {e!r}", flush=True)
            return None

    def alert(self, now):
        """The current alert id: cheap, cache-only (what the frame polls)."""
        return self.alert_info(now)["id"]

    def alert_info(self, now):
        """/alert.json: the alert id, and in radar mode the mode and how soon
        the frame may redraw for a new radar frame (min_gap_s). Normal mode
        answers exactly as before radar mode existed."""
        day, is_tomorrow = schedule.poster_day(now, self.cfg.tomorrow_from_hour)
        _, alert, view = self._alert(now, day, is_tomorrow, self.forecast(), self.observed(now))
        if view is None:
            return {"id": alert}
        return {"id": alert, "mode": radar_mod.RADAR, "min_gap_s": view.min_gap_s}

    def _alert(self, now, day, is_tomorrow, forecast, obs=None):
        """(conditions, alert id, radar view or None). The id joins the
        specific hazards' id with "wx:<digest>" while the coming hour has a
        fact worth re-checking for (see _fact_alert), and with
        "radar:<frame time>" in radar mode, so the frame's existing
        /alert.json poll redraws when what the panel would show changes,
        under the warning rules (a first alert or a clear redraws at once;
        any other change at most every 10 minutes, or min_gap_s)."""
        cond = self.conditions(day, is_tomorrow, now)
        if cond is not None:
            cond.warning_state = self.apply_dismissal(cond, now)
        view = self.radar_view(now, cond)
        parts = [cond.alert if cond else "", self._fact_alert(now, day, is_tomorrow, forecast, obs),
                 view.alert if view else ""]
        return cond, "+".join(p for p in parts if p), view

    # -- radar mode
    def _live(self, now):
        return abs(now.timestamp() - time.time()) < LIVE_SLACK_S

    def radar_view(self, now, cond):
        """radar.View in radar mode, else None. Applies the exit rules (and
        saves them only for a live request, never a ?at= render)."""
        try:
            return self.radar.view(now, cond.hazards if cond else None, persist=self._live(now))
        except Exception as e:  # radar mode is optional; never let it take the poster down
            print(f"radar mode failed: {e!r}", flush=True)
            return None

    def set_mode(self, mode, now=None, wait_s=0):
        """Enter or leave radar mode. Entering wakes the radar fetcher and
        waits up to `wait_s` for it, so the first radar poster has a frame."""
        now = now or self.now()
        day, is_tomorrow = schedule.poster_day(now, self.cfg.tomorrow_from_hour)
        cond = self.conditions(day, is_tomorrow, now)
        self.radar_fetched.clear()
        self.radar.set(mode, now, cond.hazards if cond else None)
        if mode == radar_mod.RADAR:
            self.radar_wanted.set()
            if wait_s:
                self.radar_fetched.wait(wait_s)
        for callback in self.on_change:
            callback()
        return mode

    def radar_tick(self, live_radar, now=None):
        """One pass of the radar fetcher: fetch (as the provider's cadence
        allows) only in radar mode. Returns whether it asked."""
        now = now or self.now()
        try:
            if live_radar is None or not self.radar.active(now):
                return False
            live_radar.refresh()
            return True
        finally:
            self.radar_fetched.set()

    def _fact_alert(self, now, day, is_tomorrow, forecast, obs=None):
        """"wx:<digest>" while a re-check tier applies (facts.refresh_minutes:
        10, 15 or 30 minutes by the top fact's score), or "" when none does
        (the hourly refresh covers it).

        The id is re-decided at most once per tier interval and held in
        between, whatever the data does. The frame redraws at once on a
        first alert *and* on a clear, so letting a dropped tier or a vanished
        fact clear mid-interval would cost a clear-then-raise pair of
        redraws. A *higher* tier is noticed sooner: the hold lasts the
        shorter of the held tier's interval and the current one's.

        At a re-check the id changes only when the facts shown differ enough
        from the ones last drawn (facts.worth_redrawing); otherwise it is
        deferred to the hourly refresh. The hourly poster redraws everything,
        so the first re-check in a new hour takes the current facts as the
        drawn state."""
        try:
            coming = facts.coming_hour(forecast, now, day, is_tomorrow, observed=obs)
            minutes = facts.refresh_minutes(coming)
        except Exception as e:  # facts are optional; never let them take the poster down
            print(f"facts failed: {e!r}", flush=True)
            coming, minutes = None, None
        t, slot = now.timestamp(), schedule.slot(now)
        with self._held_lock:
            held = self._held_fact  # (since, minutes, id, drawn state, slot)
            if held:
                window = min(held[1], minutes or held[1]) * 60
                if t - held[0] < window:
                    return held[2]
            if minutes is None:
                self._held_fact = None
                return ""
            state = facts.shown_state(coming)
            if held is None or facts.worth_redrawing(held[3], state):
                self._held_fact = (t, minutes, "wx:" + facts.digest(coming), state, slot)
            elif held[4] != slot:  # the hourly redraw drew the current facts
                self._held_fact = (t, minutes, held[2], state, slot)
            else:  # roughly the same as drawn: defer
                self._held_fact = (t, minutes, held[2], held[3], slot)
            return self._held_fact[2]

    def weather_ttl(self, now_ts=None):
        """How old the forecast may get before the feed refresher fetches it
        again: the forecast provider's own ttl normally, shorter while a
        re-check tier is active so the tier never re-reads data older than its
        own interval."""
        base = getattr(self.providers.forecast, "ttl", DEFAULT_FORECAST_TTL_S)
        held = self._held_fact
        if not held:
            return base
        return min(base, held[1] * 60 - 60)  # a minute's slack for the 5-minute refresher

    def by_hash(self, digest):
        # No lock: a render in progress can hold it for a while, and list() of
        # a dict's values is atomic under the GIL.
        for entry in list(self._cache.values()):
            if entry["hash"] == digest:
                return entry
        return None

    def ota_manifest(self):
        """The signed over-the-air release (see scripts/sign_ota.py), if any."""
        try:
            m = json.loads((self.ota_dir / "manifest.json").read_text())
            return {k: m[k] for k in ("version", "sha256", "size", "sig", "path")}
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def frame_info(self, now):
        p = self.poster(now)
        info = {
            "hash": p["hash"],
            "size": len(p["png"]),
            "png": f"/frame.png?h={p['hash']}",
            "sleep_minutes": schedule.sleep_minutes(now, self.cfg.first_hour, self.cfg.last_hour),
            "day": p["day"],
            "tomorrow": p["tomorrow"],
            "photo": p["photo"],
            "alert": p["alert"],
            "alert_poll_minutes": ALERT_POLL_MINUTES,
            "mode": p["mode"],
            "warning_map": p.get("warning_map", ""),
            "server_time": now.isoformat(timespec="seconds"),
        }
        code = self.ota_manifest()
        if code:
            info["code"] = code
        return info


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


def main():
    cfg = Config()
    app = Almanac(cfg)
    if cfg.usb_device:
        from .usbpush import UsbPusher

        pusher = UsbPusher(app, cfg.usb_device)
        app.on_change.append(pusher.wake.set)
        pusher.start()
        print(f"usb mode: driving the frame on {cfg.usb_device}", flush=True)
    live = providers.build(cfg)  # the network-facing adapters: background threads only

    def refresh_feeds():
        """Fetch every feed into its disk cache (the only network path)."""
        now = app.now()
        day, tomorrow = schedule.poster_day(now, cfg.tomorrow_from_hour)
        jobs = [("conditions", lambda: conditions.load(cfg, day, tomorrow, providers=live))]
        if live.forecast:
            jobs.insert(0, ("forecast", lambda: live.forecast.forecast(ttl=app.weather_ttl())))
        if live.outlook:
            jobs.insert(1, ("outlook", lambda: live.outlook.outlook()))
        if live.photos:
            jobs.append(("photo", lambda: live.photos.photo_for(day, app.shuffle_count(day))))
        for name, job in jobs:
            try:
                job()
            except Exception as e:
                print(f"feed refresh ({name}) failed: {e!r}", flush=True)

    def keep_feeds_fresh():
        while True:
            time.sleep(5 * 60)
            refresh_feeds()

    def keep_warnings_fresh():
        """Hazards and warning maps every ALERT_REFRESH_S: the frame checks
        /alert.json every couple of minutes, so this sets how fast a new
        warning reaches the wall."""
        while True:
            time.sleep(ALERT_REFRESH_S)
            now = app.now()
            day, tomorrow = schedule.poster_day(now, cfg.tomorrow_from_hour)
            try:
                conditions.load(cfg, day, tomorrow, providers=live)
            except Exception as e:
                print(f"warning refresh failed: {e!r}", flush=True)

    threading.Thread(target=keep_warnings_fresh, name="warnings", daemon=True).start()

    def keep_observations_fresh():
        """Asks every OBS_CHECK_S; the provider fetches only at its source's
        cadence and backs off on failure."""
        while True:
            try:
                live.observations.refresh()
            except Exception as e:
                print(f"observations refresh failed: {e!r}", flush=True)
            time.sleep(OBS_CHECK_S)

    if live.observations:
        threading.Thread(target=keep_observations_fresh, name="observations", daemon=True).start()

    refresh_feeds()  # warm the caches before the first request
    threading.Thread(target=keep_feeds_fresh, name="feeds", daemon=True).start()

    def keep_pool_fresh():  # a photo pool crawl can take minutes; never in a request
        while True:
            try:
                live.photos.refresh_pool()
            except Exception as e:
                print(f"photo pool refresh failed: {e!r}", flush=True)
            time.sleep(6 * 3600)

    if live.photos:
        threading.Thread(target=keep_pool_fresh, name="pool", daemon=True).start()

    def keep_radar_fresh():
        """Radar frames just in time: only in radar mode, woken at once by
        POST /mode?set=radar, otherwise every RADAR_CHECK_S."""
        while True:
            app.radar_wanted.wait(RADAR_CHECK_S)
            app.radar_wanted.clear()
            try:
                app.radar_tick(live.radar)
            except Exception as e:
                print(f"radar refresh failed: {e!r}", flush=True)

    if live.radar:
        threading.Thread(target=keep_radar_fresh, name="radar", daemon=True).start()
    # Normals that are built from an archive (ERA5: a 30-year pull, the first
    # time and yearly after) build in the background; their placeholder
    # answers until they are done.
    normals = providers.normals(cfg.normals_provider)
    if hasattr(normals, "start_background_build"):
        normals.start_background_build(cfg)
    server = ThreadingHTTPServer(("0.0.0.0", cfg.port), make_handler(app))
    print(f"inky-almanac listening on :{cfg.port} for {cfg.place}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
