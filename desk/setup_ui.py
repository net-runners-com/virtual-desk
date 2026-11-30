"""`desk setup`: a checklist in the terminal, passwords once per user, then one sudo run of setup_root.

↑↓ move · Space toggle · a all · n none · Enter run · q quit      (`--all` skips the list)
"""
import curses, getpass, json, locale, os, subprocess, sys

from . import setup_root
from .config import AGENTS, APP, AXD_APP, AXD_BUILD, REMOTE_MANAGEMENT, ROOT, SCREEN_SHARING_GROUP, SHARED
from .macos import check_password, has_session, in_group, keychain_get, keychain_password_ok, keychain_put, ok, run, user_exists

OFF_BY_DEFAULT = {"minimal_undo"}


def collect_state():
    users = {}
    for a in AGENTS:
        e = user_exists(a.name)
        users[a.name] = {"exists": e, "session": e and has_session(a.name),
                         "sharing": e and in_group(a.name, SCREEN_SHARING_GROUP),
                         "pw": e and keychain_password_ok(a.name)}
    return {
        "users": users,
        "vnc_password_on": run("defaults", "read", REMOTE_MANAGEMENT, "VNCLegacyConnectionsEnabled").stdout.strip() == "1",
        "sharing_on": ok("nc", "-z", "-w", "1", "127.0.0.1", "5900"),
    }


def checklist_items(st):
    us = st["users"]
    missing = lambda key: [u for u, d in us.items() if d["exists"] and not d[key]]
    tag = lambda names: ("未: " + ", ".join(names)) if names else "済"
    items = [("head", "ユーザー（エージェント用）")]
    for u, d in us.items():
        note = ("作成済み・" + ("セッションあり" if d["session"] else "未ログイン")) if d["exists"] else "未作成 → 作る"
        items.append((f"user:{u}", f"{u:<8} {note}"))
    items.append(("head", "権限・設定"))
    rows = [
        ("shared", f"共有フォルダ {SHARED}（common と各自の箱）", "済" if os.path.isdir(f"{SHARED}/common") else "未"),
        ("sharing_on", "画面共有をオン", "済" if st["sharing_on"] else "未"),
        ("sharing_access", "画面共有の「アクセスを許可」に追加", tag(missing("sharing"))),
        ("vnc_off", "VNC パスワード方式をオフ（あなたの画面を守る）", "今オン" if st["vnc_password_on"] else "済"),
        ("axd", "アクセシビリティ補助 axd（UI を ID・役割・名前で押すため。許可は各ユーザー 1 回: flows/grant_accessibility.py）",
         "入っている" if os.path.isdir(AXD_APP) else "未"),
        ("agents", "ログイン時エージェントを止めて無効化（G HUB・各種アップデータ・リモートデスクトップ）", ""),
        ("quit_apps", "不要なアプリを終了（Finder・CollectiveOS 以外）", ""),
        ("quiet", "スクリーンセーバー・ウィンドウ復元・Siri をオフ", ""),
        ("no_lock", "画面ロックをオフ（放置で固まらない）", ""),
        ("minimal", "最小構成: 実行に要らない macOS サービスを全部止めて無効化（Spotlight・Siri・ウィジェット・iCloud 系など）", ""),
        ("minimal_undo", "最小構成を元に戻す", ""),
        ("keychain", "パスワードをキーチェーンに保存（desk が使う）", tag(missing("pw"))),
        ("app", f"アプリを /Users/Shared に置く（{os.path.basename(APP)} の最新ビルド）", "ビルドあり" if os.path.isdir(APP) else "ビルドなし"),
    ]
    known = set(setup_root.MACHINE_STEPS) | set(setup_root.USER_STEPS) | {"keychain"}
    assert {k for k, _, _ in rows} == known, "checklist and setup_root steps differ"
    return items + [(k, f"{label}  [{s}]" if s else label) for k, label, s in rows]


def checklist(stdscr, items):
    curses.curs_set(0)
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_YELLOW, -1)
    keys = [k for k, _ in items if k != "head"]
    on = set(keys) - OFF_BY_DEFAULT
    rows = [i for i, (k, _) in enumerate(items) if k != "head"]
    pos = 0
    while True:
        stdscr.erase()
        stdscr.addstr(0, 0, "claude-desk setup   ↑↓ 移動  Space 切替  a 全部  n なし  Enter 実行  q やめる", curses.A_BOLD)
        y = 2
        for i, (k, label) in enumerate(items):
            if k == "head":
                y += 1 if i else 0
                stdscr.addstr(y, 1, label, curses.color_pair(1) | curses.A_BOLD)
            else:
                try:
                    stdscr.addstr(y, 2, f"{'[x]' if k in on else '[ ]'} {label}"[: max(10, curses.COLS - 4)],
                                  curses.A_REVERSE if i == rows[pos] else 0)
                except curses.error:
                    pass
            y += 1
        stdscr.refresh()
        c = stdscr.getch()
        if c in (curses.KEY_UP, ord("k")): pos = (pos - 1) % len(rows)
        elif c in (curses.KEY_DOWN, ord("j")): pos = (pos + 1) % len(rows)
        elif c == ord(" "): on ^= {items[rows[pos]][0]}
        elif c == ord("a"): on = set(keys)
        elif c == ord("n"): on = set()
        elif c in (10, 13, curses.KEY_ENTER): return on
        elif c in (ord("q"), 27): return None


def ask_password(u, new):
    for _ in range(3):
        pw = getpass.getpass(f"  {u} のパスワード{'（新しく決める）' if new else ''}: ")
        if not pw:
            print("    空はだめです")
        elif new:
            if getpass.getpass(f"  {u} のパスワード（確認）: ") == pw:
                return pw
            print("    一致しません")
        elif check_password(u, pw):
            return pw
        else:
            print("    違います")
    sys.exit(f"{u}: パスワードを確認できませんでした")


def main(argv):
    locale.setlocale(locale.LC_ALL, "")
    st = collect_state()
    items = checklist_items(st)
    if "--all" in argv:
        chosen = {k for k, _ in items if k != "head"} - OFF_BY_DEFAULT
    elif not sys.stdin.isatty():
        sys.exit("desk setup は端末で実行してください（全部やるなら desk setup --all）")
    else:
        chosen = curses.wrapper(checklist, items)
        if chosen is None:
            print("やめました"); return
    users = [k.split(":", 1)[1] for k in chosen if k.startswith("user:")]
    steps = sorted(k for k in chosen if not k.startswith("user:"))
    if not users:
        sys.exit("ユーザーが選ばれていません")

    print("パスワード（表示されません。1 人 1 回）")
    create, to_store, known = {}, {}, {}
    for u in users:
        if not st["users"][u]["exists"]:
            create[u] = to_store[u] = known[u] = ask_password(u, new=True)
        elif st["users"][u]["pw"]:
            known[u] = keychain_get(u)
        elif "keychain" in steps or "no_lock" in steps:
            to_store[u] = known[u] = ask_password(u, new=False)

    if "axd" in steps:
        subprocess.run([os.path.join(ROOT, "ax", "build.sh")], check=True, stdout=subprocess.DEVNULL)
    plan = {"axd": AXD_BUILD, "owner": getpass.getuser(), "users": users, "create": create, "steps": steps,
            "passwords": known if "no_lock" in steps else {}, "app": APP if os.path.isdir(APP) else None}
    print("管理者の権限で実行します（あなたのパスワードを聞かれます）")
    r = subprocess.run(["sudo", sys.executable, "-m", "desk.setup_root"], input=json.dumps(plan), text=True, cwd=ROOT)
    if r.returncode:
        sys.exit("途中で止まりました（上のエラーを見てください）。直したらもう一度 desk setup")
    if "keychain" in steps:
        for u, pw in to_store.items():
            keychain_put(u, pw)
            print(f"  {u}: キーチェーンに保存")

    from .cli import doctor
    print(); doctor([])
    no_session = [u for u in users if not has_session(u)]
    if no_session:
        print(f"\n次: desk start {' '.join(no_session)} でログインさせ（VNC で入るとセッションができる）、"
              f"desk firstrun {' '.join(no_session)} で初期設定を済ませてから、desk setup をもう一度。")
    print("\nコマンドではできないもの: macOS のプライバシー権限（通知・ファイル・カメラ・マイク・画面収録・アクセシビリティ等）は"
          "\nMDM の構成プロファイルでしか事前に与えられない。エージェント側で出たダイアログは VNC か PiP で許可する。"
          "\n再起動するとエージェントのセッションは消える（desk start でまた入れる）。")
