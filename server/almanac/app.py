"""The Almanac: composes the poster, and the service entry point.

Almanac builds the providers, the alert id, radar mode and the poster for a
moment; it owns no HTTP and no files. The pieces it uses live elsewhere:

  http_api.py       the request handler and routes (GET /frame.json, /frame.png,
                    /preview.png, /alert.json, /, POST /shuffle, /mode, /dismiss)
  state.py          persisted UI state: dismissal, shuffle count, frame last seen
  poster_cache.py   the recent-renders cache behind Almanac.poster

main() (python -m almanac.app) starts the background feed threads and the
HTTP server.
"""

import hashlib
import io
import json
import threading
import time
from datetime import datetime
from pathlib import Path
from http.server import ThreadingHTTPServer
from zoneinfo import ZoneInfo

from . import conditions, facts, observed, providers, radar as radar_mod, schedule
from .config import Config
from .anchor import anchor_temps
from .domain import apply_outlook
from .http_api import make_handler
from .poster_cache import PosterCache
from .providers.cache import offline
from .render import render
from .state import DismissalStore, FrameSeen, ShuffleStore


ALERT_POLL_MINUTES = 2  # how often a USB-powered frame asks /alert.json
ALERT_REFRESH_S = 90  # how often the renderer re-reads the hazard feeds
OBS_CHECK_S = 60  # how often to ask the observations provider (it rate-limits itself)
DEFAULT_FORECAST_TTL_S = 20 * 60  # for a forecast provider that doesn't say
RADAR_CHECK_S = 60  # how often the radar fetcher wakes in radar mode (the provider keeps to its cadence)
LIVE_SLACK_S = 120  # a `now` this close to the clock is live, not a ?at= render


class Almanac:
    def __init__(self, cfg, *, weather_loader=None, photo_loader=None, conditions_loader=None, bom_loader=None,
                 observations_loader=None, radar_loader=None, dismissals=None, shuffles=None, frame_seen=None):
        self.cfg = cfg
        self.tz = ZoneInfo(cfg.timezone)
        self.cfg.cache_dir.mkdir(parents=True, exist_ok=True)
        self._posters = PosterCache()
        self.dismissals = dismissals or DismissalStore(cfg.cache_dir)
        self.shuffles = shuffles or ShuffleStore(cfg.cache_dir)
        self._frame_seen = frame_seen or FrameSeen(cfg.cache_dir)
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

    @property
    def last_seen(self):
        """(unix time, client address) of the frame's last poll, or None."""
        return self._frame_seen.last

    # -- a dismissed warning map (button D) survives restarts (state.DismissalStore)
    def _dismiss_path(self):
        return self.dismissals.path

    def dismissed_key(self):
        return self.dismissals.key()

    def _set_dismissed(self, key):
        """Save (or clear, with "") the dismissal. Raises OSError: a press
        that didn't stick must not be reported as done."""
        if key:
            self.dismissals.save(key)
        else:
            self.dismissals.clear()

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
        self._posters.clear()
        for callback in self.on_change:
            callback()
        return state

    # -- shuffle state survives restarts, resets each day (state.ShuffleStore)
    def shuffle_count(self, day):
        return self.shuffles.count(day)

    def shuffle(self, now):
        day, _ = schedule.poster_day(now, self.cfg.tomorrow_from_hour)
        n = self.shuffles.bump(day)
        self._posters.clear()
        for callback in self.on_change:
            callback()
        return n

    def saw_frame(self, address):
        self._frame_seen.saw(address)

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
        with self._posters.lock:
            hit = self._posters.get(key)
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
            self._posters.put(key, entry)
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
        return self._posters.by_hash(digest)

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
