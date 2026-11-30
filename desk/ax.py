"""Client for axd, the accessibility helper running inside an agent's session (ax/main.swift).

axd writes {"port", "token", "pid"} to /Users/Shared/claude-shared/common/.axd-<user>.json when it starts.
Selectors: id (AXIdentifier, or the HTML id in Chromium/CEF content), role (AXButton, AXTextField, …),
text (title / label — e.g. aria-label — / value / help; contains, or equal with exact=1), app (name or bundle id).
"""
import json, urllib.parse, urllib.request

from .config import SHARED


class AX:
    def __init__(self, user):
        self.user = user

    def info(self):
        try:
            return json.load(open(f"{SHARED}/common/.axd-{self.user}.json"))
        except (OSError, ValueError):
            return None

    def get(self, path, timeout=30, **q):
        info = self.info()
        if not info:
            return None
        q = {k: v for k, v in q.items() if v is not None}
        q["token"] = info["token"]
        url = f"http://127.0.0.1:{info['port']}{path}?{urllib.parse.urlencode(q)}"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                return {"_status": e.code, **json.load(e)}
            except Exception:
                return {"_status": e.code}
        except Exception:
            return None

    def health(self):
        return self.get("/health", timeout=3)

    def ready(self):
        h = self.health()
        return bool(h and h.get("trusted"))
