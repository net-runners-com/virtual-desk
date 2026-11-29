#!/bin/zsh
#
# setup-claude-users.sh
#
# Creates claude2/claude3/claude4 standard local users, a shared "claudeshare" group,
# and a shared data folder at /Users/Shared/claude-shared with per-user
# private boxes plus a common area. Also enables Screen Sharing access for
# claude2/claude3/claude4 if the access_screensharing group exists locally.
#
# Idempotent: safe to re-run. Run as:
#   sudo zsh /path/to/setup-claude-users.sh
#
set -euo pipefail

if [[ "$EUID" -ne 0 ]]; then
  echo "This script must be run with sudo (EUID 0). Aborting." >&2
  exit 1
fi

OWNER_ADMIN="${SUDO_USER:?run with sudo from your own account}"
GROUP="claudeshare"
SHARED_ROOT="/Users/Shared/claude-shared"
NEW_USERS=(claude2 claude3 claude4)
ALL_MEMBERS=(claude claude2 claude3 claude4 "$OWNER_ADMIN")
SCREEN_SHARING_GROUP="com.apple.access_screensharing"

typeset -A FULLNAMES
FULLNAMES[claude2]="Claude 2"
FULLNAMES[claude3]="Claude 3"
FULLNAMES[claude4]="Claude 4"

step() {
  echo "==> $*"
}

# ---------------------------------------------------------------------------
# 1. Create standard local users claude2 and claude3
# ---------------------------------------------------------------------------
for u in "${NEW_USERS[@]}"; do
  step "User: $u"
  if dscl . -read "/Users/$u" >/dev/null 2>&1; then
    echo "    already exists, skipping creation"
  else
    echo "    creating standard user $u (${FULLNAMES[$u]}) — you will be prompted for a password"
    sysadminctl -addUser "$u" -fullName "${FULLNAMES[$u]}" -password - -home "/Users/$u"
  fi
done

# ---------------------------------------------------------------------------
# 2. Create local group claudeshare and add members
# ---------------------------------------------------------------------------
step "Group: $GROUP"
if dscl . -read "/Groups/$GROUP" >/dev/null 2>&1; then
  echo "    group already exists"
else
  echo "    creating group $GROUP"
  dseditgroup -o create -q "$GROUP"
fi

for m in "${ALL_MEMBERS[@]}"; do
  if dseditgroup -o checkmember -m "$m" "$GROUP" >/dev/null 2>&1; then
    echo "    $m already a member of $GROUP"
  else
    echo "    adding $m to $GROUP"
    dseditgroup -o edit -a "$m" -t user "$GROUP"
  fi
done

# ---------------------------------------------------------------------------
# 3. Shared data folder: root:claudeshare, 2770, inheritable ACL for group
# ---------------------------------------------------------------------------
step "Shared folder: $SHARED_ROOT"
if [[ ! -d "$SHARED_ROOT" ]]; then
  echo "    creating $SHARED_ROOT"
  mkdir -p "$SHARED_ROOT"
else
  echo "    already exists"
fi

chown root:"$GROUP" "$SHARED_ROOT"
chmod 2770 "$SHARED_ROOT"

ACL_ENTRY='group:claudeshare allow list,add_file,search,delete,add_subdirectory,delete_child,readattr,writeattr,readextattr,writeextattr,readsecurity,file_inherit,directory_inherit'
if ls -le "$SHARED_ROOT" | grep -q "group:claudeshare allow"; then
  echo "    ACL already present on $SHARED_ROOT"
else
  echo "    adding inheritable ACL for $GROUP on $SHARED_ROOT"
  chmod +a "$ACL_ENTRY" "$SHARED_ROOT"
fi

# ---------------------------------------------------------------------------
# 4. Per-user private boxes + common area
# ---------------------------------------------------------------------------
for u in claude claude2 claude3 claude4; do
  box="$SHARED_ROOT/$u"
  step "Private box: $box"
  if [[ ! -d "$box" ]]; then
    echo "    creating $box"
    mkdir -p "$box"
  else
    echo "    already exists"
  fi
  chown "$u":"$u" "$box"
  chmod 700 "$box"
done

common="$SHARED_ROOT/common"
step "Common area: $common"
if [[ ! -d "$common" ]]; then
  echo "    creating $common"
  mkdir -p "$common"
else
  echo "    already exists"
fi
chown root:"$GROUP" "$common"
chmod 2770 "$common"
if ls -le "$common" | grep -q "group:claudeshare allow"; then
  echo "    ACL already present on $common"
else
  echo "    adding inheritable ACL for $GROUP on $common"
  chmod +a "$ACL_ENTRY" "$common"
fi

# ---------------------------------------------------------------------------
# 5. Screen Sharing access for claude2 / claude3
# ---------------------------------------------------------------------------
step "Screen Sharing access for claude2 / claude3 / claude4"
if dscl . -read "/Groups/$SCREEN_SHARING_GROUP" >/dev/null 2>&1; then
  for u in claude2 claude3 claude4; do
    if dseditgroup -o checkmember -m "$u" "$SCREEN_SHARING_GROUP" >/dev/null 2>&1; then
      echo "    $u already allowed Screen Sharing"
    else
      echo "    adding $u to $SCREEN_SHARING_GROUP"
      dseditgroup -o edit -a "$u" -t user "$SCREEN_SHARING_GROUP"
    fi
  done
else
  echo "    NOTE: group $SCREEN_SHARING_GROUP does not exist locally."
  echo "    Add claude2, claude3 and claude4 manually in:"
  echo "    System Settings -> General -> Sharing -> Screen Sharing -> Users..."
fi

# ---------------------------------------------------------------------------
# 6. Summary
# ---------------------------------------------------------------------------
step "Summary"
echo "--- Users ---"
for u in claude claude2 claude3 claude4; do
  dscl . -read "/Users/$u" RealName UniqueID NFSHomeDirectory 2>/dev/null | sed "s/^/  /"
  echo "  ---"
done

echo "--- Group $GROUP members ---"
dscl . -read "/Groups/$GROUP" GroupMembership 2>/dev/null || true

echo "--- $SHARED_ROOT ---"
ls -le "$SHARED_ROOT"

echo "Done."
