"""Cached, operator-only release notices; no container management in the app."""
from datetime import datetime, timezone
import threading
import time
import math

from . import __version__
from scripts.release_info import ReleaseError, fetch_release, version_tuple


class UpdateChecker:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.lock = threading.Lock()
        self.expires = 0
        self.result = None
        self.manual_after = 0

    def status(self, *, force=False):
        base = {'installed': __version__, 'status': 'disabled', 'latest': None, 'checked_at': None, 'retry_after': 0}
        if not self.enabled:
            return base
        with self.lock:
            instant = time.monotonic()
            if self.result is not None and ((not force and instant < self.expires) or (force and instant < self.manual_after)):
                return {**self.result, 'retry_after': max(0, math.ceil(self.manual_after - instant))}
            if force:
                self.manual_after = instant + 60
            try:
                release = fetch_release()
                state = 'unpublished' if release is None else ('available' if version_tuple(release['version']) > version_tuple(__version__) else 'current')
                self.result = {**base, 'status': state, 'latest': release, 'checked_at': datetime.now(timezone.utc).isoformat()}
                self.expires = time.monotonic() + (6 * 3600 if release else 15 * 60)
            except ReleaseError:
                self.result = {**base, 'status': 'unavailable', 'checked_at': datetime.now(timezone.utc).isoformat()}
                self.expires = time.monotonic() + 15 * 60
            return {**self.result, 'retry_after': max(0, math.ceil(self.manual_after - time.monotonic()))}
