"""Talk to a running hub (see hub/vnchub.py for the API)."""
import json, time, urllib.parse, urllib.request


class Hub:
    def __init__(self, url):
        self.url = url

    def get(self, path, timeout=30, **q):
        """JSON answer, or None when the hub is down or answered an error."""
        try:
            with urllib.request.urlopen(f"{self.url}{path}?{urllib.parse.urlencode(q)}", timeout=timeout) as r:
                return json.load(r)
        except Exception:
            return None

    def up(self): return self.get("/stats", timeout=2) is not None
    def stats(self): return self.get("/stats", timeout=2)
    def key(self, k): return self.get("/key", k=k)
    def type(self, text, delay=0.04): return self.get("/type", t=text, d=delay)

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
