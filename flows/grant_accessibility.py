"""Give axd (ClaudeDeskAX) Accessibility in an agent session — once per user (and again after axd is rebuilt).

The flow opens the right pane; turning the switch on asks for an ADMINISTRATOR name and password, which only
the owner should type: do it in the PiP when the flow says so. The flow then waits until axd reports trusted.
    desk run flows/grant_accessibility.py claude2"""


def run(s):
    if s.ax.ready():
        s.log("axd is already trusted"); return
    if not s.ax.health():
        s.log("axd is not running — install it with desk setup (axd), then run this again")
        raise SystemExit(1)
    # axd asked for access when it started: its dialog offers to open System Settings
    try:
        s.tap_any("システム設定を開く", "Open System Settings", timeout=8)
    except Exception:
        s.key("super-space"); s.sleep(1); s.type("アクセシビリティ"); s.sleep(1.5); s.key("enter")
    s.wait("アクセシビリティ", timeout=30)
    s.shot("accessibility-pane")
    s.log(">>> PiP で ClaudeDeskAX のスイッチをオンにして、管理者の名前とパスワードを入れてください（10 分待ちます）")
    s.until(s.ax.ready, "axd trusted", timeout=600, every=3)
    s.key("super-q")                                     # close System Settings
