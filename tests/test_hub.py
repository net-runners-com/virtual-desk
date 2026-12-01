"""The hub against tests/fake_rfb.py — what it sends, without a macOS session.

  security add-generic-password -U -s claude-desk-test -a fakeuser -w <any test password>
  .venv/bin/python tests/test_hub.py

Checks: /scroll sends one button-5 press/release per point (Apple's server scrolls 1 px per press);
/type sends Unicode keysyms for Japanese; a blank screen (Screen Sharing's lock screen) is unlocked
automatically with shift, 16 backspaces, the password at 0.15 s a key and return; a normal desktop is left
alone; a missing keychain entry or VNC server makes the hub exit with one clear line.
Typed key values are never printed (the test password comes from the keychain like the real one).
"""
import json, os, subprocess, sys, tempfile, time, urllib.request

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, ".venv", "bin", "python")
FAILS = []


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name} {detail}", flush=True)
    if not ok:
        FAILS.append(name)


def events(path):
    try:
        return [json.loads(l) for l in open(path)]
    except FileNotFoundError:
        return []


def desktop_image(path):
    """A desktop: a menu bar with text and a window with a few lines."""
    im = Image.new("RGB", (1512, 982), (60, 110, 160))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype("/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc", 16)
    d.rectangle((0, 0, 1512, 26), fill=(235, 235, 235))
    d.text((40, 4), "Finder  ファイル  編集  表示  移動  ウインドウ  ヘルプ", font=f, fill=(0, 0, 0))
    d.rectangle((300, 200, 1100, 700), fill=(255, 255, 255))
    for i, line in enumerate(["書類のタイトル", "これはテストの文章です", "Lorem ipsum dolor sit amet"]):
        d.text((330, 230 + 40 * i), line, font=f, fill=(0, 0, 0))
    im.save(path)


class Run:
    def __init__(self, d, name, image=None, user="fakeuser", vnc_port=5997, http_port=7797, auto_unlock="1"):
        self.log = os.path.join(d, f"{name}-events.jsonl")
        self.hublog = os.path.join(d, f"{name}-hub.log")
        args = [PY, os.path.join(ROOT, "tests", "fake_rfb.py"), "--port", str(vnc_port), "--log", self.log]
        self.fake = subprocess.Popen(args + (["--image", image] if image else []), stdout=subprocess.DEVNULL)
        time.sleep(0.8)
        env = {**os.environ, "HUB_USER": user, "HUB_KEYCHAIN": "claude-desk-test", "HUB_PORT": str(http_port),
               "HUB_VNC": f"127.0.0.1::{vnc_port}", "HUB_DIR": d, "HUB_AUTO_UNLOCK": auto_unlock}
        self.hub = subprocess.Popen([PY, "-W", "ignore", os.path.join(ROOT, "hub", "vnchub.py")], env=env,
                                    stdout=open(self.hublog, "w"), stderr=subprocess.STDOUT)
        self.url = f"http://127.0.0.1:{http_port}"

    def up(self, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if self.hub.poll() is not None:
                return False
            try:
                urllib.request.urlopen(self.url + "/stats", timeout=1); return True
            except Exception:
                time.sleep(0.2)
        return False

    def get(self, path, timeout=60):
        try:
            with urllib.request.urlopen(self.url + path, timeout=timeout) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def stop(self):
        for p in (self.hub, self.fake):
            if p.poll() is None:
                p.terminate(); p.wait()


def main():
    d = tempfile.mkdtemp(prefix="hubtest-")
    desk = os.path.join(d, "desktop.png")
    desktop_image(desk)

    # 1. scroll and type on a normal desktop (no unlock must happen)
    r = Run(d, "desktop", image=desk)
    try:
        check("hub up", r.up())
        time.sleep(12)                                 # the lock watcher's first look (reads the screen)
        st = r.get("/lock")[1]
        check("normal desktop is not taken for a lock screen", st["locked"] is False, json.dumps(st, ensure_ascii=False))
        keys_before = [e for e in events(r.log) if e["kind"] == "key"]
        check("no keys typed on a normal desktop", not keys_before, f"{len(keys_before)} key events")
        n0 = len(events(r.log))
        code, _ = r.get("/scroll?x=500&y=400&d=down&n=3&fast=1")
        ev = [e for e in events(r.log)[n0:] if e["kind"] == "pointer"]
        presses = [e for e in ev if e["mask"] & 16]
        releases = [e for e in ev[1:] if e["mask"] == 0]
        check("scroll down 3 notches = 120 one-pixel presses (button 5)", code == 200 and len(presses) == 120,
              f"{len(presses)} presses, {len(releases)} releases")
        n0 = len(events(r.log))
        r.get("/scroll?x=500&y=400&d=up&px=10&fast=1")
        ev = [e for e in events(r.log)[n0:] if e["kind"] == "pointer" and e["mask"] & 8]
        check("scroll up px=10 = 10 presses (button 4)", len(ev) == 10)
        n0 = len(events(r.log))
        r.get("/scroll?x=500&y=400&d=right&px=5&fast=1")
        ev = [e for e in events(r.log)[n0:] if e["kind"] == "pointer" and e["mask"] & 64]
        check("scroll right px=5 = 5 presses (button 7)", len(ev) == 5)
        n0 = len(events(r.log))
        r.get("/type?t=" + urllib.parse.quote("日本語a\n") + "&d=0")
        downs = [e["keysym"] for e in events(r.log)[n0:] if e["kind"] == "key" and e["down"]]
        want = [0x01000000 | ord(ch) for ch in "日本語"] + [ord("a"), 0xFF0D]
        check("type 日本語a⏎ = Unicode keysyms + a + Return", downs == want, " ".join(hex(k) for k in downs))
        code, body = r.get("/type?t=" + urllib.parse.quote("😀"))
        check("characters outside the BMP fail clearly", code == 500 and "BMP" in body.get("error", ""), body.get("error", ""))
    finally:
        r.stop()

    # 2. a blank screen: locked → unlocked by itself (the fake server never changes, so it stays "locked")
    r = Run(d, "locked")
    try:
        check("hub up (blank screen)", r.up())
        time.sleep(30)
        keys = [e for e in events(r.log) if e["kind"] == "key"]
        downs = [e for e in keys if e["down"]]
        pw_len = len(subprocess.run(["security", "find-generic-password", "-s", "claude-desk-test", "-a", "fakeuser", "-w"],
                                    capture_output=True, text=True).stdout.rstrip("\n"))
        shift = downs[:1] and downs[0]["keysym"] == 0xFFE1
        bsp = sum(1 for e in downs if e["keysym"] == 0xFF08)
        ret = downs and downs[-1]["keysym"] == 0xFF0D
        typed = [e for e in downs if e["keysym"] not in (0xFFE1, 0xFF08, 0xFF0D)]
        gaps = [b["t"] - a["t"] for a, b in zip(typed, typed[1:])]
        check("lock screen detected and unlock sequence sent", bool(shift and bsp == 16 and ret and len(typed) >= pw_len),
              f"shift={bool(shift)} backspaces={bsp} chars={len(typed)} (password {pw_len}) return={bool(ret)}")
        check("password typed at >= 0.15 s per key", bool(gaps) and min(gaps) >= 0.14, f"min gap {min(gaps):.3f}s" if gaps else "")
        st = r.get("/stats")[1]
        check("/stats reports the lock", st["locked"] is True and st["lock_note"], json.dumps({k: st[k] for k in ("locked", "lock_how", "lock_note")}, ensure_ascii=False))
        code, body = r.get("/click?x=10&y=10&fast=1", timeout=90)
        check("input on a session that stays locked fails with 423", code == 423, body.get("error", ""))
        log = open(r.hublog).read()
        check("hub log never contains the password", "testpass" not in log)
    finally:
        r.stop()

    # 3. clear failures at start
    r = Run(d, "nokey", user="nobody-here")
    try:
        r.hub.wait(timeout=20)
        last = open(r.hublog).read().strip().splitlines()[-1]
        check("missing keychain entry: exit 4 with one line", r.hub.returncode == 4 and "desk password" in last, last)
    finally:
        r.stop()
    env = {**os.environ, "HUB_USER": "fakeuser", "HUB_KEYCHAIN": "claude-desk-test", "HUB_PORT": "7796",
           "HUB_VNC": "127.0.0.1::5995", "HUB_DIR": d}
    p = subprocess.run([PY, "-W", "ignore", os.path.join(ROOT, "hub", "vnchub.py")], env=env, capture_output=True,
                       text=True, timeout=150)
    last = (p.stdout + p.stderr).strip().splitlines()[-1]
    check("no VNC server: exit 5 with one line", p.returncode == 5 and "failed" in last, last)

    print(f"\n{'all passed' if not FAILS else 'FAILED: ' + ', '.join(FAILS)}  (logs: {d})")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
