#!/usr/bin/env python3
"""Root half of `desk setup`. Reads a JSON plan on stdin (from wizard.py) and applies the chosen steps.

Plan: {"owner": str, "users": [agent users], "create": {user: password}, "steps": [step keys], "app": path|null}
Passwords only arrive on stdin and only go to sysadminctl's own prompt (through a pty), never into argv or logs.
"""
import json, os, pty, select, subprocess, sys, time

SHARED = "/Users/Shared/claude-shared"
GROUP = "claudeshare"
SS_GROUP = "com.apple.access_screensharing"
RM = "/Library/Preferences/com.apple.RemoteManagement"
KEEP_APPS = {"Finder", "CollectiveOS"}
LOGIN_AGENTS = ["com.logi.ghub", "com.google.keystone.agent", "com.google.keystone.xpcservice",
                "com.oracle.java.Java-Updater", "us.zoom.updater", "us.zoom.updater.login.check", "org.chromium.chromoting"]
ACL = ("group:claudeshare allow list,add_file,search,delete,add_subdirectory,delete_child,readattr,writeattr,"
       "readextattr,writeextattr,readsecurity,file_inherit,directory_inherit")


def run(*cmd, check=False):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd)}: {r.stderr.strip() or r.stdout.strip()}")
    return r


def ok(*cmd):
    return run(*cmd).returncode == 0


def exists(u):
    return ok("dscl", ".", "-read", f"/Users/{u}", "UniqueID")


def uid(u):
    return run("id", "-u", u).stdout.strip()


def say(msg):
    print(msg, flush=True)


def answer_prompts(argv, password):
    """Run argv on a pty and type the password at each prompt that asks for one. Returns (status, output)."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp(argv[0], argv)
    out, deadline = b"", time.time() + 60
    answered, status = 0, None
    prompts = lambda b: b.lower().count(b"password") + b.count("パスワード".encode())
    while time.time() < deadline:
        r, _, _ = select.select([fd], [], [], 0.5)
        if r:
            try:
                chunk = os.read(fd, 1024)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
            if prompts(out) > answered:
                answered = prompts(out)
                os.write(fd, password.encode() + b"\n")
        else:
            done, st = os.waitpid(pid, os.WNOHANG)
            if done:
                status = st
                break
    if status is None:
        try:
            _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            status = -1
    return status, out.decode(errors="replace")


def add_user(u, password):
    full = f"Claude {u[6:]}" if u.startswith("claude") and u[6:].isdigit() else u
    status, _ = answer_prompts(["sysadminctl", "-addUser", u, "-fullName", full, "-password", "-", "-home", f"/Users/{u}"], password)
    if not exists(u):
        raise RuntimeError(f"sysadminctl did not create {u} (status {status})")


def as_user(u, *cmd):
    return run("launchctl", "asuser", uid(u), "sudo", "-u", u, *cmd)


def main():
    plan = json.load(sys.stdin)
    owner, users, steps = plan["owner"], plan["users"], set(plan["steps"])

    for u, pw in plan.get("create", {}).items():
        if exists(u):
            say(f"  {u}: already exists")
            continue
        say(f"  {u}: creating standard user")
        add_user(u, pw)
        say(f"  {u}: created (uid {uid(u)})")
    present = [u for u in users if exists(u)]

    if "shared" in steps:
        if not ok("dscl", ".", "-read", f"/Groups/{GROUP}"):
            run("dseditgroup", "-o", "create", "-q", GROUP, check=True)
        for m in present + [owner]:
            if not ok("dseditgroup", "-o", "checkmember", "-m", m, GROUP):
                run("dseditgroup", "-o", "edit", "-a", m, "-t", "user", GROUP, check=True)
        for d in (SHARED, f"{SHARED}/common"):
            os.makedirs(d, exist_ok=True)
            run("chown", f"root:{GROUP}", d, check=True)
            os.chmod(d, 0o2770)
            if "group:claudeshare allow" not in run("ls", "-led", d).stdout:
                run("chmod", "+a", ACL, d, check=True)
        for u in present:
            box = f"{SHARED}/{u}"
            os.makedirs(box, exist_ok=True)
            run("chown", f"{u}:staff", box, check=True)
            os.chmod(box, 0o700)
            run("chmod", "-N", box, check=True)   # drop the group ACL inherited from the shared root: owner only
            home = f"/Users/{u}"
            if os.path.isdir(home):              # shortcuts in each home: ~/shared (everyone) and ~/private (own box)
                for name, target in (("shared", f"{SHARED}/common"), ("private", box)):
                    link = f"{home}/{name}"
                    if os.path.islink(link) or not os.path.exists(link):
                        run("ln", "-sfn", target, link, check=True)
                        run("chown", "-h", f"{u}:staff", link, check=True)
        say(f"  shared folder: {SHARED}/common = everyone in {GROUP} ({', '.join(present + [owner])}); "
            f"{SHARED}/<user> = that user only; links ~/shared and ~/private in each home")

    if "sharing_on" in steps:
        if ok("launchctl", "print", "system/com.apple.screensharing"):
            say("  Screen Sharing: already on")
        else:
            run("launchctl", "enable", "system/com.apple.screensharing")
            run("launchctl", "bootstrap", "system", "/System/Library/LaunchDaemons/com.apple.screensharing.plist")
            say("  Screen Sharing: turned on")

    if "sharing_access" in steps:
        if ok("dscl", ".", "-read", f"/Groups/{SS_GROUP}"):
            for u in present:
                if not ok("dseditgroup", "-o", "checkmember", "-m", u, SS_GROUP):
                    run("dseditgroup", "-o", "edit", "-a", u, "-t", "user", SS_GROUP, check=True)
            say(f"  Screen Sharing access: {', '.join(present)}")
        else:
            say("  Screen Sharing access: the setting is 'all users' (no list) — nothing to add")

    if "vnc_off" in steps:
        if run("defaults", "read", RM, "VNCLegacyConnectionsEnabled").stdout.strip() == "1":
            run("defaults", "write", RM, "VNCLegacyConnectionsEnabled", "-bool", "false", check=True)
            run("launchctl", "kickstart", "-k", "system/com.apple.screensharing")
            say("  VNC password access: turned off (Screen Sharing restarted; open connections dropped — run desk start again)")
        else:
            say("  VNC password access: already off")

    for u in present:
        logged_in = ok("launchctl", "print", f"gui/{uid(u)}")
        if "agents" in steps:
            stopped = []
            for a in LOGIN_AGENTS:
                run("launchctl", "disable", f"gui/{uid(u)}/{a}")
                if logged_in and ok("launchctl", "bootout", f"gui/{uid(u)}/{a}"):
                    stopped.append(a)
            say(f"  {u}: login agents disabled{' (stopped ' + ', '.join(stopped) + ')' if stopped else ''}")
        if "quiet" in steps and logged_in:
            as_user(u, "defaults", "write", "com.apple.loginwindow", "TALLogoutSavesState", "-bool", "false")
            as_user(u, "defaults", "-currentHost", "write", "com.apple.screensaver", "idleTime", "-int", "0")
            as_user(u, "defaults", "write", "com.apple.assistant.support", "Assistant Enabled", "-bool", "false")
            say(f"  {u}: screensaver, window restore and Siri off")
        if "quit_apps" in steps and logged_in:
            quit = []
            for line in run("ps", "-U", u, "-o", "pid=,comm=").stdout.splitlines():
                pid, _, path = line.strip().partition(" ")
                if "/Applications/" not in path or ".app/Contents/MacOS/" not in path:
                    continue
                if path.count(".app/") > 1:      # helper inside another app
                    continue
                name = path.split(".app/Contents/MacOS/")[0].rsplit("/", 1)[-1]
                if name not in KEEP_APPS and ok("kill", "-TERM", pid):
                    quit.append(name)
            say(f"  {u}: quit {', '.join(quit) if quit else 'nothing'}")
        if "no_lock" in steps and logged_in:
            pw = plan.get("passwords", {}).get(u)
            if not pw:
                say(f"  {u}: screen lock unchanged (no password known)")
            else:
                answer_prompts(["launchctl", "asuser", uid(u), "sudo", "-u", u, "sysadminctl", "-screenLock", "off", "-password", "-"], pw)
                st = as_user(u, "sysadminctl", "-screenLock", "status")
                say(f"  {u}: screen lock {'off' if 'off' in (st.stdout + st.stderr).lower() else 'NOT confirmed: ' + (st.stdout + st.stderr).strip()[-80:]}")
        if not logged_in and steps & {"quiet", "quit_apps", "no_lock"}:
            say(f"  {u}: not logged in yet — session settings and app cleanup skipped (run desk setup again after the first login)")

    if "app" in steps and plan.get("app"):
        src, dst = plan["app"], "/Users/Shared/" + os.path.basename(plan["app"])
        run("ditto", src, dst, check=True)
        run("chmod", "-R", "a+rX", dst, check=True)
        say(f"  app: {dst} updated from the build")


if __name__ == "__main__":
    if os.geteuid() != 0:
        sys.exit("apply.py must run as root (desk setup runs it through sudo)")
    try:
        main()
    except Exception as e:
        print(f"ERROR: {e}", flush=True)
        sys.exit(1)
