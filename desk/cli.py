"""desk — run several macOS agent sessions side by side and watch them in PiPs.

  desk start    [user ...|all] [--no-pip] [--force]
                                            log each user in over VNC (creates the session), start its hub and PiP;
                                            estimates the memory first and refuses when the machine would start swapping
  desk stop     [user ...|all]              stop hubs and PiPs
  desk status                               what is running, memory per session
  desk doctor                               check Screen Sharing, users, sessions, passwords, hubs, the app
  desk setup    [--all]                     checklist: users, shared data, Screen Sharing, slimming … (one sudo)
  desk firstrun [user ...|all]              click through macOS Setup Assistant in new sessions
  desk unlock   [user ...]                  type the password into a lock screen
  desk password user                        store a user's macOS password in the login keychain
  desk logout   user ...                    stop its hub and end the session (sudo) — frees its memory
  desk vc       [-u user] …                 drive a session (same as bin/vc; see desk/vc.py)
"""
import os, signal, socket, subprocess, sys, threading, time

from .config import AGENTS, APP, HUB, PIP_BIN, PIP_SRC, ROOT, SCREEN_SHARING_GROUP, VENV_PY, Agent, agents
from . import memory
from .hubclient import Hub
from .macos import has_session, in_group, keychain_get, keychain_password_ok, run, uid, user_exists


# ---------------------------------------------------------------- processes (pid files in the user's run dir)

def pid_of(a: Agent, what):
    try:
        pid = int(open(os.path.join(a.run_dir, f"{what}.pid")).read())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def spawn(a: Agent, what, argv, env=None):
    log = open(os.path.join(a.run_dir, f"{what}.log"), "a")
    p = subprocess.Popen(argv, stdout=log, stderr=log, stdin=subprocess.DEVNULL, cwd=ROOT,
                         env={**os.environ, **(env or {})}, start_new_session=True)
    open(os.path.join(a.run_dir, f"{what}.pid"), "w").write(str(p.pid))
    return p.pid


def kill(a: Agent, what):
    pid = pid_of(a, what)
    if pid:
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass
    try:
        os.remove(os.path.join(a.run_dir, f"{what}.pid"))
    except OSError:
        pass
    return pid is not None


def supervise(name):
    """Keep the hub running: the server drops the connection whenever the session changes
    (Setup Assistant, lock screen, logout), and the hub then exits."""
    a = agents([name])[0]
    # HUB_CROP passes through from the caller's environment
    env = {**os.environ, "HUB_USER": a.name, "HUB_PORT": str(a.port), "HUB_SLOT": str(a.slot),
           "HUB_COLOR": ",".join(map(str, a.color))}
    child = None

    def stop(*_):
        if child and child.poll() is None:
            child.terminate()
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    while True:
        for pid in run("lsof", "-ti", f"tcp:{a.port}", "-sTCP:LISTEN").stdout.split():
            if "vnchub.py" in run("ps", "-o", "command=", "-p", pid).stdout:
                print(f"stale hub {pid} on port {a.port}, ending it", flush=True)
                os.kill(int(pid), signal.SIGKILL)
        child = subprocess.Popen([VENV_PY, "-W", "ignore", HUB], env=env)
        code = child.wait()
        print(f"hub exited ({code}) {time.strftime('%T')}, reconnecting", flush=True)
        time.sleep(2)


# ---------------------------------------------------------------- commands

def ensure_built(pip=True):
    if not os.path.exists(VENV_PY):
        run(sys.executable, "-m", "venv", os.path.join(ROOT, ".venv"), check=True)
        run(VENV_PY, "-m", "pip", "-q", "install", "-r", os.path.join(ROOT, "hub", "requirements.txt"), check=True)
    builds = [(os.path.join(ROOT, "ocr", "main.swift"), os.path.join(ROOT, "ocr", "ocr"))]
    if pip:
        builds.append((PIP_SRC, PIP_BIN))
    for src, out in builds:
        if not os.path.exists(out) or os.path.getmtime(src) > os.path.getmtime(out):
            run("swiftc", "-O", src, "-o", out, check=True)


def start(args):
    no_pip = "--no-pip" in args
    targets = [a for a in agents([x for x in args if not x.startswith("--")]) if keychain_get(a.name)
               or print(f"{a.name}: no password stored — desk password {a.name}")]
    if not memory.check(targets, lambda a: pid_of(a, "hub") is not None, force="--force" in args):
        sys.exit(1)
    ensure_built(pip=not no_pip)
    started = []
    for a in targets:
        if not pid_of(a, "hub"):
            spawn(a, "hub", [sys.executable, "-m", "desk", "_supervise", a.name])
        started.append(a)
    for a in started:          # a first login over VNC creates the session and can take more than 30 s
        hub = Hub(a.url)
        for _ in range(120):
            if hub.up():
                break
            time.sleep(0.5)
        print(f"{a.name}: hub {a.url}" if hub.up() else f"{a.name}: hub not up yet — see {a.run_dir}/hub.log")
        memory.record(a)
        if not no_pip:
            kill(a, "pip")
            spawn(a, "pip", [PIP_BIN, a.url])


def stop(args):
    for a in agents(args):
        kill(a, "pip")
        print(f"{a.name}: {'stopped' if kill(a, 'hub') else 'was not running'}")


def status(args):
    m = memory.system()
    print(f"memory: {m['available']} of {m['total']} MB available, swap {m['swap_used']:.0f}/{m['swap_total']:.0f} MB")
    for a in AGENTS:
        s, mb = Hub(a.url).stats(), memory.record(a)
        print(f"{a.name:<8} session {str(mb) + ' MB' if mb else 'none':<9} hub {'up' if s else 'down':<4} "
              f"pip {'on' if pid_of(a, 'pip') else 'off'}")


def vnc_auth_types():
    try:
        with socket.create_connection(("127.0.0.1", 5900), timeout=2) as s:
            s.recv(12)
            s.sendall(b"RFB 003.889\n")
            return list(s.recv(s.recv(1)[0]))
    except OSError:
        return None


def doctor(args):
    types = vnc_auth_types()
    if types is None:
        print("screen sharing: NOT reachable on 127.0.0.1:5900")
    else:
        print(f"screen sharing: on, auth types {types}")
        if 2 in types:
            print("  WARN: VNC password access is on (that password controls the owner's screen) — desk setup turns it off")
    for a in AGENTS:
        u = a.name
        if not user_exists(u):
            print(f"{u}: missing (desk setup)"); continue
        pw = "ok" if keychain_password_ok(u) else ("WRONG" if keychain_get(u) else f"none (desk password {u})")
        print(f"{u}: sharing={'ok' if in_group(u, SCREEN_SHARING_GROUP) else 'NO'} "
              f"session={'yes' if has_session(u) else 'no (desk start ' + u + ')'} password={pw} "
              f"hub={'up' if Hub(a.url).up() else 'down'}")
    app = "/Users/Shared/" + os.path.basename(APP)
    print(f"app: {app} {'ok' if os.access(app, os.R_OK) else 'missing (desk setup → app)'}")


def password(args):
    if len(args) != 1:
        sys.exit("desk password <user>")
    from .macos import check_password, keychain_put
    import getpass
    pw = getpass.getpass(f"{args[0]} のパスワード: ")
    if not check_password(args[0], pw):
        sys.exit("違います")
    keychain_put(args[0], pw)
    print(f"{args[0]}: stored (keychain service claude-desk)")


def unlock(args):
    for a in agents(args or ["claude"]):
        hub, pw = Hub(a.url), keychain_get(a.name)
        if not (pw and hub.up()):
            print(f"{a.name}: needs a stored password and a running hub"); continue
        hub.key("lshift"); time.sleep(1)
        for _ in range(16):
            hub.key("bsp")
        hub.type(pw, delay=0.15)                     # the lock screen drops keys typed faster
        time.sleep(0.5); hub.key("return")
        print(f"{a.name}: password sent")


# Setup Assistant (macOS 26, Japanese), in order: the button's text, where it was in a 1000-px-wide screenshot
# (used to pick among several matches, and as the fallback when OCR finds nothing), and seconds to wait after.
# Text None = click the spot (the Siri checkbox has no text of its own).
SETUP_ASSISTANT = [
    ("今はしない", (721, 497), 4),          # Accessibility
    ("続ける", (727, 497), 4),              # Data & Privacy
    ("あとで設定", (650, 497), 4),          # Apple Account
    ("スキップ", (499, 386), 6),            #   confirm skipping it
    ("続ける", (727, 497), 4),              # Find My
    ("あとで設定", (650, 497), 6),          # Screen Time
    ("あとで設定", (291, 497), 6),          # Apple Intelligence
    (None, (356, 342), 1),                  # Siri: untick "Siri に頼む"
    ("続ける", (727, 497), 6),
    ("Touch IDをあとで設定", (641, 497), 3),
    ("続ける", (499, 347), 6),              #   confirm
    ("続ける", (727, 497), 8),              # Appearance
    ("はじめよう", (499, 571), 8),          # Welcome
]


def firstrun(args):
    from .vc import tap

    def one(a):
        hub = Hub(a.url)
        k = hub.scale()
        if not k:
            print(f"{a.name}: hub not up (desk start {a.name})"); return
        for text, (x, y), wait in SETUP_ASSISTANT:
            spot = (x * k, y * k)
            hit = None
            for _ in range(3 if text else 0):
                hit = tap(hub, text, near=spot)
                if hit:
                    break
                time.sleep(2)
            if not hit:
                hub.click(*spot, retries=15)
            print(f"{a.name}: {text or 'checkbox'} {'(by text)' if hit else '(by position)'}", flush=True)
            time.sleep(wait)
        print(f"{a.name}: Setup Assistant done — check with: bin/vc -u {a.name} shot")
    threads = [threading.Thread(target=one, args=(a,)) for a in agents(args)]
    for t in threads: t.start()
    for t in threads: t.join()


def logout(args):
    if not args:
        sys.exit("desk logout <user> ...")
    for a in agents(args):
        kill(a, "pip"); kill(a, "hub")
        r = subprocess.run(["sudo", "launchctl", "bootout", f"gui/{uid(a.name)}"])
        print(f"{a.name}: {'logged out' if r.returncode == 0 else 'logout failed'}")


def vc(args):
    from .vc import main
    main(args)


def setup(args):
    from .setup_ui import main
    main(args)


COMMANDS = {"start": start, "stop": stop, "status": status, "doctor": doctor, "setup": setup,
            "firstrun": firstrun, "unlock": unlock, "password": password, "logout": logout, "vc": vc}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_supervise"]:
        return supervise(argv[1])
    if not argv or argv[0] not in COMMANDS:
        print(__doc__.strip()); sys.exit(2)
    COMMANDS[argv[0]](argv[1:])
