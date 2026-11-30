"""macOS 26 Setup Assistant (Japanese) in a new session: skip everything optional.
Apple Account: not signed in. Siri: off. Touch ID: later.     desk run flows/setup_assistant.py claude2
Buttons are pressed by role and name through axd when it is trusted; before that (a new session) by OCR."""

B = "AXButton"


def run(s):
    s.press(role=B, text="今はしない")                    # Accessibility
    s.press(role=B, text="続ける")                        # Data & Privacy
    s.press(role=B, text="あとで設定")                    # Apple Account
    s.press(role=B, text="スキップ")                      #   confirm skipping it
    s.press(role=B, text="続ける")                        # Find My
    s.tap_any("あとで設定", "続ける")                     # Screen Time (sometimes skipped)
    s.wait("Apple Intelligence")
    s.press(role=B, text="あとで設定")
    s.wait("Siri")                                        # untick "Siri に頼む"
    if s.ax.ready():
        s.press(role="AXCheckBox", text="Siri")
    else:                                                 # the checkbox sits left of its label
        label = s.find("Siriに頼む")[0]
        s.click(label["x"] - 30, label["cy"])
    s.press(role=B, text="続ける")
    s.press(role=B, text="Touch IDをあとで設定")
    s.press(role=B, text="続ける")                        #   confirm
    s.wait("外観モード")
    s.press(role=B, text="続ける")
    s.press(role=B, text="はじめよう", timeout=40)
    s.wait("Finder", timeout=40)                          # the desktop's menu bar
