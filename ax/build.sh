#!/bin/sh
# Build ClaudeDeskAX.app (axd in a bundle, so Accessibility is granted to a stable identity: com.claude-desk.axd).
set -e
cd "$(dirname "$0")"
APP=build/ClaudeDeskAX.app
mkdir -p $APP/Contents/MacOS
cp Info.plist $APP/Contents/Info.plist
swiftc -O main.swift -o $APP/Contents/MacOS/axd
codesign --force -s - --identifier com.claude-desk.axd $APP >/dev/null 2>&1
echo $APP
