"""macOS 26 Setup Assistant (Japanese) in a new session: skip everything optional.
Apple Account: not signed in. Siri: off. Touch ID: later.   desk run flows/setup_assistant.py claude2"""


def run(s):
    s.tap("今はしない")                          # Accessibility
    s.tap("続ける")                              # Data & Privacy
    s.tap("あとで設定")                          # Apple Account
    s.tap("スキップ")                            #   confirm skipping it
    s.tap("続ける")                              # Find My
    s.tap_any("あとで設定", "続ける")            # Screen Time (sometimes skipped)
    s.wait("Apple Intelligence")
    s.tap("あとで設定")
    s.wait("Siri")                               # untick "Siri に頼む": the checkbox sits left of its label
    label = s.find("Siriに頼む")[0]
    s.click(label["x"] - 30, label["cy"])
    s.tap("続ける")
    s.tap("Touch IDをあとで設定")
    s.tap("続ける")                              #   confirm
    s.wait("外観モード")
    s.tap("続ける")
    s.tap("はじめよう", timeout=40)
    s.wait("Finder", timeout=40)                 # the desktop's menu bar
