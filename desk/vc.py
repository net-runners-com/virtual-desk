"""vc — drive one session through its hub (the agent's hands and eyes).

  vc [-u user] click X Y [n]          vc move X Y          vc scroll X Y [down|up|left|right] [notches]
  vc [-u user] key KEY                (enter, esc, tab, bsp, super-space …; super = Command)
  vc [-u user] type TEXT              any text, Japanese included
  vc [-u user] shot [width]           waits for the screen to settle, prints the PNG path (cursor drawn in)
  vc [-u user] text                   every line of text on screen with its position (OCR)
  vc [-u user] find TEXT              where TEXT is on screen (session pixels)
  vc [-u user] tap TEXT [nth]         click TEXT
  vc [-u user] pos | stats | lock | unlock   (lock looks now; unlock types the password from the keychain)

Coordinates are session pixels. VC_SCALE=k multiplies them (e.g. 3.024 for a 1000-px-wide screenshot of a
3024-px session). The user is -u, else VC_HUB (a hub URL), else claude.
"""
import json, os, subprocess, sys, unicodedata

from .config import BY_NAME, ROOT
from .hubclient import Hub

OCR_BIN = os.path.join(ROOT, "ocr", "ocr")


def norm(s):
    return unicodedata.normalize("NFKC", s).replace(" ", "").replace("“", '"').replace("”", '"').lower()


def ocr(hub):
    """[{text, x, y, w, h, conf, cx, cy}] in session pixels, from a full-size screenshot without the cursor."""
    p = hub.get("/pos", timeout=5)
    if not p:
        raise SystemExit(hub.error)
    s = hub.get("/shot", timeout=30, w=p["w"], cursor=0)
    if not s:
        raise SystemExit(f"shot failed: {hub.error}")
    if not os.access(OCR_BIN, os.X_OK):
        raise SystemExit(f"{OCR_BIN} is not built (desk start builds it: swiftc -O ocr/main.swift -o ocr/ocr)")
    out = subprocess.run([OCR_BIN, s["path"]], capture_output=True, text=True, check=True).stdout
    rows = [json.loads(line) for line in out.splitlines() if line.strip()]
    for r in rows:
        r["cx"], r["cy"] = r["x"] + r["w"] // 2, r["y"] + r["h"] // 2
    return rows


def find(hub, text, near=None):
    """Matches for text: exact first, then containing; ties broken by distance to `near` (x, y)."""
    want = norm(text)
    rows = ocr(hub)
    exact = [r for r in rows if norm(r["text"]) == want]
    hits = exact or [r for r in rows if want in norm(r["text"])]
    if near:
        hits.sort(key=lambda r: (r["cx"] - near[0]) ** 2 + (r["cy"] - near[1]) ** 2)
    return hits


def tap(hub, text, nth=0, near=None):
    hits = find(hub, text, near)
    if len(hits) <= nth:
        return None
    r = hits[nth]
    if hub.get("/click", x=r["cx"], y=r["cy"]) is None:
        raise SystemExit(f"tap {text}: {hub.error}")
    return r


def main(argv):
    if argv[:1] == ["-u"]:
        if argv[1] not in BY_NAME:
            sys.exit(f"unknown user {argv[1]} (known: {', '.join(BY_NAME)})")
        hub, argv = BY_NAME[argv[1]].hub, argv[2:]
    else:
        hub = Hub(os.environ.get("VC_HUB", BY_NAME["claude"].url))
    if not argv:
        print(__doc__.strip()); sys.exit(2)
    k = float(os.environ.get("VC_SCALE", "1"))
    xy = lambda a: (round(float(a[0]) * k), round(float(a[1]) * k))
    cmd, a = argv[0], argv[1:]
    if cmd == "click":
        x, y = xy(a); r = hub.get("/click", x=x, y=y, n=a[2] if len(a) > 2 else 1)
    elif cmd == "move":
        x, y = xy(a); r = hub.get("/move", x=x, y=y)
    elif cmd == "scroll":                # vc scroll X Y [down|up|left|right] [notches]  (VC_SCROLL_PX=points instead)
        x, y = xy(a)
        amount = {"px": os.environ["VC_SCROLL_PX"]} if os.environ.get("VC_SCROLL_PX") else {"n": a[3] if len(a) > 3 else 3}
        r = hub.get("/scroll", x=x, y=y, d=a[2] if len(a) > 2 else "down", **amount)
    elif cmd == "key":
        r = hub.key(a[0])
    elif cmd == "type":
        r = hub.type(a[0])
    elif cmd == "paste":
        r = hub.get("/paste", t=a[0])
    elif cmd == "shot":
        r = hub.get("/shot", w=a[0] if a else 1000)
        if r:
            print(r["path"]); return
    elif cmd == "text":
        for row in ocr(hub):
            print(f"{row['cx']:>5} {row['cy']:>5}  {row['text']}")
        return
    elif cmd == "find":
        hits = find(hub, a[0])
        for row in hits:
            print(f"{row['cx']:>5} {row['cy']:>5}  {row['text']}")
        sys.exit(0 if hits else 1)
    elif cmd == "tap":
        row = tap(hub, a[0], int(a[1]) if len(a) > 1 else 0)
        if not row:
            sys.exit(f"not on screen: {a[0]}")
        print(f"tapped {row['text']} at {row['cx']},{row['cy']}"); return
    elif cmd in ("pos", "stats", "lock"):
        r = hub.get("/" + cmd, **({"check": 1} if cmd == "lock" else {}))
    elif cmd == "unlock":
        r = hub.unlock()
    else:
        print(__doc__.strip()); sys.exit(2)
    if r is None:
        sys.exit(f"{cmd}: {hub.error}")
    print(json.dumps(r, ensure_ascii=False))
