"""The poster render cache: a few recent renders, keyed by what makes a
poster different (see Almanac.poster)."""

import threading

MAX_ENTRIES = 6


class PosterCache:
    def __init__(self, max_entries=MAX_ENTRIES):
        self.lock = threading.Lock()  # held across a render, so one render at a time
        self._entries = {}
        self._max = max_entries

    def get(self, key):
        """Call with the lock held."""
        return self._entries.get(key)

    def put(self, key, entry):
        """Call with the lock held. Keep a few recent renders so
        /frame.png?h= can always serve the exact bytes a /frame.json answer
        described, even across the hour."""
        self._entries[key] = entry
        while len(self._entries) > self._max:
            self._entries.pop(next(iter(self._entries)))

    def clear(self):
        with self.lock:
            self._entries.clear()

    def by_hash(self, digest):
        # No lock: a render in progress can hold it for a while, and list() of
        # a dict's values is atomic under the GIL.
        for entry in list(self._entries.values()):
            if entry["hash"] == digest:
                return entry
        return None
