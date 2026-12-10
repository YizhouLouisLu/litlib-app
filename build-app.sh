#!/bin/sh
# 构建 文献库.app 到 build/，不修改已安装的应用或用户数据。
set -eu
cd "$(dirname "$0")"
[ "$#" -eq 0 ] || { echo "用法：./build-app.sh（只构建，不安装）" >&2; exit 2; }

command -v swiftc >/dev/null 2>&1 || { echo "需要 Xcode 命令行工具，请先运行：xcode-select --install"; exit 1; }
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || { echo "需要 Python 3.8 或更新；请安装或更新 Xcode 命令行工具。"; exit 1; }

mkdir -p build
WORK=$(mktemp -d "$(pwd)/build/.litlib.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
APP="$WORK/文献库.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
MIN_OS=$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' app/Info.plist)

echo "编译（Apple 芯片和 Intel 通用）…"
# a universal binary, so the same copy (e.g. on an external drive) opens on any Mac
for arch in arm64 x86_64; do
  xcrun swiftc -target "${arch}-apple-macosx${MIN_OS}" -O -parse-as-library \
    -o "$WORK/LitLib-$arch" app/LitLib.swift app/GitHubUpdateChecker.swift -framework Cocoa -framework WebKit
done
lipo -create -output "$APP/Contents/MacOS/LitLib" "$WORK/LitLib-arm64" "$WORK/LitLib-x86_64"

cp app/Info.plist "$APP/Contents/Info.plist"
cp AGENTS.md "$APP/Contents/Resources/AGENTS.md"

echo "生成图标…"
ICONSET="$WORK/AppIcon.iconset"
mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s app/icon-1024.png --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2))
  sips -z $d $d app/icon-1024.png --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"

RES="$APP/Contents/Resources/server"
mkdir -p "$RES/static/data" "$RES/static/mathjax"
cp server/server.py server/litlib_ai.py server/litlib_feed.py server/litlib_agent.py "$RES/"
cp server/static/board.html server/static/index.html server/static/feed.js server/static/feed.css server/static/agent.js server/static/agent.css "$RES/static/"
cp server/static/reader.html server/static/reader.js server/static/reader.css server/static/graph.js server/static/undo.js server/static/cmdk.js "$RES/static/"
cp -R server/static/pdfjs "$RES/static/"
cp server/static/mathjax/LICENSE server/static/mathjax/tex-svg-full.js "$RES/static/mathjax/"
printf '[]\n' > "$RES/static/data/equations.json"

xattr -cr "$APP"
codesign --force --sign - "$APP"
codesign --verify --strict "$APP"
rm -rf 'build/文献库.app'
mv "$APP" 'build/文献库.app'
echo "已构建：$(pwd)/build/文献库.app"
