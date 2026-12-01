"""Client for axd, the accessibility helper running inside an agent's session (ax/main.swift).

axd listens on a Unix socket, /Users/Shared/claude-desk/run/<user>/axd.sock, and serves only the uids it was
installed with (the owner and that user) — the kernel tells it who is asking (LOCAL_PEERCRED). This client checks
the other way round: the process behind the socket must run as <user>, so no other agent can stand in for it.
No token or secret is involved.

Selectors: id (AXIdentifier, or the HTML id in Chromium/CEF content), role (AXButton, AXTextField, …),
text (title / label — e.g. aria-label — / value / help; contains, or equal with exact=1), app (name or bundle id).
"""
import http.client, json, os, pwd, socket, struct, urllib.parse

from .config import AXD_RUN


class AXDError(Exception):
    pass


def sock_path(user):
    return os.path.join(AXD_RUN, user, "axd.sock")


def peer_uid(s):
    """uid of the process at the other end of a connected Unix socket (macOS LOCAL_PEERCRED → struct xucred)."""
    raw = s.getsockopt(0, 0x001, 76)                  # SOL_LOCAL, LOCAL_PEERCRED, sizeof(struct xucred)
    version, uid = struct.unpack_from("=II", raw)
    if version != 0:
        raise AXDError("unexpected xucred version")
    return uid


class _Conn(http.client.HTTPConnection):
    def __init__(self, path, want_uid, timeout):
        super().__init__("axd", timeout=timeout)
        self.path, self.want_uid = path, want_uid

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self.path)
        got = peer_uid(s)
        if got != self.want_uid:
            s.close()
            raise AXDError(f"{self.path} is served by uid {got}, not {self.want_uid} — not the real axd; ignoring it")
        self.sock = s


class AX:
    def __init__(self, user, path=None, uid=None):
        self.user = user
        self.path = path or sock_path(user)
        self.uid = uid if uid is not None else pwd.getpwnam(user).pw_uid
        self.error = None            # why the last call got no answer

    def get(self, path, timeout=30, **q):
        """JSON answer (with "_status" on an HTTP error), or None when axd cannot be reached (see .error)."""
        q = {k: v for k, v in q.items() if v is not None}
        if not os.path.exists(self.path):
            self.error = f"axd is not running in {self.user}'s session (no {self.path}; desk setup → axd)"
            return None
        conn = _Conn(self.path, self.uid, timeout)
        try:
            conn.request("GET", f"{path}?{urllib.parse.urlencode(q)}")
            r = conn.getresponse()
            body = json.loads(r.read() or b"{}")
            self.error = None
            return body if r.status == 200 else {"_status": r.status, **body}
        except AXDError as e:
            self.error = str(e)
            return None
        except (OSError, ValueError, http.client.HTTPException) as e:
            self.error = f"axd of {self.user} did not answer: {e}"
            return None
        finally:
            conn.close()

    def health(self):
        h = self.get("/health", timeout=3)
        return h if h and "_status" not in h else None

    def ready(self):
        h = self.health()
        return bool(h and h.get("trusted"))

    def state(self):
        """'trusted' / 'not trusted' / 'refused: …' / 'not running: …' — for doctor and error messages."""
        h = self.get("/health", timeout=3)
        if h is None:
            return f"not running ({self.error})"
        if "_status" in h:
            return f"refused ({h.get('error')})"
        return "trusted" if h.get("trusted") else "not trusted"
