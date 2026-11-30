# claude-desk

macOS の **別ユーザーのセッション**を、AI エージェントが computer use で操作するための道具。
自分のマウス・キーボード・フォーカスを一切取られずに、エージェントが GUI アプリを触れる。
操作の様子は、自分の画面の隅に出る **PiP** で見られ、PiP から直接操作もできる。

```
あなたの画面 ── PiP（常に手前・全デスクトップに表示）
                 ▲ feed.jpg（画面） + /pos（カーソル 60 回/秒）
                 │
               hub（127.0.0.1:7790 の HTTP） ── VNC（127.0.0.1:5900, ARD 認証）──▶ claude ユーザーのセッション
                 ▲
エージェント ── bin/vc click / type / key / shot
```

## なぜこの形か

試して駄目だったもの:

| 方法 | 駄目な理由 |
|---|---|
| 画面全体へのクリック（cliclick など） | 実カーソルを奪う。ほかのエージェントとも取り合う |
| ウィンドウへのバックグラウンドクリック（AX） | CEF / Chromium の中身に届かない |
| 別デスクトップ（Space）に置いて PiP | macOS は表示していない Space を描画しない（ScreenCaptureKit が -3811） |
| 仮想ディスプレイ | 撮影はできるが、クリックには結局共有のカーソルが要る |
| 自分の Mac への画面共有（純正アプリ） | 純正の「画面共有」アプリは自分自身への接続を拒否する |

別ユーザーで画面共有にログインすると、macOS はそのユーザー専用のセッションを作る。
自前の VNC クライアント（vncdotool）なら localhost に接続でき、そのセッションの画面取得と入力ができる。

## 準備（1 回だけ）

```
bin/desk setup
```

端末にチェックリストが出る（↑↓ 移動・Space 切替・a 全部・n なし・Enter 実行・q やめる。最初は全部オン）。

```
 ユーザー（エージェント用）
  [x] claude   作成済み・セッションあり
  [x] claude2  未作成 → 作る
  …
 権限・設定
  [x] 共有フォルダ /Users/Shared/claude-shared（common と各自の箱）  [未]
  [x] 画面共有をオン  [済]
  [x] 画面共有の「アクセスを許可」に追加  [未: claude2 …]
  [x] VNC パスワード方式をオフ（あなたの画面を守る）  [今オン]
  [x] ログイン時エージェントを止めて無効化（G HUB・各種アップデータ・リモートデスクトップ）
  [x] 不要なアプリを終了（Finder・CollectiveOS 以外）
  [x] スクリーンセーバー・ウィンドウ復元・Siri をオフ
  [x] 画面ロックをオフ（放置で固まらない。各ユーザーとして実行）
  [x] パスワードをキーチェーンに保存（desk が使う）
  [x] アプリを /Users/Shared に置く（CollectiveOS.app の最新ビルド）
```

Enter のあと、必要な人のパスワードを 1 人 1 回だけ聞く（新規は確認つき、既存は本当に正しいか照合）。
管理者の作業は `sudo` 1 回でまとめて実行し、最後に `desk doctor` の結果を出す。全部やるなら `desk setup --all`。

- データの置き場所:
  - **全員で共有**: `/Users/Shared/claude-shared/common`（claudeshare グループ = エージェント全員とあなた。読み書き・削除できる）。各ユーザーのホームに `~/shared` のリンク
  - **ユーザー固有**: `/Users/Shared/claude-shared/<ユーザー>`（本人だけ。あなたも見られない）。ホームに `~/private` のリンク。ホーム（`/Users/<ユーザー>`）自体ももちろん本人用
- パスワードはコマンドライン引数に載せない（`sysadminctl` 自身のプロンプトに疑似端末で渡す。キーチェーンへは `security -i` の標準入力で渡す）
- 「アクセスを許可」のリストの正体は `com.apple.access_screensharing` グループ
- 「VNC パスワード方式」は `/Library/Preferences/com.apple.RemoteManagement` の `VNCLegacyConnectionsEnabled`。オンだとユーザー名なしで **あなたの画面** を操作できる
- 新しいユーザーのセッションは `desk start <user>` で作られる（VNC でログインするとセッションができる。最初は 30 秒以上かかる）。`desk firstrun <user>` で初期設定アシスタントを進め、そのあと `desk setup` をもう一度実行すると、セッション側の設定（アプリ終了・画面ロック・最小構成等）も入る

**コマンドではできないもの**

- macOS のプライバシー権限（通知・ファイル・カメラ・マイク・画面収録・アクセシビリティ等）。事前に与えられるのは MDM の構成プロファイルだけで、`sudo` でも触れない。エージェント側でダイアログが出たら VNC（`bin/vc`）か PiP で許可する
- セッションのログアウト（`sudo launchctl bootout gui/<uid>`）。再起動するとセッションは消えるが、`desk start` でまた作れる

確認だけなら `bin/desk doctor`。アプリの場所は `DESK_APP=/path/to/App.app` で変えられる。

## 使い方

```
bin/desk start all            # 4 人分（足りる分だけ）。VNC でログインした時点でセッションができる
bin/desk start claude2        # 1 人だけ
bin/desk firstrun claude2     # 新しいセッションの初期設定アシスタントを自動で進める
bin/desk status               # メモリ・セッション・hub・PiP
bin/desk doctor               # 画面共有・ユーザー・セッション・パスワード・hub・アプリ
bin/desk unlock claude        # ロック画面を解除（1 文字 0.15 秒で打つ。速いと弾かれる）
bin/desk stop all
bin/desk logout claude3       # 中継を止めてセッションをログアウト（sudo）。メモリが空く
```

**起動前のメモリ見積もり**: `desk start` は起動前に必要なメモリを見積もり、足りなければ起動しない（`--force` で強行）。

```
memory: 24576 MB total, 3625 MB available now, swap 15026/16384 MB
  claude2  +  200 MB  session exists; hub + PiP
  claude3  + 3200 MB  new session ~3000 MB (default) + hub/PiP
  after start: ~225 MB available (estimate)
WARNING: less than 2000 MB would be left; swap is already 92% full. Other apps (your browser) will hang.
```

- 新しいセッション: そのユーザーで前回測った大きさ（`desk start` / `status` のたびに記録）。初回は 3,000 MB（2026-11-30 の実測 2.2〜3.4 GB）
- 既にあるセッション: hub と PiP の 200 MB だけ
- 使えるメモリ = free + inactive + speculative + purgeable（`vm_stat`）。起動後に 2,000 MB を切るか、スワップが 80% を超えていたら止める
- 24 GB の Mac で軽量化なしのセッションを 4 つ同時に上げたら、スワップ 16.7/18.4 GB・load average 738 になり Chrome が固まった（実測）

ポートと色は `desk/config.py` の 1 か所: `claude`=7790 オレンジ、`claude2`=7791 青、`claude3`=7792 緑、`claude4`=7793 紫。
PiP は右下に 2×2 で並ぶ。`HUB_CROP=WxH` を付けて起動すると、相手の主ディスプレイだけを切り出す（外部ディスプレイがあるとき）。

### UI を ID・役割・名前で押す（axd）

文字認識やピクセル座標より正確に押すため、各エージェントのセッションの中で `axd`（`ax/main.swift`、アプリ名 ClaudeDeskAX）を動かす。
そのセッションのアクセシビリティの木から、**ID**（`AXIdentifier`、Chromium/CEF の画面なら HTML の `id`）・**役割**（AXButton など）・
**名前**（title / aria-label / value）で要素を探し、AXPress で押す・値を入れる。

```python
s.press(role="AXButton", text="ノート", app="CollectiveOS", exact=True)   # aria-label で押す
s.press(id="save-button")                                                  # HTML の id / AXIdentifier
s.set_text("日本語もそのまま", role="AXTextField", text="検索")            # キーボードを使わず値を入れる
s.ax_wait(role="AXButton", text="続ける")
```

- 入れる: `desk setup` → 「アクセシビリティ補助 axd」。`/Users/Shared/claude-desk/ClaudeDeskAX.app` に置き、各ユーザーの LaunchAgent で起動
- 許可: macOS はアクセシビリティの許可に**管理者の名前とパスワード**を求める。`desk run flows/grant_accessibility.py <user>` が設定画面まで進めるので、
  そこで PiP からスイッチをオンにしてパスワードを入れる（ユーザーごとに 1 回。axd を作り直すと署名が変わるのでもう一度）
- axd が無い・許可前は、`press(text=…)` は文字認識（OCR）に切り替える
- axd は 127.0.0.1 の空きポートで待ち受け、`/Users/Shared/claude-shared/common/.axd-<user>.json` のトークンが無いと応じない（claudeshare グループなら読める）
- 確認: `desk doctor` の `axd=trusted`

### 決まった操作はフローに書いて実行する（`desk run`）

押すボタンや打つ文字が決まっている操作は、エージェントが 1 回ずつ見て打つのではなく、コードに書いて実行する。
エージェントが画面を見るのは、判断が要るとき（知らない画面・失敗したとき）だけ。

```python
# flows/setup_assistant.py
def run(s):
    s.tap("今はしない")            # その文字が出るまで待って押す（出なければ失敗）
    s.tap_any("あとで設定", "続ける")
    s.wait("Apple Intelligence")    # 文字が出るまで待つ（gone=True で消えるまで）
    s.click(1077, 1036)             # 座標（セッションのピクセル）
    s.type("日本語"); s.key("enter")
    s.shot("done")                  # 実行ログのフォルダに保存
```

```
desk run flows/setup_assistant.py claude2 claude3   # ユーザーごとに並列
desk firstrun claude2                              # = 上の setup_assistant
```

各ステップは時刻つきで出力される。失敗するとその時の画面を保存し、0 以外で終わる。
ログと画像は `~/Library/Caches/claude-desk/runs/<日時>-<フロー名>/`。

### エージェントからの操作（`bin/vc`）

```
bin/vc -u claude2 shot            # 画面が落ち着くのを待って撮る → PNG のパス（カーソル入り、横 1000px）
bin/vc -u claude2 text            # 画面上の文字を全部、位置つきで（OCR・日本語可）
bin/vc -u claude2 find 続ける     # その文字がどこにあるか（セッションの座標）
bin/vc -u claude2 tap 続ける      # その文字を押す
bin/vc -u claude2 click 1512 980  # 座標で押す（セッションの座標。VC_SCALE=3.024 で 1000px 画像の座標から換算）
bin/vc -u claude2 type "日本語も打てる"   # Unicode のキーとして送る（IME を通さない）
bin/vc -u claude2 key enter       # enter, esc, tab, bsp … Command は super（例: super-space）
```

OCR は macOS の Vision（`ocr/main.swift`、`desk start` が自動でビルド）。実寸の画像で 1 回 0.7 秒ほど。

### PiP からの操作

PiP 上のクリック・ダブルクリック・スクロール・キー入力・⌘+キーは相手のセッションに送られる。
上端の帯をつかむとウィンドウを動かせる（クリックとしては送らない）。⌘V は自分のクリップボードを貼る（英数字のみ）。

## HTTP API（127.0.0.1 のみ）

| パス | 内容 |
|---|---|
| `/click?x&y[&n=2][&fast=1]` | そこまでカーソルを滑らせてクリック（`fast` は瞬間移動） |
| `/move?x&y` | カーソル移動 |
| `/scroll?x&y&d=down\|up&n` | ホイール |
| `/key?k=` / `/type?t=` / `/paste?t=` | キー / 文字 / 貼り付け（Latin-1 のみ） |
| `/shot?wait&w` | 撮影して `shot.png` に保存 |
| `/pos` | カーソル位置・最後のクリック・ユーザー名・色・画面サイズ |
| `/stats` | 受け取った更新数・書いたフレーム数 |

## 制約・既知の問題

- **日本語は貼れない**（VNC のクリップボードは Latin-1）。`type` で Unicode のキーとして打つ（未検証: 試したセッションが応答しなくなっていた）
- **ホイールスクロールが効かない画面がある**（CollectiveOS のメール一覧で確認）。未調査。
- **画面の更新**: 変化があったときだけ受け取り、PiP が見ているときだけ書き出す（見ていなければ 3 秒で止める）。カーソルは hub が `pos.json` に書き、PiP が表示中だけ 60 回/秒読む（HTTP は 1 秒に 1 回）。待機中の CPU は hub 0〜0.4%、PiP 1.3〜2.1%（改善前 4.8% / 6.8%、実測）
- **Apple の VNC は画面の一部だけの更新要求を無視する**ので、常に全体を要求している（外部ディスプレイがあると無駄が出る）。
- hub は query string に入力文字を受け取る（PiP からのパスワード入力を含む）。ログには出さない。127.0.0.1 でしか待ち受けない。
- 画面共有を使うので、相手のセッションの画面上部に「この画面は制御されています」と出る。
- **ロック画面**: 放置するとエージェント側のセッションがロックされ、更新が止まる（画面が壁紙だけになる）。`bin/desk unlock` で解除。`desk setup` でスクリーンセーバーは止まるが、ディスプレイのスリープによるロックは残る。
- **撮影の遅れ**: `shot` は受け取り済みの画面を使うので、入力直後は 1〜2 秒古いことがある。
- **Spotlight でのアプリ起動は不確実**（名前の途中で別アプリが最上位になる）。アプリの起動・終了は Dock かスクリプトで。
- **セッション 1 つあたり約 3 GB・200 プロセス**（claude で実測）。4 人同時なら 12 GB 前後を見込む。

## 構成

```
desk/config.py       ユーザー・ポート・色・パスの定義（ここだけ）
ax/main.swift        axd: セッション内のアクセシビリティ補助（ax/build.sh で ClaudeDeskAX.app に）
desk/ax.py           axd の呼び出し
desk/flow.py         フローの実行（Session: tap / wait / click / type / key / shot）
flows/               フロー（setup_assistant, grant_accessibility, collectiveos_open, collectiveos_tour）
desk/cli.py          desk コマンド（start/stop/status/doctor/setup/firstrun/unlock/password）。hub は監視プロセスが再接続する
desk/memory.py       起動前のメモリ見積もり・セッションの実測記録
desk/macos.py        macOS コマンドの薄いラッパー（パスワードは引数に載せない）
desk/hubclient.py    hub の HTTP API の呼び出し
desk/setup_ui.py     desk setup のチェックリストとパスワード入力（あなたの権限）
desk/setup_root.py   選んだ項目の実行（sudo で 1 回）
hub/vnchub.py        VNC 接続・フレーム書き出し・HTTP API
pip/main.swift       PiP ビューア（desk start が自動でビルド）
bin/desk, bin/vc     入口
```
