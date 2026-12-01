"""Talk to a running hub (see hub/vnchub.py for the API)."""
import json, os, time, urllib.error, urllib.parse, urllib.request


class Hub:
    def __init__(self, url, log=None):
        self.url = url
        self.log = log            # the hub's log file: why it is down
        self.error = None         # why the last call got no answer

    def get(self, path, timeout=30, **q):
        """JSON answer, or None when the hub is down or answered an error (the reason is in .error)."""
        try:
            with urllib.request.urlopen(f"{self.url}{path}?{urllib.parse.urlencode(q)}", timeout=timeout) as r:
                self.error = None
                return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                body = json.load(e)
                self.error = body.get("error") or body.get("note") or f"HTTP {e.code}"
            except Exception:
                self.error = f"HTTP {e.code}"
            self.status = e.code
            return None
        except Exception as e:
            refused = isinstance(getattr(e, "reason", None), ConnectionRefusedError)
            self.error = f"hub at {self.url} is not running" + (f": {self.why_down()}" if self.why_down() else
                                                                    "" if refused else f" ({e})")
            return None

    def why_down(self):
        """The hub's last FATAL line (no password, VNC login failed …), if it wrote one."""
        if not (self.log and os.path.exists(self.log)):
            return None
        lines = open(self.log, errors="replace").read().splitlines()[-40:]
        for l in reversed(lines):                  # only what came after the last start or successful connect
            if l.startswith("FATAL:"):
                return l[7:]
            if l.startswith(("hub ready", "--- desk start")):
                return None
        return None

    def up(self): return self.get("/stats", timeout=2) is not None
    def stats(self): return self.get("/stats", timeout=2)
    def key(self, k): return self.get("/key", k=k)
    def type(self, text, delay=0.04): return self.get("/type", timeout=30 + len(text) * (delay + 0.05), t=text, d=delay)
    def lock(self, check=False): return self.get("/lock", timeout=60, **({"check": 1} if check else {}))
    def unlock(self): return self.get("/unlock", timeout=120)

    def click(self, x, y, retries=1):
        """Click at session pixels. Retries cover the hub reconnecting after the server dropped the session."""
        for i in range(retries):
            if self.get("/click", x=round(x), y=round(y)) is not None:
                return True
            time.sleep(2)
        return False

    def scale(self, width=1000):
        """Factor from a screenshot `width` pixels wide to session pixels."""
        p = self.get("/pos", timeout=5)
        return (p["w"] / width) if p else None
