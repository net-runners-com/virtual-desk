"""Everything that names a user, a port, a color or a path lives here."""
import os
from dataclasses import dataclass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYCHAIN_SERVICE = "claude-desk"
CACHE = os.path.expanduser("~/Library/Caches/claude-desk")     # per user: feed.jpg, shot.png, logs, pids
VENV_PY = os.path.join(ROOT, ".venv", "bin", "python")
HUB = os.path.join(ROOT, "hub", "vnchub.py")
PIP_SRC, PIP_BIN = os.path.join(ROOT, "pip", "main.swift"), os.path.join(ROOT, "pip", "pip")

SHARED = "/Users/Shared/claude-shared"        # common/ for everyone in GROUP, <user>/ for that user only
GROUP = "claudeshare"
SCREEN_SHARING_GROUP = "com.apple.access_screensharing"
REMOTE_MANAGEMENT = "/Library/Preferences/com.apple.RemoteManagement"
STATE_DIR = "/Library/Application Support/claude-desk"          # root-owned: what `minimal` disabled, per user
AXD_BUILD = os.path.join(ROOT, "ax", "build", "ClaudeDeskAX.app")
AXD_APP = "/Users/Shared/claude-desk/ClaudeDeskAX.app"           # installed copy every agent session runs
AXD_RUN = "/Users/Shared/claude-desk/run"                        # <user>/axd.sock — dirs made by desk setup (root)
AXD_LABEL = "com.claude-desk.axd"
APP = os.environ.get("DESK_APP", os.path.expanduser(
    "~/orca/projects/CollectiveOS/app/src-tauri/target/release/bundle/macos/CollectiveOS.app"))


@dataclass(frozen=True)
class Agent:
    name: str
    port: int
    color: tuple      # RGB of the cursor and name tag
    slot: int         # PiP position: 0 bottom-right, 1 bottom-left, 2 top-right, 3 top-left

    @property
    def url(self): return f"http://127.0.0.1:{self.port}"

    @property
    def hub(self):
        from .hubclient import Hub
        return Hub(self.url, log=os.path.join(self.run_dir, "hub.log"))

    @property
    def run_dir(self):
        d = os.path.join(CACHE, self.name)
        os.makedirs(d, exist_ok=True)
        return d


AGENTS = [
    Agent("claude", 7790, (217, 119, 87), 0),     # orange
    Agent("claude2", 7791, (106, 155, 204), 1),   # blue
    Agent("claude3", 7792, (120, 140, 93), 2),    # green
    Agent("claude4", 7793, (155, 120, 200), 3),   # purple
]
BY_NAME = {a.name: a for a in AGENTS}


def agents(names):
    """'all' or a list of names → Agents, in order; unknown names raise."""
    if not names or names == ["all"]:
        return list(AGENTS)
    unknown = [n for n in names if n not in BY_NAME]
    if unknown:
        raise SystemExit(f"unknown user: {', '.join(unknown)} (known: {', '.join(BY_NAME)})")
    return [BY_NAME[n] for n in names]
