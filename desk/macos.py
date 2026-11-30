"""Small wrappers around macOS commands. Passwords never go into argv."""
import os, pty, select, subprocess, time

from .config import KEYCHAIN_SERVICE


def run(*cmd, input=None, check=False):
    r = subprocess.run(cmd, capture_output=True, text=True, input=input)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd)}: {(r.stderr or r.stdout).strip()}")
    return r


def ok(*cmd):
    return run(*cmd).returncode == 0


# --- users ---
def user_exists(u): return ok("dscl", ".", "-read", f"/Users/{u}", "UniqueID")
def uid(u): return run("id", "-u", u).stdout.strip()
def in_group(u, group): return ok("dseditgroup", "-o", "checkmember", "-m", u, group)
def check_password(u, pw): return ok("dscl", ".", "-authonly", u, pw)


def has_session(u):
    """A GUI session exists when the user has their own loginwindow."""
    return any(line.split()[0] == u and "loginwindow" in line
               for line in run("ps", "-axo", "user=,comm=").stdout.splitlines() if line.strip())


def user_processes(u):
    """[(pid, rss_kb, path)] of a user's processes."""
    out = []
    for line in run("ps", "-U", u, "-o", "pid=,rss=,comm=").stdout.splitlines():
        pid, rss, path = line.split(None, 2)
        out.append((pid, int(rss), path))
    return out


# --- keychain (the owner's login keychain, service claude-desk, account = user) ---
def keychain_get(u):
    r = run("security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", u, "-w")
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def keychain_put(u, pw):
    q = pw.replace("\\", "\\\\").replace('"', '\\"')     # security -i reads the command from stdin, not argv
    r = run("security", "-i", input=f'add-generic-password -U -s {KEYCHAIN_SERVICE} -a {u} -w "{q}"\n')
    if r.returncode or keychain_get(u) != pw:
        raise RuntimeError(f"{u}: could not store the password in the keychain {r.stderr.strip()}")


def keychain_password_ok(u):
    pw = keychain_get(u)
    return bool(pw) and check_password(u, pw)


# --- prompts ---
def answer_prompts(argv, password, timeout=60):
    """Run argv on a pty and type the password at every prompt that asks for one. Returns (status, output)."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp(argv[0], argv)
    prompts = lambda b: b.lower().count(b"password") + b.count("パスワード".encode())
    out, answered, status, deadline = b"", 0, None, time.time() + timeout
    while time.time() < deadline:
        if select.select([fd], [], [], 0.5)[0]:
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
            status = os.waitpid(pid, 0)[1]
        except ChildProcessError:
            status = -1
    return status, out.decode(errors="replace")
