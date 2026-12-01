"""Open each screen of CollectiveOS from the left rail and check it shows something — by aria-label through axd.
Needs axd trusted in the session and CollectiveOS running.     desk run flows/collectiveos_tour.py claude2"""

APP = "CollectiveOS"
RAIL = ["AI と会話", "チャット", "メール", "カレンダー", "社内 SNS", "アプリ", "ブラウザ", "ナレッジ", "ノート", "ソース",
        "ライブラリ", "アイデア", "ワークフロー", "データベース", "オーケストレーション", "スケジュール", "コネクタ",
        "記録", "設定"]                 # aria-labels from app/src/shell/Shell.tsx (RAIL, RAIL_BOTTOM)
NEEDS = {"axd"}


def web_content_visible(s):
    """CEF builds its web accessibility tree only with --force-renderer-accessibility (or when asked through
    AXManualAccessibility, which axd does). No AXWebArea → axd sees only the window frame."""
    return bool(s.ax_find(role="AXWebArea", app=APP))


def run(s):
    if not s.ax.get("/find", app=APP, role="AXWindow"):
        raise s.error(f"{APP} is not running in {s.agent.name} (desk run flows/collectiveos_open.py {s.agent.name})")
    try:
        s.ax_wait(role="AXButton", text="チャット", app=APP, timeout=60)
    except Exception:
        raise s.error(f"axd cannot see {APP}'s web content (AXWebArea: {web_content_visible(s)}). "
                      "CollectiveOS needs the CEF switch force-renderer-accessibility")
    for label in RAIL:
        hits = s.ax_find(role="AXButton", text=label, app=APP, exact=True)
        if not hits:
            s.log(f"no rail button: {label}"); continue
        s.press(role="AXButton", text=label, app=APP, exact=True, then=1.5)
        s.shot(f"screen-{label}")
