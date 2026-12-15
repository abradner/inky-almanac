"""Persisted UI state: one small store per JSON file in the cache directory.

Each store owns one file, written atomically (temp file, then rename) where
a half-written file would matter. Almanac takes them through its
constructor, so a test can hand it a store pointing anywhere.
"""

import json
import time


class DismissalStore:
    """The dismissed warning map (button D) survives restarts."""

    def __init__(self, cache_dir):
        self.path = cache_dir / "dismissed-warning.json"

    def key(self):
        try:
            return json.loads(self.path.read_text()).get("key") or ""
        except (OSError, ValueError, AttributeError):
            return ""

    def save(self, key):
        """Raises OSError: a press that didn't stick must not be reported as done."""
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"key": key}))
        tmp.replace(self.path)

    def clear(self):
        """Raises OSError, like save."""
        self.path.unlink(missing_ok=True)


class ShuffleStore:
    """Shuffle state survives restarts, resets each day."""

    def __init__(self, cache_dir):
        self.path = cache_dir / "shuffle.json"

    def count(self, day):
        try:
            s = json.loads(self.path.read_text())
            return s["n"] if s.get("day") == day.isoformat() else 0
        except (OSError, ValueError, KeyError):
            return 0

    def bump(self, day):
        """Count one more shuffle for `day`; returns the new count."""
        n = self.count(day) + 1
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": day.isoformat(), "n": n}))
        tmp.replace(self.path)
        return n


class FrameSeen:
    """(unix time, client address) of the frame's last poll."""

    def __init__(self, cache_dir):
        self.path = cache_dir / "frame-last-seen.json"
        try:
            self.last = tuple(json.loads(self.path.read_text()))
        except (OSError, ValueError):
            self.last = None

    def saw(self, address):
        self.last = (time.time(), address)
        try:
            self.path.write_text(json.dumps(self.last))
        except OSError:
            pass
