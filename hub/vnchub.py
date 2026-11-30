"""claude-desk hub: one VNC connection into a macOS user's own session.

- Keeps the framebuffer fresh (continuous incremental updates) and writes a JPEG feed for the PiP viewer.
- Serves a small local HTTP API (127.0.0.1 only) to move/click/type/scroll and to take screenshots.
- The pointer is never the owner's: input goes over VNC into the other user's session.

Config (environment):
  HUB_USER       macOS short name to log in as (default: claude)
  HUB_PORT       HTTP port (default: 7790)
  HUB_KEYCHAIN   keychain service holding the user's password (default: claude-desk; account = HUB_USER)
  HUB_VNC        VNC server (default: 127.0.0.1::5900)
  HUB_CROP       WxH of the session's main display inside the framebuffer, e.g. 3024x1964 (default: whole framebuffer)
  HUB_DIR        where feed.jpg / shot.png go (default: ~/Library/Caches/claude-desk/<user>)
  HUB_COLOR      cursor color "R,G,B" (desk passes the user's color from desk/config.py)
  HUB_SLOT       where the PiP sits, 0-3 (reported by /pos)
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
FEED_W = 1200
COLOR = tuple(int(v) for v in os.environ.get("HUB_COLOR", "217,119,87").split(","))
SLOT = int(os.environ.get("HUB_SLOT", "0"))
os.makedirs(DIR, exist_ok=True)

# Ask for the next update as soon as one lands, so frames keep coming without polling.
# (Apple's server ignores requests for part of the framebuffer, so always ask for all of it.)
changed = threading.Event()
counts = {"updates": 0, "frames": 0}
_orig_commit = vclient.VNCDoToolClient.commitUpdate
def _commit(self, rectangles=None):
    counts["updates"] += 1
    if self.deferred:
        _orig_commit(self, rectangles)
    if rectangles:
        changed.set()
    self.framebufferUpdateRequest(incremental=True)
vclient.VNCDoToolClient.commitUpdate = _commit

password = subprocess.check_output(["security", "find-generic-password", "-s", SERVICE, "-a", USER, "-w"], text=True).strip()
c = api.connect(VNC, username=USER, password=password)
del password
lock = threading.Lock()
pos = [0, 0]
last_click = [0.0, 0, 0]


def screen():
    img = c.screen.copy()
    return img.crop((0, 0) + CROP) if CROP else img


def write_feed():
    img = screen()
    small = img.convert("RGB").resize((FEED_W, int(img.height * FEED_W / img.width)), Image.BILINEAR, reducing_gap=2.0)
    tmp = os.path.join(DIR, "feed.tmp.jpg")
    small.save(tmp, quality=70)
    os.replace(tmp, os.path.join(DIR, "feed.jpg"))
    counts["frames"] += 1
    return img


def feeder():
    last = 0.0
    while True:
        changed.wait(0.5)
        changed.clear()
        try:
            write_feed()
        except Exception as e:
            print("feed error:", e, flush=True)
        dt = time.time() - last
        last = time.time()
        if dt < 0.03:
            time.sleep(0.03 - dt)


# --- cursor drawn into screenshots (the PiP draws its own, live) ---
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


def draw_cursor(img, scale):
    sp = sprite(img.width / 1200)
    img.paste(sp, (int(pos[0] * scale), int(pos[1] * scale)), sp)


def glide(x, y, steps=30):
    x0, y0 = pos
    for i in range(1, steps + 1):
        e = 0.5 - math.cos(math.pi * i / steps) / 2
        pos[0], pos[1] = int(x0 + (x - x0) * e), int(y0 + (y - y0) * e)
        with lock:
            c.mouseMove(pos[0], pos[1])
        if steps > 1:
            time.sleep(0.015)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # never log query strings: typed text (passwords) travels in them
        pass

    def reply(self, code, body):
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/pos":
                w, h = CROP or c.screen.size
                return self.reply(200, {"x": pos[0], "y": pos[1], "click": last_click[0], "cx": last_click[1], "cy": last_click[2],
                                        "user": USER, "color": COLOR, "slot": SLOT, "w": w, "h": h, "feed": os.path.join(DIR, "feed.jpg")})
            if u.path == "/stats":
                return self.reply(200, counts)
            if u.path == "/move":
                glide(int(q["x"]), int(q["y"]))
            elif u.path == "/click":
                glide(int(q["x"]), int(q["y"]), 1 if q.get("fast") else 30)
                with lock:
                    for _ in range(int(q.get("n", 1))):
                        c.mousePress(int(q.get("b", 1)))
                last_click[:] = [time.time(), pos[0], pos[1]]
            elif u.path == "/key":
                with lock:
                    c.keyPress(q["k"])
            elif u.path == "/type":   # d = seconds between keys (the lock screen needs ~0.15)
                for ch in q["t"]:
                    with lock:
                        c.keyPress(ch)
                    time.sleep(float(q.get("d", 0.04)))
            elif u.path == "/paste":
                q["t"].encode("latin-1")  # the RFB clipboard is Latin-1 only; fail here instead of wedging the connection
                with lock:
                    c.paste(q["t"])
                    time.sleep(0.3)
                    c.keyPress("super-v")
            elif u.path == "/scroll":
                glide(int(q["x"]), int(q["y"]))
                with lock:
                    for _ in range(int(q.get("n", 3))):
                        c.mousePress(5 if q.get("d", "down") == "down" else 4)
            elif u.path == "/shot":
                time.sleep(float(q.get("wait", 1.0)))
                img = write_feed()
                w = int(q.get("w", 1000))
                im = img.convert("RGB").resize((w, int(img.height * w / img.width)))
                draw_cursor(im, w / img.width)
                path = os.path.join(DIR, "shot.png")
                im.save(path)
                return self.reply(200, {"ok": True, "path": path, "pos": pos})
            else:
                return self.reply(404, {"error": "unknown path"})
            self.reply(200, {"ok": True, "pos": pos})
        except Exception as e:
            self.reply(500, {"error": str(e)})


if __name__ == "__main__":
    c.refreshScreen()
    w, h = CROP or c.screen.size
    pos[:] = [w // 2, h // 2]
    threading.Thread(target=feeder, daemon=True).start()
    print(f"hub ready: user={USER} http://127.0.0.1:{PORT} framebuffer={c.screen.size} feed={DIR}/feed.jpg", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
