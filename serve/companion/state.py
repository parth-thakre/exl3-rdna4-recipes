"""Settings and secrets in the state directory (default ~/.local/state/exl3-rdna4), written atomically."""

from __future__ import annotations

import collections
import copy
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

DEFAULTS: dict[str, Any] = {
    "version": 1,
    "onboarding_complete": False,
    "models_dir": None,
    "engine": None,  # docker or podman, once a model has started with it
    "web_search": "off",  # nothing leaves the machine until the user turns it on
    "last_idle": None,  # {"held_mib", "at"}: card memory in use while no model was loaded
    "last_start": None,  # {"profile_id", "mode", "env", "context", "vision", "at"}, the last two as the model reported them
    "apps": {},
}


def write_private(path: Path, data: str) -> None:
    """Replace path in one step; only the owner can read it, from the first byte."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")  # mkstemp creates it 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


class Sessions:
    """
    How the page gets the right to make changes. control.token never leaves its file and our own programs: a URL shows
    up in the browser's command line, which every user of this computer can read. So the URL has a code that works once
    and for half a minute, and the page trades it for a token of its own, which lasts until the controller stops.
    """

    CODE_S = 30.0
    KEEP = 32

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._codes: dict[str, float] = {}
        self._tokens: collections.OrderedDict[str, None] = collections.OrderedDict()  # the one used longest ago first

    def new_code(self) -> str:
        code, now = secrets.token_urlsafe(32), time.monotonic()
        with self._lock:
            self._codes = {c: t for c, t in self._codes.items() if t > now}
            self._codes[code] = now + self.CODE_S
        return code

    def redeem(self, code: str) -> str | None:
        """A token for the page, or None if the code is unknown, used or too old."""
        with self._lock:
            if self._codes.pop(code, 0.0) <= time.monotonic():
                return None
            token = secrets.token_urlsafe(32)
            self._tokens[token] = None
            while len(self._tokens) > self.KEEP:
                self._tokens.popitem(last=False)
            return token

    def valid(self, token: bytes) -> bool:
        with self._lock:
            found = [t for t in self._tokens if hmac.compare_digest(t.encode(), token)]
            for t in found:
                self._tokens.move_to_end(t)
            return bool(found)

    def values(self) -> list[str]:
        with self._lock:
            return [*self._tokens, *self._codes]


class Store:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().absolute()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        for sub in ("backups", "jobs"):
            (self.root / sub).mkdir(exist_ok=True, mode=0o700)
        self._lock = threading.RLock()
        self._settings = {**DEFAULTS, **self._read_json("companion.json")}
        self.token = self._load_token()

    def _read_json(self, name: str) -> dict[str, Any]:
        path = self.root / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            pass
        # Unreadable: keep it for the user and start again
        try:
            path.rename(path.with_name(f"{name}.corrupt-{int(time.time())}"))
        except OSError:
            pass
        return {}

    def _load_token(self) -> str:
        path = self.root / "control.token"
        try:
            token = path.read_text(encoding="ascii").strip()
            if re.fullmatch(r"[A-Za-z0-9_-]{32,}", token):
                os.chmod(path, 0o600)
                return token
        except (OSError, ValueError):
            pass
        token = secrets.token_urlsafe(32)
        write_private(path, token + "\n")
        return token

    # ---- companion.json ----

    def get(self, key: str) -> Any:
        with self._lock:
            return self._settings.get(key)

    def set(self, **values: Any) -> None:
        with self._lock:
            updated = {**self._settings, **values}
            if updated != self._settings:
                write_private(self.root / "companion.json", json.dumps(updated, indent=2) + "\n")
                self._settings = updated

    def app(self, app_id: str) -> dict[str, Any]:
        """What we know about an app we installed or connected. A copy: change it with update_app."""
        with self._lock:
            return copy.deepcopy((self._settings.get("apps") or {}).get(app_id) or {})

    def update_app(self, app_id: str, **values: Any) -> None:
        """Merge values into the app's record; None removes a key."""
        with self._lock:
            apps = dict(self._settings.get("apps") or {})
            apps[app_id] = {k: v for k, v in {**(apps.get(app_id) or {}), **values}.items() if v is not None}
            self.set(apps=apps)

    # ---- secrets.json ----

    def secret(self, name: str, make: Callable[[], str] | None = None) -> str | None:
        """A stored secret; make() creates and stores a missing one."""
        with self._lock:
            data = self._read_json("secrets.json")
            if name not in data and make is not None:
                data[name] = make()
                write_private(self.root / "secrets.json", json.dumps(data, indent=2) + "\n")
            return data.get(name)

    def secret_values(self) -> list[str]:
        with self._lock:
            values = [v for v in self._read_json("secrets.json").values() if isinstance(v, str)]
        return [self.token, *values]
