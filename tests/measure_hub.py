"""Measure a hub's CPU against tests/fake_rfb.py (no macOS session needed).

  .venv/bin/python tests/measure_hub.py [--hub hub/vnchub.py] [--anim 60] [--seconds 30] [--viewer]

Starts a fake server (3024x1964, a square changing `anim` times a second) and the hub with HUB_USER=fakeuser,
HUB_KEYCHAIN=claude-desk-test (store any password there first:
security add-generic-password -U -s claude-desk-test -a fakeuser -w x), polls /pos once a second when --viewer
(like a PiP), and prints the hub's CPU time per second of wall time, measured with ps.
"""
import argparse, json, os, subprocess, sys, tempfile, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, ".venv", "bin", "python")


def cputime(pid):
    """Total CPU seconds of a process (ps TIME, m:ss.cc)."""
    t = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    m, s = t.split(":")
    return int(m) * 60 + float(s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hub", default=os.path.join(ROOT, "hub", "vnchub.py"))
    ap.add_argument("--anim", type=float, default=60)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--viewer", action="store_true")
    ap.add_argument("--vnc-port", type=int, default=5998)
    ap.add_argument("--http-port", type=int, default=7798)
    a = ap.parse_args()
    d = tempfile.mkdtemp(prefix="hubmeasure-")
    fake = subprocess.Popen([PY, os.path.join(ROOT, "tests", "fake_rfb.py"), "--port", str(a.vnc_port), "--log",
                             os.path.join(d, "events.jsonl"), "--anim", str(a.anim), "--size", "3024x1964"],
                            stdout=subprocess.DEVNULL)
    time.sleep(1)
    env = {**os.environ, "HUB_USER": "fakeuser", "HUB_KEYCHAIN": "claude-desk-test", "HUB_PORT": str(a.http_port),
           "HUB_VNC": f"127.0.0.1::{a.vnc_port}", "HUB_DIR": d, "HUB_AUTO_UNLOCK": "0"}
    hub = subprocess.Popen([PY, "-W", "ignore", a.hub], env=env, stdout=open(os.path.join(d, "hub.log"), "w"),
                           stderr=subprocess.STDOUT)
    try:
        url = f"http://127.0.0.1:{a.http_port}"
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/stats", timeout=1); break
            except Exception:
                time.sleep(0.2)
        time.sleep(3)                                  # the first full frame
        c0, t0 = cputime(hub.pid), time.time()
        s0 = json.load(urllib.request.urlopen(url + "/stats"))
        while time.time() - t0 < a.seconds:
            if a.viewer:
                urllib.request.urlopen(url + "/pos", timeout=2).read()
            time.sleep(1)
        c1, t1 = cputime(hub.pid), time.time()
        s1 = json.load(urllib.request.urlopen(url + "/stats"))
        wall = t1 - t0
        print(json.dumps({"hub": os.path.basename(a.hub), "anim_hz": a.anim, "viewer": a.viewer,
                          "cpu_percent": round(100 * (c1 - c0) / wall, 1),
                          "updates_per_s": round((s1["updates"] - s0["updates"]) / wall, 1),
                          "frames_per_s": round((s1["frames"] - s0["frames"]) / wall, 1)}))
    finally:
        hub.terminate(); fake.terminate()
        hub.wait(); fake.wait()


if __name__ == "__main__":
    sys.exit(main())
