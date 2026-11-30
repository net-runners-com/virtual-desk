#!/usr/bin/env python3
"""`desk setup`: one checklist in the terminal for everything the agent users need, then one sudo run.

↑↓ move · Space toggle · a all · n none · Enter run · q quit      (`--all` skips the list and does everything)
Passwords are asked once per user (hidden), checked, and go only to sysadminctl's prompt and the login keychain.
"""
import curses, getpass, json, locale, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CANDIDATES = ["claude", "claude2", "claude3", "claude4"]
SERVICE = "claude-desk"
APP = os.environ.get("DESK_APP", os.path.expanduser(
    "~/orca/projects/CollectiveOS/app/src-tauri/target/release/bundle/macos/CollectiveOS.app"))


def sh(*cmd, input=None):
    return subprocess.run(cmd, capture_output=True, text=True, input=input)


def exists(u): return sh("dscl", ".", "-read", f"/Users/{u}", "UniqueID").returncode == 0
def session(u): return any(l.split()[0] == u and "loginwindow" in l for l in sh("ps", "-axo", "user=,comm=").stdout.splitlines())
def in_group(u, g): return sh("dseditgroup", "-o", "checkmember", "-m", u, g).returncode == 0
def stored_pw(u):
    r = sh("security", "find-generic-password", "-s", SERVICE, "-a", u, "-w")
    return r.stdout.rstrip("\n") if r.returncode == 0 else None
def pw_ok(u, pw): return sh("dscl", ".", "-authonly", u, pw).returncode == 0


def state():
    s = {u: {"exists": exists(u), "session": False, "sharing": False, "pw": False} for u in CANDIDATES}
    for u, d in s.items():
        if d["exists"]:
            d["session"] = session(u)
            d["sharing"] = in_group(u, "com.apple.access_screensharing")
            pw = stored_pw(u)
            d["pw"] = bool(pw) and pw_ok(u, pw)
    vnc = sh("defaults", "read", "/Library/Preferences/com.apple.RemoteManagement", "VNCLegacyConnectionsEnabled").stdout.strip() == "1"
    sharing_on = sh("nc", "-z", "-w", "1", "127.0.0.1", "5900").returncode == 0
    return s, vnc, sharing_on


def build_items(s, vnc, sharing_on):
    items = [("head", "ユーザー（エージェント用）")]
    for u in CANDIDATES:
        d = s[u]
        note = ("作成済み" + ("・セッションあり" if d["session"] else "・未ログイン")) if d["exists"] else "未作成 → 作る"
        items.append((f"user:{u}", f"{u:<8} {note}"))
    items.append(("head", "権限・設定"))
    missing_sharing = [u for u in CANDIDATES if s[u]["exists"] and not s[u]["sharing"]]
    rows = [
        ("shared", "共有フォルダ /Users/Shared/claude-shared（common と各自の箱）", "済" if os.path.isdir("/Users/Shared/claude-shared/common") else "未"),
        ("sharing_on", "画面共有をオン", "済" if sharing_on else "未"),
        ("sharing_access", "画面共有の「アクセスを許可」に追加", "未: " + ", ".join(missing_sharing) if missing_sharing else "済"),
        ("vnc_off", "VNC パスワード方式をオフ（あなたの画面を守る）", "今オン" if vnc else "済"),
        ("agents", "ログイン時エージェントを止めて無効化（G HUB・各種アップデータ・リモートデスクトップ）", ""),
        ("quit_apps", "不要なアプリを終了（Finder・CollectiveOS 以外）", ""),
        ("quiet", "スクリーンセーバー・ウィンドウ復元・Siri をオフ", ""),
        ("no_lock", "画面ロックをオフ（放置で固まらない。各ユーザーとして実行）", ""),
        ("minimal", "最小構成: 実行に要らない macOS サービスを全部止めて無効化（Spotlight・Siri・ウィジェット・iCloud 系など）", ""),
        ("minimal_undo", "最小構成を元に戻す（無効化したサービスを有効に戻す）", ""),
        ("keychain", "パスワードをキーチェーンに保存（desk が使う）", "未: " + ", ".join(u for u in CANDIDATES if s[u]["exists"] and not s[u]["pw"]) if any(s[u]["exists"] and not s[u]["pw"] for u in CANDIDATES) else "済"),
        ("app", f"アプリを /Users/Shared に置く（{os.path.basename(APP)} の最新ビルド）", "ビルドあり" if os.path.isdir(APP) else "ビルドなし"),
    ]
    items += [(k, f"{label}  [{st}]" if st else label) for k, label, st in rows]
    return items


def checklist(stdscr, items):
    curses.curs_set(0)
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_YELLOW, -1)
    keys = [k for k, _ in items if k != "head"]
    on = set(keys) - {"minimal_undo"}
    pos = 0
    selectable = [i for i, (k, _) in enumerate(items) if k != "head"]
    while True:
        stdscr.erase()
        stdscr.addstr(0, 0, "claude-desk setup   ↑↓ 移動  Space 切替  a 全部  n なし  Enter 実行  q やめる", curses.A_BOLD)
        y = 2
        for i, (k, label) in enumerate(items):
            if k == "head":
                y += 1 if i else 0
                stdscr.addstr(y, 1, label, curses.color_pair(1) | curses.A_BOLD)
            else:
                mark = "[x]" if k in on else "[ ]"
                attr = curses.A_REVERSE if i == selectable[pos] else 0
                try:
                    stdscr.addstr(y, 2, f"{mark} {label}"[: max(10, curses.COLS - 4)], attr)
                except curses.error:
                    pass
            y += 1
        stdscr.refresh()
        c = stdscr.getch()
        if c in (curses.KEY_UP, ord("k")): pos = (pos - 1) % len(selectable)
        elif c in (curses.KEY_DOWN, ord("j")): pos = (pos + 1) % len(selectable)
        elif c == ord(" "):
            k = items[selectable[pos]][0]
            on.symmetric_difference_update({k})
        elif c == ord("a"): on = set(keys)
        elif c == ord("n"): on = set()
        elif c in (10, 13, curses.KEY_ENTER): return on
        elif c in (ord("q"), 27): return None


def ask_password(u, new):
    for _ in range(3):
        pw = getpass.getpass(f"  {u} のパスワード{'（新しく決める）' if new else ''}: ")
        if not pw:
            print("    空はだめです"); continue
        if new:
            if getpass.getpass(f"  {u} のパスワード（確認）: ") != pw:
                print("    一致しません"); continue
            return pw
        if pw_ok(u, pw):
            return pw
        print("    違います")
    sys.exit(f"{u}: パスワードを確認できませんでした")


def store(u, pw):
    q = pw.replace("\\", "\\\\").replace('"', '\\"')
    r = sh("security", "-i", input=f'add-generic-password -U -s {SERVICE} -a {u} -w "{q}"\n')
    if r.returncode or stored_pw(u) != pw:
        sys.exit(f"{u}: キーチェーンに保存できませんでした {r.stderr.strip()}")


def main():
    locale.setlocale(locale.LC_ALL, "")
    s, vnc, sharing_on = state()
    items = build_items(s, vnc, sharing_on)
    if "--all" in sys.argv:
        chosen = {k for k, _ in items if k != "head"} - {"minimal_undo"}
    else:
        if not sys.stdin.isatty():
            sys.exit("desk setup は端末で実行してください（全部やるなら desk setup --all）")
        chosen = curses.wrapper(checklist, items)
        if chosen is None:
            print("やめました"); return
    users = [k.split(":")[1] for k in chosen if k.startswith("user:")]
    steps = [k for k in chosen if not k.startswith("user:")]
    if not users:
        sys.exit("ユーザーが選ばれていません")

    print("パスワード（表示されません。1 人 1 回）")
    create, keep, known = {}, {}, {}
    for u in users:
        if not s[u]["exists"]:
            create[u] = keep[u] = known[u] = ask_password(u, new=True)
        elif s[u]["pw"]:
            known[u] = stored_pw(u)
        elif "keychain" in steps or "no_lock" in steps:
            keep[u] = known[u] = ask_password(u, new=False)

    plan = {"owner": getpass.getuser(), "users": users, "create": create, "steps": steps,
            "passwords": {u: p for u, p in known.items() if "no_lock" in steps},
            "app": APP if os.path.isdir(APP) else None}
    print("管理者の権限で実行します（あなたのパスワードを聞かれます）")
    r = subprocess.run(["sudo", sys.executable, os.path.join(ROOT, "setup", "apply.py")], input=json.dumps(plan), text=True)
    if r.returncode:
        sys.exit("途中で止まりました（上のエラーを見てください）。直したらもう一度 desk setup")
    if "keychain" in steps:
        for u, pw in keep.items():
            store(u, pw)
            print(f"  {u}: キーチェーンに保存")
    print()
    subprocess.run([os.path.join(ROOT, "bin", "desk"), "doctor"])
    not_in = [u for u in users if not session(u)]
    if not_in:
        print(f"\n次: {', '.join(not_in)} に 1 回ログインしてセッションを作る（ファストユーザスイッチで入って戻る）。"
              "\nそのあと desk setup をもう一度実行すると、セッション側の設定（アプリ終了・スクリーンセーバー・画面ロック等）も入ります。")
    print("\nコマンドではできないもの: macOS のプライバシー権限（通知・ファイル・カメラ・マイク・画面収録・アクセシビリティ等）は"
          "\nMDM の構成プロファイルでしか事前に与えられない。エージェント側で出たダイアログは VNC か PiP で許可する。"
          "\n再起動するとエージェントのセッションは消えるので、各ユーザーにもう一度ログインが要る。")


if __name__ == "__main__":
    main()
