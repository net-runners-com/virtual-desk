"""Open CollectiveOS from /Users/Shared and wait for its window.   desk run flows/collectiveos_open.py claude2"""


def run(s):
    s.key("super-space")                         # Spotlight (off after desk setup → 最小構成; use the Dock then)
    s.sleep(1)
    s.type("CollectiveOS")
    s.sleep(1.5)
    s.key("enter")
    s.wait("CollectiveOS", timeout=60)
    s.shot("opened")
