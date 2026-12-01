"""Check, in a real session, the two things the fake server cannot: that wheel scrolling moves a page and that
Japanese typed as Unicode keysyms arrives. Uses TextEdit; leaves nothing behind (closes without saving).
    desk run flows/check_input.py claude2
Needs axd running (to open TextEdit and for the paste check); Accessibility is not needed."""
from PIL import Image, ImageChops

NEEDS = {"axd-running"}
JA = "日本語の入力テスト"


def changed(a, b):
    """Share of pixels that differ between two screenshots."""
    d = ImageChops.difference(Image.open(a).convert("L"), Image.open(b).convert("L")).point(lambda v: 255 if v > 24 else 0)
    return sum(d.histogram()[255:]) / (d.width * d.height)


def run(s):
    r = s.ax.get("/open", app="com.apple.TextEdit")
    if not (r and r.get("opened")):
        raise s.error(f"could not open TextEdit: {r or s.ax.error}")
    s.sleep(3)
    s.key("super-n")                                    # a new document (or the open panel's 新規書類)
    s.sleep(1.5)
    s.tap_any("新規書類", "New Document", "名称未設定", "Untitled", timeout=10)
    s.sleep(1)

    # Japanese, typed as Unicode keysyms
    s.type(JA + "\n")
    s.sleep(1)
    typed = bool(s.find(JA))
    s.log(f"RESULT type (Unicode keysyms): {'ok' if typed else 'NOT SEEN on screen'}")

    # the same through axd's pasteboard and ⌘V
    s.paste("貼り付けの確認\n")
    s.sleep(1)
    pasted = bool(s.find("貼り付けの確認"))
    s.log(f"RESULT paste (axd pasteboard): {'ok' if pasted else 'NOT SEEN on screen'}")

    # wheel: fill the page, go to the top, scroll down, compare
    s.type("".join(f"行 {i}\n" for i in range(1, 121)), delay=0.01)
    s.key("super-up")
    s.sleep(1)
    w, h = s.size
    before = s.shot("scroll-before")
    s.scroll(w // 2, h // 2, "down", notches=10)
    s.sleep(1)
    after = s.shot("scroll-after")
    moved = changed(before, after)
    s.log(f"RESULT scroll 10 notches: {moved:.1%} of the screen changed ({'ok' if moved > 0.02 else 'NOT MOVED'})")

    s.key("super-w")                                    # close without saving
    s.tap_any("削除", "保存しない", "Delete", "Don't Save", timeout=10)
    if not (typed and moved > 0.02):
        raise s.error("type or scroll did not work — see the shots in the run's log dir")
