"""A tiny RFB (VNC) server for testing the hub without a macOS session.

  python tests/fake_rfb.py --port 5999 --log events.jsonl [--image screen.png] [--anim 60] [--size 3024x1964]

- Offers security type None, so the hub connects without a real password.
- Serves the framebuffer from --image (or grey), and with --anim N changes a 200x200 square N times a second
  (a stand-in for a spinner or video) so the hub's feed has something to do.
- Writes every client input to --log as JSON lines: {"t", "kind": "pointer", "mask", "x", "y"} /
  {"kind": "key", "down", "keysym"} / {"kind": "cut", "len"}. Used by tests/test_hub.py.
"""
import argparse, json, socket, struct, threading, time

from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5999)
    ap.add_argument("--log", required=True)
    ap.add_argument("--image")
    ap.add_argument("--anim", type=float, default=0)
    ap.add_argument("--size", default="1512x982")
    a = ap.parse_args()
    w, h = map(int, a.size.split("x"))
    img = Image.open(a.image).convert("RGB").resize((w, h)) if a.image else Image.new("RGB", (w, h), (90, 90, 90))
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", a.port))
    srv.listen(4)
    log = open(a.log, "a", buffering=1)
    print(f"fake rfb on 127.0.0.1:{a.port} {w}x{h}", flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=serve, args=(conn, img, a.anim, log), daemon=True).start()


def bgrx(im):
    """Raw pixels in the server's format (32 bpp little-endian, red at shift 16)."""
    r, g, b = im.split()
    return Image.merge("RGBA", (b, g, r, Image.new("L", im.size, 0))).tobytes()


def recvn(c, n):
    buf = b""
    while len(buf) < n:
        chunk = c.recv(n - len(buf))
        if not chunk:
            raise EOFError
        buf += chunk
    return buf


def serve(c, img, anim, log):
    w, h = img.size
    wlock = threading.Lock()
    pending = threading.Event()        # the client asked for an update
    full = [True]
    try:
        c.sendall(b"RFB 003.008\n")
        recvn(c, 12)
        c.sendall(bytes([1, 1]))       # one security type: None
        recvn(c, 1)
        c.sendall(struct.pack("!I", 0))
        recvn(c, 1)                    # ClientInit (shared flag)
        pf = struct.pack("!BBBBHHHBBBxxx", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
        name = b"fake"
        c.sendall(struct.pack("!HH", w, h) + pf + struct.pack("!I", len(name)) + name)

        def updates():
            k = 0
            while True:
                pending.wait()
                if anim and not full[0]:
                    time.sleep(1 / anim)
                elif not full[0]:
                    time.sleep(0.5)
                    continue
                pending.clear()
                if full[0]:
                    rects = [(0, 0, w, h, bgrx(img))]
                    full[0] = False
                else:
                    k += 1
                    sq = Image.new("RGB", (200, 200), ((k * 37) % 255, (k * 11) % 255, 120))
                    rects = [(100, 300, 200, 200, bgrx(sq))]
                data = struct.pack("!BxH", 0, len(rects))
                for x, y, rw, rh, px in rects:
                    data += struct.pack("!HHHHi", x, y, rw, rh, 0) + px
                with wlock:
                    c.sendall(data)

        threading.Thread(target=updates, daemon=True).start()
        while True:
            t = recvn(c, 1)[0]
            if t == 0:
                recvn(c, 19)
            elif t == 2:
                n = struct.unpack("!xH", recvn(c, 3))[0]
                recvn(c, 4 * n)
            elif t == 3:
                inc, = struct.unpack("!B", recvn(c, 1))
                recvn(c, 8)
                if not inc:
                    full[0] = True
                pending.set()
            elif t == 4:
                down, keysym = struct.unpack("!BxxI", recvn(c, 7))
                log.write(json.dumps({"t": time.time(), "kind": "key", "down": down, "keysym": keysym}) + "\n")
            elif t == 5:
                mask, x, y = struct.unpack("!BHH", recvn(c, 5))
                log.write(json.dumps({"t": time.time(), "kind": "pointer", "mask": mask, "x": x, "y": y}) + "\n")
            elif t == 6:
                n = struct.unpack("!xxxI", recvn(c, 7))[0]
                recvn(c, n)
                log.write(json.dumps({"t": time.time(), "kind": "cut", "len": n}) + "\n")
            else:
                raise ValueError(f"unknown client message {t}")
    except (EOFError, OSError):
        pass
    finally:
        c.close()


if __name__ == "__main__":
    main()
