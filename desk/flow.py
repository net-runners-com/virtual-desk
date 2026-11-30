"""Flows: fixed sequences of UI operations written as code and run as is — no agent in the loop.

A flow is a Python file with `def run(s):`, where `s` is a Session:

    def run(s):
        s.tap("今はしない")                 # waits until the text is on screen, then clicks it
        s.wait("Apple Account")             # waits for text
        s.click(1077, 1036)                 # session pixels
        s.type("日本語も打てる"); s.key("enter")
        s.shot("after-login")               # saved under the run's log dir

Every step is logged with its time. A step that cannot be done (text never appears) raises FlowError:
the runner saves a screenshot, prints where it stopped and exits non-zero.

    desk run flows/setup_assistant.py claude2 claude3     # one thread per user
"""
import importlib.util, os, shutil, threading, time, traceback

from .config import agents
from .ax import AX
from .hubclient import Hub
from .vc import find, ocr


class FlowError(Exception):
    pass


class Session:
    def __init__(self, agent, log_dir):
        self.agent, self.hub, self.log_dir = agent, Hub(agent.url), log_dir
        self.ax = AX(agent.name)
        if not self.hub.up():
            raise FlowError(f"hub of {agent.name} is not running (desk start {agent.name})")
        self.size = (self.hub.get("/pos")["w"], self.hub.get("/pos")["h"])
        self.t0 = time.time()

    def log(self, msg):
        print(f"[{self.agent.name} {time.time() - self.t0:6.1f}s] {msg}", flush=True)

    def _ok(self, r, what):
        if r is None:
            raise FlowError(f"{what}: hub error")
        return r

    # --- looking
    def text(self):
        """Every line of text on screen: [{text, cx, cy, …}] (session pixels)."""
        return ocr(self.hub)

    def find(self, text, near=None):
        return find(self.hub, text, near)

    def wait(self, text, timeout=20, gone=False):
        """Wait until `text` is on screen (or, with gone=True, until it is not)."""
        end = time.time() + timeout
        while time.time() < end:
            if bool(self.find(text)) != gone:
                self.log(f"{'gone' if gone else 'seen'}: {text}")
                return
            time.sleep(1)
        raise FlowError(f"{'still there' if gone else 'never appeared'} after {timeout}s: {text}")

    def shot(self, name):
        r = self._ok(self.hub.get("/shot", w=1000), "shot")
        dst = os.path.join(self.log_dir, f"{self.agent.name}-{name}.png")
        shutil.copy(r["path"], dst)
        self.log(f"shot: {dst}")
        return dst

    # --- by accessibility (exact element, no pixels) — needs axd running and trusted in the session
    def _sel(self, id, role, text, app, exact):
        return {"id": id, "role": role, "text": text, "app": app, "exact": 1 if exact else None}

    def ax_find(self, id=None, role=None, text=None, app=None, exact=False):
        r = self.ax.get("/find", **self._sel(id, role, text, app, exact))
        return (r or {}).get("matches", [])

    def ax_wait(self, id=None, role=None, text=None, app=None, exact=False, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if self.ax_find(id, role, text, app, exact):
                self.log(f"ax seen: {id or ''} {role or ''} {text or ''}".strip()); return
            time.sleep(0.5)
        raise FlowError(f"ax: never appeared after {timeout}s: id={id} role={role} text={text}")

    def press(self, id=None, role=None, text=None, app=None, exact=False, nth=0, timeout=20, then=0.3):
        """Press an element found by id / role / text (AXPress). Without axd, or when the element has no
        press action, clicks its frame instead; with only `text` and no axd, falls back to OCR (tap)."""
        if not self.ax.ready():
            if text and not id:
                self.log(f"press {text}: axd not ready, using OCR")
                return self.tap(text, timeout=timeout, then=then)
            raise FlowError(f"press id={id} role={role}: axd is not running/trusted in {self.agent.name} "
                            f"(desk setup → axd, then desk run flows/grant_accessibility.py {self.agent.name})")
        end = time.time() + timeout
        while time.time() < end:
            r = self.ax.get("/press", nth=nth, **self._sel(id, role, text, app, exact))
            if r and "element" in r:
                el = r["element"]
                if not r.get("pressed") and el.get("frame"):
                    self._click_frame(el["frame"])
                self.log(f"press {el.get('role')} {el.get('id') or el.get('label') or el.get('title') or ''}"
                         f"{'' if r.get('pressed') else ' (by click)'}")
                time.sleep(then)
                return el
            time.sleep(0.5)
        raise FlowError(f"press: no element id={id} role={role} text={text} after {timeout}s")

    def set_text(self, value, id=None, role=None, text=None, app=None, exact=False, nth=0):
        """Put `value` into a text field found by selectors (any Unicode, no keyboard)."""
        r = self.ax.get("/set", nth=nth, value=value, **self._sel(id, role, text, app, exact))
        if not (r and r.get("set")):
            raise FlowError(f"set_text failed for id={id} role={role} text={text}: {r}")
        self.log(f"set_text {len(value)} chars into {r['element'].get('id') or r['element'].get('label') or r['element'].get('role')}")

    def _click_frame(self, f):
        h = self.ax.health() or {}
        pts_w = (h.get("screen") or [self.size[0] / 2])[0]
        k = self.size[0] / pts_w                          # points → session pixels (2 on Retina)
        self.click((f["x"] + f["w"] / 2) * k, (f["y"] + f["h"] / 2) * k)

    # --- doing
    def click(self, x, y, n=1):
        self._ok(self.hub.get("/click", x=round(x), y=round(y), n=n), f"click {x},{y}")
        self.log(f"click {round(x)},{round(y)}")

    def tap(self, text, near=None, timeout=20, then=0.5):
        """Wait for `text`, click its middle. `near` (x, y) picks among several matches."""
        end = time.time() + timeout
        while time.time() < end:
            hits = self.find(text, near)
            if hits:
                h = hits[0]
                self._ok(self.hub.get("/click", x=h["cx"], y=h["cy"]), f"tap {text}")
                self.log(f"tap {text} at {h['cx']},{h['cy']}")
                time.sleep(then)
                return h
            time.sleep(1)
        raise FlowError(f"not on screen after {timeout}s: {text}")

    def tap_any(self, *texts, timeout=20):
        """Tap whichever of `texts` shows up first; returns the text tapped."""
        end = time.time() + timeout
        while time.time() < end:
            for t in texts:
                if self.find(t):
                    self.tap(t, timeout=1)
                    return t
            time.sleep(1)
        raise FlowError(f"none of {texts} appeared after {timeout}s")

    def type(self, text, delay=0.04):
        self._ok(self.hub.type(text, delay=delay), "type")
        self.log(f"type {len(text)} chars")

    def key(self, k):
        self._ok(self.hub.key(k), f"key {k}")
        self.log(f"key {k}")

    def until(self, check, what, timeout=60, every=2):
        """Wait until check() is true (for steps a person does, e.g. typing an admin password in the PiP)."""
        end = time.time() + timeout
        while time.time() < end:
            if check():
                self.log(f"ok: {what}"); return
            time.sleep(every)
        raise FlowError(f"not done after {timeout}s: {what}")

    def sleep(self, seconds):
        time.sleep(seconds)


def load(path):
    spec = importlib.util.spec_from_file_location("flow", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "run"):
        raise SystemExit(f"{path}: no run(s) function")
    return mod


def run_flow(path, users):
    mod = load(path)
    log_dir = os.path.expanduser(f"~/Library/Caches/claude-desk/runs/{time.strftime('%Y%m%d-%H%M%S')}-"
                                 f"{os.path.splitext(os.path.basename(path))[0]}")
    os.makedirs(log_dir, exist_ok=True)
    results = {}

    def one(a):
        try:
            s = Session(a, log_dir)
            mod.run(s)
            s.log("done")
            results[a.name] = True
        except FlowError as e:
            print(f"[{a.name}] FAILED: {e}", flush=True)
            try:
                Session(a, log_dir).shot("failed")
            except Exception:
                pass
            results[a.name] = False
        except Exception:
            print(f"[{a.name}] ERROR in the flow:\n{traceback.format_exc()}", flush=True)
            results[a.name] = False

    threads = [threading.Thread(target=one, args=(a,)) for a in agents(users)]
    for t in threads: t.start()
    for t in threads: t.join()
    print(f"log: {log_dir}")
    print("  ".join(f"{u}: {'ok' if ok else 'FAILED'}" for u, ok in results.items()))
    return all(results.values())
