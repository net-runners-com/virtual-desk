#!/bin/zsh
#
# slim-users.sh — keep the agent users' sessions light.
#
# For each agent user (default: claude claude2 claude3 claude4):
#   - stops the per-login agents installed for every user (updaters, tray apps, remote desktop host)
#     and disables them for that user only (launchctl disable gui/<uid>/<label>; the owner is not touched)
#   - quits every app except Finder and CollectiveOS (SIGTERM to the app's main process)
#   - no screensaver (it locks the session and blocks the agent), no window restore at login, Siri off
#
# Idempotent. Run as:  sudo zsh setup/slim-users.sh [user ...]
#
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

AGENT_USERS=(${@:-claude claude2 claude3 claude4})
KEEP_APPS=(Finder CollectiveOS)
LOGIN_AGENTS=(
  com.logi.ghub
  com.google.keystone.agent
  com.google.keystone.xpcservice
  com.oracle.java.Java-Updater
  us.zoom.updater
  us.zoom.updater.login.check
  org.chromium.chromoting
)

for u in $AGENT_USERS; do
  if ! id "$u" >/dev/null 2>&1; then echo "==> $u: no such user, skipped"; continue; fi
  uid=$(id -u "$u")
  echo "==> $u (uid $uid)"

  for a in $LOGIN_AGENTS; do
    launchctl disable "gui/$uid/$a" 2>/dev/null || true
    if launchctl bootout "gui/$uid/$a" 2>/dev/null; then echo "    stopped $a"; fi
  done

  as_user() { launchctl asuser "$uid" sudo -u "$u" "$@"; }
  as_user defaults write com.apple.loginwindow TALLogoutSavesState -bool false
  as_user defaults -currentHost write com.apple.screensaver idleTime -int 0
  as_user defaults write com.apple.assistant.support "Assistant Enabled" -bool false
  echo "    screensaver off, window restore off, Siri off"

  # apps: the main executable of a bundle in an Applications folder, and not one we keep
  ps -U "$u" -o pid=,comm= | while read -r pid path; do
    [[ $path == */Applications/*.app/Contents/MacOS/* ]] || continue
    [[ $path == *.app/Contents/*/*.app/* ]] && continue          # helpers inside another app
    app=${${path%%.app/Contents/MacOS/*}:t}
    (( ${KEEP_APPS[(Ie)$app]} )) && continue
    kill -TERM "$pid" 2>/dev/null && echo "    quit $app (pid $pid)"
  done
done
echo "Done."
