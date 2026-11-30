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
"""
import json, math, os, subprocess, threading, time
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
VIEWER_TIMEOUT = 3.0       # seconds without a PiP asking /pos → stop writing the feed
os.makedirs(DIR, exist_ok=True)

# ---------------------------------------------------------------- VNC

changed = threading.Event()
counts = {"updates": 0, "frames": 0}
last_update = [time.time()]
_orig_commit = vclient.VNCDoToolClient.commitUpdate


def _commit(self, rectangles=None):
    """Ask for the next update as soon as one lands, so frames keep coming without polling.
    (Apple's server ignores requests for part of the framebuffer, so always ask for all of it.)"""
    counts["updates"] += 1
    if self.deferred:
        _orig_commit(self, rectangles)
    if rectangles:
        last_update[0] = time.time()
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


vclient.VNCDoToolClient.commitUpdate = _commit
vclient.VNCDoToolClient.connectionLost = _lost
vclient.VNCDoToolClient.keysym = _keysym

password = subprocess.check_output(["security", "find-generic-password", "-s", SERVICE, "-a", USER, "-w"], text=True).strip()
c = api.connect(VNC, username=USER, password=password)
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
    img = screen().convert("RGB")
    small = img.resize((FEED_W, int(img.height * FEED_W / img.width)), Image.BILINEAR, reducing_gap=2.0)
    tmp = os.path.join(DIR, ".feed.tmp.jpg")
    small.save(tmp, quality=70)
    os.replace(tmp, os.path.join(DIR, "feed.jpg"))
    counts["frames"] += 1


def feeder():
    """Write the feed on change, at most ~30 times a second, and only while a PiP is watching."""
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
            time.sleep(0.033)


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


def type_char(ch):
    """Latin-1 goes through vncdotool's key names (shift for capitals); anything else as a Unicode keysym."""
    with lock:
        if ord(ch) < 256:
            c.keyPress(ch)
        else:
            c.keysym(0x01000000 | ord(ch))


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
                return self.reply(200, {**counts, "viewer": time.time() - viewer_seen[0] < VIEWER_TIMEOUT})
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
            elif u.path == "/scroll":
                glide(int(q["x"]), int(q["y"]))
                with lock:
                    for _ in range(int(q.get("n", 3))):
                        c.mousePress(5 if q.get("d", "down") == "down" else 4)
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
    c.refreshScreen()
    w, h = size()
    pos[:] = [w // 2, h // 2]
    write_pos()
    server = serve()
    threading.Thread(target=feeder, daemon=True).start()
    print(f"hub ready: user={USER} http://127.0.0.1:{PORT} framebuffer={c.screen.size} feed={DIR}/feed.jpg", flush=True)
    server.serve_forever()
