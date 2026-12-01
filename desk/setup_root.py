"""Root half of `desk setup`: reads a plan (JSON on stdin) and applies the chosen steps.

Run by setup_ui through `sudo python3 -m desk.setup_root`.
Plan: {"owner", "users", "create": {user: password}, "passwords": {user: password}, "steps": [key], "app": path|null}
Passwords arrive on stdin only and go only to sysadminctl's own prompt (through a pty).
"""
import json, os, sys

from .config import AXD_APP, AXD_LABEL, AXD_RUN, GROUP, REMOTE_MANAGEMENT, SCREEN_SHARING_GROUP, SHARED, STATE_DIR
from .macos import answer_prompts, ok, run, uid, user_exists, user_processes

KEEP_APPS = {"Finder", "CollectiveOS"}
LOGIN_AGENTS = ["com.logi.ghub", "com.google.keystone.agent", "com.google.keystone.xpcservice",
                "com.oracle.java.Java-Updater", "us.zoom.updater", "us.zoom.updater.login.check", "org.chromium.chromoting"]
# `minimal` stops and disables every running launchd service of an agent session that is not listed here.
# Kept: what a GUI app needs to start and run (prefs, launch services, keychain, TCC, fonts, pasteboard, input,
# network, notifications API, plugins), the window/Dock/menu bar, and Screen Sharing.
ESSENTIAL = {
    "com.apple.cfprefsd.xpc.agent", "com.apple.distnoted.xpc.agent", "com.apple.lsd", "com.apple.pboard",
    "com.apple.pluginkit.pkd", "com.apple.secd", "com.apple.secinitd", "com.apple.trustd.agent", "com.apple.tccd",
    "com.apple.ctkd", "com.apple.CryptoTokenKit.ahp.agent", "com.apple.CoreAuthentication.agent",
    "com.apple.coreservices.uiagent", "com.apple.coreservices.sharedfilelistd", "com.apple.iconservices.iconservicesagent",
    "com.apple.FontWorker", "com.apple.nsurlsessiond", "com.apple.networkserviceproxy", "com.apple.containermanagerd",
    "com.apple.imklaunchagent", "com.apple.TextInputMenuAgent", "com.apple.TextInputSwitcher",
    "com.apple.UserEventAgent-Aqua", "com.apple.universalaccessd", "com.apple.screensharing.agent",
    "com.apple.screensharing.menuextra", "com.apple.SystemUIServer.agent", "com.apple.controlcenter",
    "com.apple.WindowManager.agent", "com.apple.Dock.agent", "com.apple.Finder", "com.apple.talagent",
    "com.apple.audio.AudioComponentRegistrar", "com.apple.usernoted", "com.apple.usernotificationsd",
    "com.apple.backgroundtaskmanagement.agent", "com.apple.swcd", "com.apple.accountsd", "com.apple.FileProvider",
    "com.apple.ReportCrash", AXD_LABEL,
}
SHARED_ACL = (f"group:{GROUP} allow list,add_file,search,delete,add_subdirectory,delete_child,readattr,writeattr,"
              "readextattr,writeextattr,readsecurity,file_inherit,directory_inherit")


def say(msg): print(msg, flush=True)
def as_user(u, *cmd): return run("launchctl", "asuser", uid(u), "sudo", "-u", u, *cmd)
def logged_in(u): return ok("launchctl", "print", f"gui/{uid(u)}")


# ---------------------------------------------------------------- machine-wide steps (once)

def create_users(plan):
    for u, pw in plan.get("create", {}).items():
        if user_exists(u):
            say(f"  {u}: already exists"); continue
        full = f"Claude {u[6:]}" if u.startswith("claude") and u[6:].isdigit() else u
        status, _ = answer_prompts(["sysadminctl", "-addUser", u, "-fullName", full, "-password", "-", "-home", f"/Users/{u}"], pw)
        if not user_exists(u):
            raise RuntimeError(f"sysadminctl did not create {u} (status {status})")
        say(f"  {u}: created (uid {uid(u)})")


def shared(plan, users):
    if not ok("dscl", ".", "-read", f"/Groups/{GROUP}"):
        run("dseditgroup", "-o", "create", "-q", GROUP, check=True)
    members = users + [plan["owner"]]
    for m in members:
        if not ok("dseditgroup", "-o", "checkmember", "-m", m, GROUP):
            run("dseditgroup", "-o", "edit", "-a", m, "-t", "user", GROUP, check=True)
    for d in (SHARED, f"{SHARED}/common"):
        os.makedirs(d, exist_ok=True)
        run("chown", f"root:{GROUP}", d, check=True)
        os.chmod(d, 0o2770)
        if f"group:{GROUP} allow" not in run("ls", "-led", d).stdout:
            run("chmod", "+a", SHARED_ACL, d, check=True)
    for u in users:
        box = f"{SHARED}/{u}"
        os.makedirs(box, exist_ok=True)
        run("chown", f"{u}:staff", box, check=True)
        os.chmod(box, 0o700)
        run("chmod", "-N", box, check=True)          # drop the group ACL inherited from the shared root: owner only
        if os.path.isdir(f"/Users/{u}"):             # ~/shared (everyone) and ~/private (own box)
            for name, target in (("shared", f"{SHARED}/common"), ("private", box)):
                link = f"/Users/{u}/{name}"
                if os.path.islink(link) or not os.path.exists(link):
                    run("ln", "-sfn", target, link, check=True)
                    run("chown", "-h", f"{u}:staff", link, check=True)
    say(f"  shared: {SHARED}/common = {', '.join(members)}; {SHARED}/<user> = that user only; ~/shared and ~/private links")


def sharing_on(plan, users):
    if ok("launchctl", "print", "system/com.apple.screensharing"):
        say("  Screen Sharing: already on"); return
    run("launchctl", "enable", "system/com.apple.screensharing")
    run("launchctl", "bootstrap", "system", "/System/Library/LaunchDaemons/com.apple.screensharing.plist")
    say("  Screen Sharing: turned on")


def sharing_access(plan, users):
    if not ok("dscl", ".", "-read", f"/Groups/{SCREEN_SHARING_GROUP}"):
        say("  Screen Sharing access: set to all users (no list) — nothing to add"); return
    for u in users:
        if not ok("dseditgroup", "-o", "checkmember", "-m", u, SCREEN_SHARING_GROUP):
            run("dseditgroup", "-o", "edit", "-a", u, "-t", "user", SCREEN_SHARING_GROUP, check=True)
    say(f"  Screen Sharing access: {', '.join(users)}")


def vnc_off(plan, users):
    if run("defaults", "read", REMOTE_MANAGEMENT, "VNCLegacyConnectionsEnabled").stdout.strip() != "1":
        say("  VNC password access: already off"); return
    run("defaults", "write", REMOTE_MANAGEMENT, "VNCLegacyConnectionsEnabled", "-bool", "false", check=True)
    run("launchctl", "kickstart", "-k", "system/com.apple.screensharing")
    say("  VNC password access: turned off (Screen Sharing restarted; hubs reconnect by themselves)")


def app(plan, users):
    src = plan.get("app")
    if not src:
        say("  app: no build found — skipped"); return
    dst = "/Users/Shared/" + os.path.basename(src)
    run("ditto", src, dst, check=True)
    run("chmod", "-R", "a+rX", dst, check=True)
    say(f"  app: {dst} updated from the build")


# ---------------------------------------------------------------- per-user steps

def agents(plan, u):
    stopped = []
    for a in LOGIN_AGENTS:
        run("launchctl", "disable", f"gui/{uid(u)}/{a}")
        if logged_in(u) and ok("launchctl", "bootout", f"gui/{uid(u)}/{a}"):
            stopped.append(a)
    say(f"  {u}: login agents disabled" + (f" (stopped {', '.join(stopped)})" if stopped else ""))


def quiet(plan, u):
    as_user(u, "defaults", "write", "com.apple.loginwindow", "TALLogoutSavesState", "-bool", "false")
    as_user(u, "defaults", "-currentHost", "write", "com.apple.screensaver", "idleTime", "-int", "0")
    as_user(u, "defaults", "write", "com.apple.assistant.support", "Assistant Enabled", "-bool", "false")
    say(f"  {u}: screensaver, window restore and Siri off")


def quit_apps(plan, u):
    quit = []
    for pid, _, path in user_processes(u):
        if "/Applications/" not in path or ".app/Contents/MacOS/" not in path or path.count(".app/") > 1:
            continue                                  # not an app, or a helper inside one
        name = path.split(".app/Contents/MacOS/")[0].rsplit("/", 1)[-1]
        if name not in KEEP_APPS and ok("kill", "-TERM", pid):
            quit.append(name)
    say(f"  {u}: quit {', '.join(quit) or 'nothing'}")


def no_lock(plan, u):
    pw = plan.get("passwords", {}).get(u)
    if not pw:
        say(f"  {u}: screen lock unchanged (no password known)"); return
    answer_prompts(["launchctl", "asuser", uid(u), "sudo", "-u", u, "sysadminctl", "-screenLock", "off", "-password", "-"], pw)
    st = as_user(u, "sysadminctl", "-screenLock", "status")
    text = (st.stdout + st.stderr).strip()
    say(f"  {u}: screen lock " + ("off" if "off" in text.lower() else f"NOT confirmed: {text[-80:]}"))


def minimal(plan, u):
    os.makedirs(STATE_DIR, exist_ok=True)
    record = f"{STATE_DIR}/disabled-{u}.txt"
    before = set(open(record).read().split()) if os.path.exists(record) else set()
    running = set()
    for line in run("launchctl", "print", f"gui/{uid(u)}").stdout.splitlines():
        parts = line.split()                          # services block rows: "<pid> <status> <label>"
        if len(parts) == 3 and parts[0].isdigit() and parts[0] != "0" and "." in parts[2]:
            running.add(parts[2])
    cut = sorted(l for l in running
                 if l not in ESSENTIAL and not l.startswith(("application.", "com.apple.xpc.launchd.oneshot")))
    for label in cut:
        run("launchctl", "disable", f"gui/{uid(u)}/{label}")
        run("launchctl", "bootout", f"gui/{uid(u)}/{label}")
    open(record, "w").write("\n".join(sorted(before | set(cut))) + "\n")
    for pid, _, path in user_processes(u):            # widgets and extensions: their hosts are gone
        if any(k in path for k in ("Widget", ".appex/", "Wallpaper")):
            run("kill", "-TERM", pid)
    procs = user_processes(u)
    say(f"  {u}: minimal — disabled {len(cut)} services; now {len(procs)} processes, "
        f"{sum(r for _, r, _ in procs) // 1024} MB (list: {record})")


_axd_copied = []


def axd_plist(u, owner_uid, user_uid):
    """LaunchAgent for axd in u's session. No secret in it: axd serves only the uids in --allow (owner, u),
    checked per connection by the kernel's peer credentials."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{AXD_LABEL}</string>
  <key>ProgramArguments</key><array>
    <string>{AXD_APP}/Contents/MacOS/axd</string>
    <string>--socket</string><string>{AXD_RUN}/{u}/axd.sock</string>
    <string>--allow</string><string>{owner_uid},{user_uid}</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>LimitLoadToSessionType</key><string>Aqua</string>
  <key>StandardOutPath</key><string>/tmp/axd-{u}.log</string>
  <key>StandardErrorPath</key><string>/tmp/axd-{u}.log</string>
</dict></plist>
"""


def axd(plan, u):
    """The accessibility helper: one copy in /Users/Shared/claude-desk, a LaunchAgent per user (starts at login,
    kept alive), and a socket directory per user that only that user can write to."""
    if not _axd_copied:
        if not plan.get("axd"):
            raise RuntimeError("axd is not built (ax/build.sh)")
        os.makedirs(os.path.dirname(AXD_APP), exist_ok=True)
        run("rm", "-rf", AXD_APP)
        run("ditto", plan["axd"], AXD_APP, check=True)
        run("chown", "-R", "root:wheel", AXD_APP, check=True)
        run("chmod", "-R", "a+rX,go-w", AXD_APP, check=True)
        os.makedirs(AXD_RUN, exist_ok=True)            # /Users/Shared/claude-desk/run: root's, nobody renames it
        run("chown", "root:wheel", os.path.dirname(AXD_APP), AXD_RUN, check=True)
        os.chmod(os.path.dirname(AXD_APP), 0o755); os.chmod(AXD_RUN, 0o755)
        _axd_copied.append(True)
    box = f"{AXD_RUN}/{u}"                              # only u creates its socket here; everyone may connect
    os.makedirs(box, exist_ok=True)
    run("chown", f"{u}:staff", box, check=True)
    os.chmod(box, 0o755)
    run("chmod", "-N", box)
    agents_dir = f"/Users/{u}/Library/LaunchAgents"
    os.makedirs(agents_dir, exist_ok=True)
    run("chown", f"{u}:staff", f"/Users/{u}/Library", agents_dir)
    plist = f"{agents_dir}/{AXD_LABEL}.plist"
    open(plist, "w").write(axd_plist(u, uid(plan["owner"]), uid(u)))
    run("chown", "root:wheel", plist, check=True)      # u cannot change who axd serves
    os.chmod(plist, 0o644)
    old = f"{SHARED}/common/.axd-{u}.json"              # the token file of the old design (readable by all agents)
    if os.path.exists(old):
        os.remove(old)
    if logged_in(u):
        run("launchctl", "bootout", f"gui/{uid(u)}/{AXD_LABEL}")
        run("launchctl", "enable", f"gui/{uid(u)}/{AXD_LABEL}")
        r = run("launchctl", "bootstrap", f"gui/{uid(u)}", plist)
        say(f"  {u}: axd installed and started" + ("" if r.returncode == 0 else f" (bootstrap: {r.stderr.strip()})"))
    else:
        say(f"  {u}: axd installed (starts at login)")


def minimal_undo(plan, u):
    record = f"{STATE_DIR}/disabled-{u}.txt"
    if not os.path.exists(record):
        say(f"  {u}: nothing to undo"); return
    labels = open(record).read().split()
    for label in labels:
        run("launchctl", "enable", f"gui/{uid(u)}/{label}")
    os.remove(record)
    say(f"  {u}: re-enabled {len(labels)} services (they start again at the next login)")


MACHINE_STEPS = {"shared": shared, "sharing_on": sharing_on, "sharing_access": sharing_access, "vnc_off": vnc_off, "app": app}
USER_STEPS = {"axd": axd, "agents": agents, "quit_apps": quit_apps, "quiet": quiet, "no_lock": no_lock,
              "minimal": minimal, "minimal_undo": minimal_undo}
NEEDS_SESSION = {"quit_apps", "quiet", "no_lock", "minimal"}


def main():
    plan = json.load(sys.stdin)
    steps = set(plan["steps"])
    create_users(plan)
    users = [u for u in plan["users"] if user_exists(u)]
    for key, fn in MACHINE_STEPS.items():
        if key in steps:
            fn(plan, users)
    for u in users:
        session = logged_in(u)
        for key, fn in USER_STEPS.items():
            if key in steps and (session or key not in NEEDS_SESSION):
                fn(plan, u)
        if not session and steps & NEEDS_SESSION:
            say(f"  {u}: no session yet — session steps skipped (desk start {u} logs it in; then run desk setup again)")


if __name__ == "__main__":
    if os.geteuid() != 0:
        sys.exit("run through desk setup (needs root)")
    try:
        main()
    except Exception as e:
        print(f"ERROR: {e}", flush=True)
        sys.exit(1)
