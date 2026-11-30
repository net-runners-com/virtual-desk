"""Open each screen of CollectiveOS from the left rail and check it shows something — by aria-label through axd.
Needs axd trusted in the session and CollectiveOS running.     desk run flows/collectiveos_tour.py claude2"""

APP = "CollectiveOS"
RAIL = ["AI と会話", "チャット", "メール", "カレンダー", "社内 SNS", "アプリ", "ブラウザ", "ナレッジ", "ノート", "ソース",
        "ライブラリ", "アイデア", "ワークフロー", "データベース", "オーケストレーション", "スケジュール", "コネクタ",
        "記録", "設定"]                 # aria-labels from app/src/shell/Shell.tsx (RAIL, RAIL_BOTTOM)


def run(s):
    s.ax_wait(role="AXButton", text="チャット", app=APP, timeout=60)
    for label in RAIL:
        hits = s.ax_find(role="AXButton", text=label, app=APP, exact=True)
        if not hits:
            s.log(f"no rail button: {label}"); continue
        s.press(role="AXButton", text=label, app=APP, exact=True, then=1.5)
        s.shot(f"screen-{label}")
