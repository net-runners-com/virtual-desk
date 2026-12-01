"""claude-desk hub: one VNC connection into a macOS user's own session.

- Keeps the framebuffer fresh (continuous incremental updates). While a PiP is watching, writes a JPEG feed on change.
- Writes the cursor position to pos.json whenever it moves, so the PiP can follow it without HTTP.
- Serves a small HTTP API on 127.0.0.1 to move/click/type/scroll and to take screenshots.
- Exits when the server drops the connection (session change, lock, logout); desk's supervisor reconnects.

Config (environment):
  HUB_USER       macOS short name to log in as (default: claude)
  HUB_PORT       HTTP port (default: 7790)
  HUB_KEYCHAIN   keychain service holding the user's password (default: claude-desk; account = HUB_USER)
  HUB_VNC        VNC server (default: 127.0.0.1::5900)
  HUB_CROP       WxH of the session's main display inside the framebuffer, e.g. 3024x1964 (default: whole framebuffer)
  HUB_DIR        where feed.jpg / pos.json / shot.png go (default: ~/Library/Caches/claude-desk/<user>)
  HUB_COLOR      cursor color "R,G,B"           HUB_SLOT   PiP position 0-3 (reported by /pos)
  HUB_FEED_W     feed width in pixels (default 960: a 460-pt PiP on a Retina screen)
  HUB_FEED_FPS   feed rate while someone is interacting or the screen changes now and then (default 30)
  HUB_FEED_IDLE_FPS  feed rate while the screen keeps changing with no input (an animation, a video; default 4)
  HUB_SCROLL_PX  points per wheel notch (default 40)
  HUB_AUTO_UNLOCK  1 (default): when the session is locked, type its password (keychain) into the lock screen
"""
import collections, json, math, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from vncdotool import api
from vncdotool import client as vclient

USER = os.environ.get("HUB_USER", "claude")
PORT = int(os.environ.get("HUB_PORT", "7790"))
SERVICE = os.environ.get("HUB_KEYCHAIN", "claude-desk")
VNC = os.environ.get("HUB_VNC", "127.0.0.1::5900")
CROP = tuple(int(v) for v in os.environ["HUB_CROP"].split("x")) if os.environ.get("HUB_CROP") else None
DIR = os.environ.get("HUB_DIR", os.path.expanduser(f"~/Library/Caches/claude-desk/{USER}"))
COLOR = tuple(int(v) for v in os.environ.get("HUB_COLOR", "217,119,87").split(","))
SLOT = int(os.environ.get("HUB_SLOT", "0"))
FEED_W = int(os.environ.get("HUB_FEED_W", "960"))
FEED_FPS = float(os.environ.get("HUB_FEED_FPS", "30"))
FEED_IDLE_FPS = float(os.environ.get("HUB_FEED_IDLE_FPS", "4"))
SCROLL_PX = int(os.environ.get("HUB_SCROLL_PX", "40"))
AUTO_UNLOCK = os.environ.get("HUB_AUTO_UNLOCK", "1") != "0"
VIEWER_TIMEOUT = 3.0       # seconds without a PiP asking /pos → stop writing the feed
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OCR_BIN = os.path.join(ROOT, "ocr", "ocr")
os.makedirs(DIR, exist_ok=True)
sys.path.insert(0, ROOT)


def fatal(code, msg):
    """Say why in one line (desk shows the last line of hub.log) and exit; the supervisor decides what next."""
    print(f"FATAL: {msg}", flush=True)
    os._exit(code)

# ---------------------------------------------------------------- VNC

changed = threading.Event()
counts = {"updates": 0, "frames": 0}
last_update = [time.time()]
recent_updates = collections.deque(maxlen=200)    # times of updates that changed something
last_input = [0.0]                                 # time of the last click/key/scroll/type
_orig_commit = vclient.VNCDoToolClient.commitUpdate


def _commit(self, rectangles=None):
    """Ask for the next update as soon as one lands, so frames keep coming without polling.
    (Apple's server ignores requests for part of the framebuffer, so always ask for all of it.)"""
    counts["updates"] += 1
    if self.deferred:
        _orig_commit(self, rectangles)
    if rectangles:
        last_update[0] = time.time()
        recent_updates.append(last_update[0])
        changed.set()
    self.framebufferUpdateRequest(incremental=True)


def _lost(self, reason):
    print(f"VNC connection lost ({reason.getErrorMessage()}) — exiting so the supervisor reconnects", flush=True)
    os._exit(3)


def _keysym(self, keysym):
    """Press and release a raw keysym. Returns self: vncdotool chains every call on the previous result,
    and rfb.keyEvent returns None, which would break every call after it."""
    self.keyEvent(keysym, down=True)
    self.keyEvent(keysym, down=False)
    return self


# Apple's server (screensharingd, macOS 26) turns every pointer event that has button 4/5/6/7 down into ONE
# scroll of ONE PIXEL (CGEventCreateScrollWheelEvent, kCGScrollEventUnitPixel, ±1): button 4 = up, 5 = down,
# 6 = left, 7 = right. A normal client's "one notch" (one press) therefore moves the page by 1 point, which looks
# like scrolling does nothing. So send one press/release pair per point.
WHEEL = {"up": 1 << 3, "down": 1 << 4, "left": 1 << 5, "right": 1 << 6}


def _scroll_pixels(self, bit, count):
    for _ in range(count):
        self.pointerEvent(self.x, self.y, self.buttons | bit)
        self.pointerEvent(self.x, self.y, self.buttons)
    return self


vclient.VNCDoToolClient.commitUpdate = _commit
vclient.VNCDoToolClient.connectionLost = _lost
vclient.VNCDoToolClient.keysym = _keysym
vclient.VNCDoToolClient.scrollPixels = _scroll_pixels


def keychain_password():
    r = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-a", USER, "-w"], capture_output=True, text=True)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


password = keychain_password()
if not password:
    fatal(4, f"no password for {USER} in the keychain (service {SERVICE}) — desk password {USER}")
c = api.connect(VNC, username=USER, password=password, timeout=120)
del password
lock = threading.Lock()
pos = [0, 0]
last_click = [0.0, 0, 0]
viewer_seen = [0.0]


def screen():
    img = c.screen.copy()
    return img.crop((0, 0) + CROP) if CROP else img


def size():
    return CROP or c.screen.size


def atomic_write(name, data, mode="w"):
    tmp = os.path.join(DIR, f".{name}.tmp")
    with open(tmp, mode) as f:
        f.write(data)
    os.replace(tmp, os.path.join(DIR, name))


def write_feed():
    img = c.screen if not CROP else c.screen.crop((0, 0) + CROP)
    k = max(1, img.width // FEED_W)                     # box-reduce first: half the CPU of one big resize
    small = img.reduce(k) if k > 1 else img
    small = small.convert("RGB").resize((FEED_W, int(img.height * FEED_W / img.width)), Image.BILINEAR)
    tmp = os.path.join(DIR, ".feed.tmp.jpg")
    small.save(tmp, quality=70)
    os.replace(tmp, os.path.join(DIR, "feed.jpg"))
    counts["frames"] += 1


def feed_interval():
    """Seconds between feed frames. Fast while someone is interacting or changes are occasional; slow while the
    screen keeps changing on its own (an animation, a video) with no input for 3 s."""
    now = time.time()
    if now - last_input[0] < 3:
        return 1 / FEED_FPS
    busy = sum(1 for t in recent_updates if now - t < 2) >= 2 * 8      # ≥ 8 updates/s for the last 2 s
    return 1 / (FEED_IDLE_FPS if busy else FEED_FPS)


def feeder():
    """Write the feed on change, at an adaptive rate, and only while a PiP is watching."""
    dirty = True
    while True:
        if changed.wait(0.5):
            changed.clear()
            dirty = True
        if dirty and time.time() - viewer_seen[0] < VIEWER_TIMEOUT:
            try:
                write_feed()
                dirty = False
            except Exception as e:
                print("feed error:", e, flush=True)
            end = time.time() + feed_interval()
            while time.time() < end and time.time() - last_input[0] > 0.05:   # input cuts a slow wait short
                time.sleep(0.02)


def write_pos():
    atomic_write("pos.json", json.dumps({"x": pos[0], "y": pos[1], "click": last_click[0],
                                          "cx": last_click[1], "cy": last_click[2]}))


def settle(quiet=0.3, timeout=3.0):
    """Wait until the screen has not changed for `quiet` seconds (or `timeout`)."""
    end = time.time() + timeout
    while time.time() < end and time.time() - last_update[0] < quiet:
        time.sleep(0.05)


# ---------------------------------------------------------------- input

def glide(x, y, steps=30):
    x0, y0 = pos
    for i in range(1, steps + 1):
        e = 0.5 - math.cos(math.pi * i / steps) / 2
        pos[0], pos[1] = int(x0 + (x - x0) * e), int(y0 + (y - y0) * e)
        with lock:
            c.mouseMove(pos[0], pos[1])
        write_pos()
        if steps > 1:
            time.sleep(0.015)


CONTROL_KEYS = {"\n": "return", "\r": "return", "\t": "tab"}


def type_char(ch):
    """Latin-1 goes through vncdotool's key names; anything else as a Unicode keysym (0x01000000 | code point).
    Apple's agent maps a keysym to a key of the current layout, and when there is none (kana, kanji) posts a key
    event carrying the character itself (CGEventKeyboardSetUnicodeString) — except in secure fields. BMP only."""
    with lock:
        if ch in CONTROL_KEYS:
            c.keyPress(CONTROL_KEYS[ch])
        elif ord(ch) < 256:
            c.keyPress(ch)
        elif ord(ch) <= 0xFFFF:
            c.keysym(0x01000000 | ord(ch))
        else:
            raise ValueError(f"U+{ord(ch):X} is outside the BMP; Apple's server cannot type it (use paste)")


def scroll(direction, px):
    """px points in `direction`, paced like a real wheel (4 points every 5 ms)."""
    bit = WHEEL[direction]
    left = max(0, min(int(px), 20000))
    while left > 0:
        n = min(4, left)
        with lock:
            c.scrollPixels(bit, n)
        left -= n
        time.sleep(0.005)


# ---------------------------------------------------------------- screenshots (cursor drawn in, unless cursor=0)

_sprites = {}


def sprite(k):
    k = round(k, 2)
    if k in _sprites:
        return _sprites[k]
    ss = 4
    u = 1.25 * k * ss
    font = ImageFont.truetype("/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc", max(8, int(10.5 * k * ss)))
    tw = font.getbbox(USER)[2]
    w, h = int(22 * u + tw + 14 * u), int(34 * u)
    arrow = [(2, 2), (2, 19), (6.6, 14.8), (9.6, 21.6), (12.4, 20.4), (9.4, 13.8), (15.4, 13.8)]
    pts = [(x * u, y * u) for x, y in arrow]
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon([(x + 1.2 * u, y + 1.6 * u) for x, y in pts], fill=(0, 0, 0, 110))
    im = Image.alpha_composite(Image.new("RGBA", (w, h), (0, 0, 0, 0)), shadow.filter(ImageFilter.GaussianBlur(1.6 * u)))
    d = ImageDraw.Draw(im)
    d.polygon(pts, fill=COLOR + (255,), outline=(255, 255, 255, 255), width=int(1.6 * u))
    lx, ly, pad, th = 13 * u, 17 * u, 4.5 * u, font.getbbox("Ag")[3]
    d.rounded_rectangle((lx, ly, lx + tw + 2 * pad, ly + th + 1.6 * pad), radius=(th + 1.6 * pad) / 2,
                        fill=COLOR + (255,), outline=(255, 255, 255, 230), width=int(1.1 * u))
    d.text((lx + pad, ly + 0.55 * pad), USER, font=font, fill=(255, 255, 255, 255))
    _sprites[k] = im.resize((w // ss, h // ss), Image.LANCZOS)
    return _sprites[k]


def shot(width, cursor=True):
    img = screen().convert("RGB")
    if width and width != img.width:
        img = img.resize((width, int(img.height * width / img.width)))
    if cursor:
        sp = sprite(img.width / 1200)
        k = img.width / size()[0]
        img.paste(sp, (int(pos[0] * k), int(pos[1] * k)), sp)
    path = os.path.join(DIR, "shot.png")
    img.save(path)
    return path


# ---------------------------------------------------------------- lock screen

LOCK_WORDS = ("パスワードを入力", "パスワード", "enterpassword", "password", "touchid")
STALE_S = 90               # no screen update for this long (the menu bar clock changes every minute) → look closer
lockstate = {"locked": None, "how": None, "checked": 0.0, "note": "", "attempts": []}
unlocking = threading.Lock()


def ax_client():
    try:
        from desk.ax import AX
        return AX(USER)
    except Exception:
        return None


def ocr_rows():
    """Text on screen (Vision), from a half-size copy without the cursor: [{text, x, y, w, h}], image height."""
    img = screen().convert("RGB")
    img = img.resize((img.width // 2, img.height // 2))
    path = os.path.join(DIR, "lockcheck.jpg")
    img.save(path, quality=85)
    out = subprocess.run([OCR_BIN, path], capture_output=True, text=True, timeout=30).stdout
    return [json.loads(l) for l in out.splitlines() if l.strip()], img.height


def looks_locked():
    """(locked, how). axd asks the window server; without axd the screen is read: the lock screen of a
    Screen Sharing session shows the wallpaper with no text at all, or a password prompt without a menu bar."""
    ax = ax_client()
    h = ax.health() if ax else None
    if h is not None and "locked" in h:
        return bool(h["locked"]), "axd"
    if not os.path.exists(OCR_BIN):
        return None, "no axd, no ocr"
    rows, height = ocr_rows()
    rows = [r for r in rows if len(r["text"].strip()) >= 2]
    norm = lambda t: t.replace(" ", "").lower()
    menubar = any(r["y"] < height * 0.03 for r in rows)
    prompt = any(w in norm(r["text"]) for r in rows for w in LOCK_WORDS)
    return (not rows) or (prompt and not menubar), f"ocr ({len(rows)} lines, menu bar {'yes' if menubar else 'no'})"


def check_lock():
    locked, how = looks_locked()
    if locked is not None:
        if locked != lockstate["locked"]:
            print(f"{time.strftime('%T')} session {'LOCKED' if locked else 'unlocked'} (by {how})", flush=True)
        lockstate.update(locked=locked, how=how, checked=time.time())
    return locked


def unlock(reason, force=False):
    """desk unlock's method: shift to wake, clear the field, type the password from the keychain at 0.15 s a key,
    return. At most 3 automatic tries in 10 minutes (a wrong password must not hammer the lock screen)."""
    with unlocking:
        now = time.time()
        lockstate["attempts"] = [t for t in lockstate["attempts"] if now - t < 600]
        if not force and len(lockstate["attempts"]) >= 3:
            lockstate["note"] = "3 unlock tries in 10 min failed — run desk unlock " + USER
            return False
        lockstate["attempts"].append(now)
        with lock:
            c.keyPress("lshift")
        time.sleep(1.0)
        if lockstate["how"] != "axd" and check_lock() is False:     # it was only asleep: never type the password
            lockstate["note"] = "woke up without a password"
            return True
        pw = keychain_password()
        if not pw:
            lockstate["note"] = f"no password in the keychain (desk password {USER})"
            return False
        with lock:
            for _ in range(16):
                c.keyPress("bsp")
        for ch in pw:
            type_char(ch)
            time.sleep(0.15)                      # the lock screen drops keys typed faster
        del pw
        time.sleep(0.5)
        with lock:
            c.keyPress("return")
        print(f"{time.strftime('%T')} unlock ({reason}): password typed", flush=True)
        time.sleep(4)
        ok = check_lock() is False
        lockstate["note"] = "unlocked" if ok else "still locked after typing the password"
        print(f"{time.strftime('%T')} unlock ({reason}): {lockstate['note']}", flush=True)
        return ok


def lockwatch():
    """Look at the lock state: right after connecting (a lock drops the connection, so a new hub is the moment),
    every 15 s through axd, and by reading the screen when it has not changed for STALE_S seconds."""
    time.sleep(2)
    settle(quiet=1.0, timeout=8)
    last_ocr = 0.0
    first = True
    while True:
        try:
            ax = ax_client()
            via_axd = bool(ax and ax.health())
            stale = time.time() - last_update[0] > STALE_S
            if first or via_axd or (stale and time.time() - last_ocr > STALE_S):
                if not via_axd:
                    last_ocr = time.time()
                if check_lock() and AUTO_UNLOCK:
                    unlock("auto")
            first = False
        except Exception as e:
            print("lockwatch error:", e, flush=True)
        time.sleep(15)


def guard_input():
    """Before input: a known-locked session is unlocked first (or the request fails with 423)."""
    last_input[0] = time.time()
    if lockstate["locked"] and lockstate["how"] == "axd":
        check_lock()
    if not lockstate["locked"]:
        return None
    if AUTO_UNLOCK and unlock("before input"):
        return None
    return {"error": f"session of {USER} is locked ({lockstate['note'] or 'auto-unlock is off'}) — desk unlock {USER}",
            "locked": True}


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # never log query strings: typed text (passwords) travels in them
        pass

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/pos":                       # also tells the hub a PiP is watching
                viewer_seen[0] = time.time()
                w, h = size()
                return self.reply(200, {"x": pos[0], "y": pos[1], "click": last_click[0], "cx": last_click[1],
                                        "cy": last_click[2], "user": USER, "color": COLOR, "slot": SLOT, "w": w, "h": h,
                                        "feed": os.path.join(DIR, "feed.jpg"), "posfile": os.path.join(DIR, "pos.json")})
            if u.path == "/stats":
                return self.reply(200, {**counts, "viewer": time.time() - viewer_seen[0] < VIEWER_TIMEOUT,
                                        "locked": lockstate["locked"], "lock_how": lockstate["how"],
                                        "lock_note": lockstate["note"],
                                        "since_update": round(time.time() - last_update[0], 1),
                                        "feed_fps": round(1 / feed_interval(), 1)})
            if u.path == "/lock":                       # ?check=1 looks now (axd, or reads the screen)
                if q.get("check") == "1":
                    check_lock()
                return self.reply(200, {k: lockstate[k] for k in ("locked", "how", "note")})
            if u.path == "/unlock":
                ok = unlock("asked", force=True)
                return self.reply(200 if ok else 409, {"ok": ok, "note": lockstate["note"]})
            if u.path in ("/click", "/key", "/type", "/paste", "/scroll"):
                err = guard_input()
                if err:
                    return self.reply(423, err)
            if u.path == "/move":
                glide(int(q["x"]), int(q["y"]))
            elif u.path == "/click":
                glide(int(q["x"]), int(q["y"]), 1 if q.get("fast") else 30)
                with lock:
                    for _ in range(int(q.get("n", 1))):
                        c.mousePress(int(q.get("b", 1)))
                last_click[:] = [time.time(), pos[0], pos[1]]
                write_pos()
            elif u.path == "/key":
                with lock:
                    c.keyPress(q["k"])
            elif u.path == "/type":                     # any text, Japanese included; d = seconds between keys
                for ch in q["t"]:
                    type_char(ch)
                    time.sleep(float(q.get("d", 0.04)))
            elif u.path == "/paste":
                q["t"].encode("latin-1")               # the RFB clipboard is Latin-1 only (use /type for the rest)
                with lock:
                    c.paste(q["t"])
                    time.sleep(0.3)
                    c.keyPress("super-v")
            elif u.path == "/scroll":                   # d=down|up|left|right, n notches (SCROLL_PX each) or px
                d = q.get("d", "down")
                if d not in WHEEL:
                    return self.reply(400, {"error": "d must be down, up, left or right"})
                glide(int(q["x"]), int(q["y"]), 1 if q.get("fast") else 30)
                scroll(d, int(q["px"]) if "px" in q else int(q.get("n", 3)) * SCROLL_PX)
            elif u.path == "/shot":                     # waits for the screen to settle (max `wait` s)
                settle(quiet=float(q.get("quiet", 0.3)), timeout=float(q.get("wait", 3.0)))
                path = shot(int(q.get("w", 1000)), cursor=q.get("cursor", "1") != "0")
                return self.reply(200, {"ok": True, "path": path, "pos": pos, "size": size()})
            else:
                return self.reply(404, {"error": "unknown path"})
            self.reply(200, {"ok": True, "pos": pos})
        except Exception as e:
            self.reply(500, {"error": str(e)})


def serve():
    for _ in range(20):                                # a previous hub may still be letting go of the port
        try:
            return ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"port {PORT} stays busy")


if __name__ == "__main__":
    try:
        c.refreshScreen()
    except Exception as e:
        fatal(5, f"VNC login as {USER} at {VNC} failed: {e or type(e).__name__} (Screen Sharing on? password right? desk doctor)")
    w, h = size()
    pos[:] = [w // 2, h // 2]
    write_pos()
    server = serve()
    threading.Thread(target=feeder, daemon=True).start()
    threading.Thread(target=lockwatch, daemon=True).start()
    print(f"hub ready: user={USER} http://127.0.0.1:{PORT} framebuffer={c.screen.size} feed={DIR}/feed.jpg", flush=True)
    server.serve_forever()
