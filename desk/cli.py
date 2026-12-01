"""desk — run several macOS agent sessions side by side and watch them in PiPs.

  desk start    [user ...|all] [--no-pip] [--force]
                                            log each user in over VNC (creates the session), start its hub and PiP;
                                            estimates the memory first and refuses when the machine would start swapping
  desk stop     [user ...|all]              stop hubs and PiPs
  desk status                               what is running, memory per session
  desk doctor                               check Screen Sharing, users, sessions, passwords, hubs, the app
  desk setup    [--all]                     checklist: users, shared data, Screen Sharing, slimming … (one sudo)
  desk run      flow.py [user ...]          run a flow (fixed UI steps written as code) — see desk/flow.py, flows/
  desk firstrun [user ...|all]              = desk run flows/setup_assistant.py
  desk unlock   [user ...]                  type the password into a lock screen
  desk password user                        store a user's macOS password in the login keychain
  desk logout   user ...                    stop its hub and end the session (sudo) — frees its memory
  desk vc       [-u user] …                 drive a session (same as bin/vc; see desk/vc.py)
"""
import os, signal, socket, subprocess, sys, time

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
    wait = 2
    while True:
        for pid in run("lsof", "-ti", f"tcp:{a.port}", "-sTCP:LISTEN").stdout.split():
            if "vnchub.py" in run("ps", "-o", "command=", "-p", pid).stdout:
                print(f"stale hub {pid} on port {a.port}, ending it", flush=True)
                os.kill(int(pid), signal.SIGKILL)
        t0 = time.time()
        child = subprocess.Popen([VENV_PY, "-W", "ignore", HUB], env=env)
        code = child.wait()
        # a hub that ran a while lost its session (lock, Setup Assistant): reconnect at once. One that could not
        # start (4: no password, 5: VNC login failed) will not do better in 2 s: back off up to a minute.
        wait = 2 if time.time() - t0 > 60 else min(wait * 2, 60)
        print(f"hub exited ({code}) {time.strftime('%T')}, reconnecting in {wait} s", flush=True)
        time.sleep(wait)


# ---------------------------------------------------------------- commands

def ensure_built(pip=True):
    if not os.path.exists(VENV_PY):
        run(sys.executable, "-m", "venv", os.path.join(ROOT, ".venv"), check=True)
        run(VENV_PY, "-m", "pip", "-q", "install", "-r", os.path.join(ROOT, "hub", "requirements.txt"), check=True)
    ax_bin = os.path.join(ROOT, "ax", "build", "ClaudeDeskAX.app", "Contents", "MacOS", "axd")
    if not os.path.exists(ax_bin) or os.path.getmtime(os.path.join(ROOT, "ax", "main.swift")) > os.path.getmtime(ax_bin):
        run(os.path.join(ROOT, "ax", "build.sh"), check=True)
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
            open(os.path.join(a.run_dir, "hub.log"), "a").write(f"--- desk start {time.strftime('%F %T')}\n")
            spawn(a, "hub", [sys.executable, "-m", "desk", "_supervise", a.name])
        started.append(a)
    for a in started:          # a first login over VNC creates the session and can take more than 30 s
        hub = a.hub
        for _ in range(120):
            if hub.up() or hub.why_down():
                break
            time.sleep(0.5)
        print(f"{a.name}: hub {a.url}" if hub.up() else
              f"{a.name}: hub not up — {hub.why_down() or 'still connecting'} (log {a.run_dir}/hub.log)")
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
        hub = a.hub
        s, mb = hub.stats(), memory.record(a)
        state = ("locked" if s.get("locked") else "up") if s else ("down" + (f" ({hub.why_down()})" if hub.why_down() and pid_of(a, "hub") else ""))
        print(f"{a.name:<8} session {str(mb) + ' MB' if mb else 'none':<9} pip {'on ' if pid_of(a, 'pip') else 'off'} hub {state}")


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
        from .ax import AX
        axd_state = AX(u).state()
        if axd_state == "not trusted":
            axd_state += f" (desk run flows/grant_accessibility.py {u})"
        print(f"{u}: sharing={'ok' if in_group(u, SCREEN_SHARING_GROUP) else 'NO'} axd={axd_state} "
              f"session={'yes' if has_session(u) else 'no (desk start ' + u + ')'} password={pw} "
              f"hub={'up' if a.hub.up() else 'down' + (' (' + a.hub.why_down() + ')' if a.hub.why_down() else '')}")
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
    """The hub types the password (shift, 16 backspaces, keychain password at 0.15 s a key, return) and checks."""
    if not args:
        sys.exit("desk unlock <user> ...")
    bad = False
    for a in agents(args):
        hub = a.hub
        if not hub.up():
            print(f"{a.name}: {hub.error} — desk start {a.name}"); bad = True; continue
        r = hub.unlock()
        print(f"{a.name}: {(r or {}).get('note') or hub.error}")
        bad |= not r
    sys.exit(1 if bad else 0)


def run_cmd(args):
    if not args:
        sys.exit("desk run <flow.py> [user ...]")
    if not args[1:]:
        sys.exit("desk run <flow.py> <user> ...   (name the users: claude is someone's own session)")
    from .flow import run_flow
    sys.exit(0 if run_flow(args[0], args[1:]) else 1)


def firstrun(args):
    run_cmd([os.path.join(ROOT, "flows", "setup_assistant.py")] + (args or ["all"]))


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
            "firstrun": firstrun, "unlock": unlock, "password": password, "logout": logout, "vc": vc, "run": run_cmd}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_supervise"]:
        return supervise(argv[1])
    if not argv or argv[0] not in COMMANDS:
        print(__doc__.strip()); sys.exit(2)
    COMMANDS[argv[0]](argv[1:])
