"""How much memory starting sessions will take, decided before starting them.

A new session costs what that user's session measured last time (desk records it whenever it sees the session),
or DEFAULT_SESSION_MB the first time. A session that already exists only adds the hub and the PiP.
"""
import os, re

from .config import Agent
from .macos import has_session, run, user_processes

DEFAULT_SESSION_MB = 3000    # a fresh macOS session, measured 2.2–3.4 GB on 2026-11-30 (macOS 26, no slimming)
HUB_PIP_MB = 200             # hub 126 MB + PiP 46 MB + supervisor, measured
MIN_LEFT_MB = 2000           # refuse below this much available memory after starting
MAX_SWAP_USED = 0.8          # refuse when swap is fuller than this already


def system():
    """{'total', 'available', 'swap_used', 'swap_total'} in MB. available = free + inactive + speculative + purgeable."""
    vm = run("vm_stat").stdout
    page = int(re.search(r"page size of (\d+)", vm).group(1))
    pages = lambda name: int(re.search(rf"{name}:\s+(\d+)", vm).group(1))
    available = sum(pages(n) for n in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable")) * page
    swap = run("sysctl", "-n", "vm.swapusage").stdout          # "total = 18432.00M  used = 16722.06M  free = …"
    sw = lambda k: float(re.search(rf"{k} = ([\d.]+)M", swap).group(1))
    return {"total": int(run("sysctl", "-n", "hw.memsize").stdout) // 2**20, "available": available // 2**20,
            "swap_used": sw("used"), "swap_total": sw("total")}


def session_mb(a: Agent):
    """Resident memory of the user's session now (MB), or None without a session."""
    if not has_session(a.name):
        return None
    return sum(rss for _, rss, _ in user_processes(a.name)) // 1024


def record(a: Agent):
    """Remember the session's size for the next estimate."""
    mb = session_mb(a)
    if mb:
        open(os.path.join(a.run_dir, "session.mb"), "w").write(str(mb))
    return mb


def expected_session_mb(a: Agent):
    try:
        return int(open(os.path.join(a.run_dir, "session.mb")).read())
    except (OSError, ValueError):
        return DEFAULT_SESSION_MB


def plan(targets, running_hub):
    """[(agent, cost_mb, why)] for starting `targets`; running_hub(agent) says whether its hub already runs."""
    rows = []
    for a in targets:
        if has_session(a.name):
            record(a)
            cost, why = (0, "already running") if running_hub(a) else (HUB_PIP_MB, "session exists; hub + PiP")
        else:
            est = expected_session_mb(a)
            cost = est + HUB_PIP_MB
            why = f"new session ~{est} MB ({'measured before' if est != DEFAULT_SESSION_MB else 'default'}) + hub/PiP"
        rows.append((a, cost, why))
    return rows


def check(targets, running_hub, force=False):
    """Print the estimate; return False (and say why) when starting would push the machine into heavy swapping."""
    s = system()
    rows = plan(targets, running_hub)
    need = sum(c for _, c, _ in rows)
    left = s["available"] - need
    print(f"memory: {s['total']} MB total, {s['available']} MB available now, swap {s['swap_used']:.0f}/{s['swap_total']:.0f} MB")
    for a, cost, why in rows:
        print(f"  {a.name:<8} +{cost:>5} MB  {why}")
    print(f"  after start: ~{left} MB available (estimate)")
    problems = []
    if left < MIN_LEFT_MB:
        problems.append(f"less than {MIN_LEFT_MB} MB would be left")
    new_sessions = any(cost > HUB_PIP_MB for _, cost, _ in rows)
    if new_sessions and s["swap_total"] and s["swap_used"] / s["swap_total"] > MAX_SWAP_USED:
        problems.append(f"swap is already {s['swap_used'] / s['swap_total']:.0%} full")
    if not problems:
        return True
    print("WARNING: " + "; ".join(problems) + ". Other apps (your browser) will hang.")
    print("  start fewer users, slim the sessions (desk setup → 最小構成), or log some out:"
          " sudo launchctl bootout gui/<uid>")
    if force:
        print("  --force: starting anyway")
        return True
    print("  not started (add --force to start anyway)")
    return False
