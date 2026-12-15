#!/bin/bash
# Build dist/StemDeck-<version>-macOS-arm64.dmg: a self-contained StemDeck.app
# (UI, backend, a relocatable Python 3.12 with every dependency installed) for
# Apple Silicon Macs. Needs uv, Node.js/npm and the Xcode command line tools.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] || { echo "Build on an Apple Silicon Mac." >&2; exit 1; }

version="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)"
build="$root/build/macos"
app="$build/StemDeck.app"
contents="$app/Contents"
dmg="$root/dist/StemDeck-$version-macOS-arm64.dmg"

# Recreate only this script's staging directory so stale files cannot ship.
rm -rf "$build"
mkdir -p "$contents/MacOS" "$contents/Resources/app/backend" "$contents/Resources/app/frontend" \
         "$contents/Resources/app/assets" "$root/dist"

npm --prefix frontend ci --no-audit --no-fund
npm --prefix frontend run build

# Python: uv's managed CPython (python-build-standalone) is relocatable, so it is
# copied into the bundle and the locked dependencies are installed straight into it.
uv python install 3.12 --install-dir "$build/python-install" --no-bin
python_src="$(find "$build/python-install" -maxdepth 1 -type d -name 'cpython-3.12*-macos-aarch64-none' | head -1)"
[[ -n "$python_src" ]] || { echo "uv did not install CPython 3.12" >&2; exit 1; }
cp -R "$python_src" "$contents/Resources/python"
py="$contents/Resources/python/bin/python3"
uv export --frozen --no-dev --no-emit-project --format requirements-txt -o "$build/requirements.txt" >/dev/null
uv pip install --python "$py" --break-system-packages --require-hashes --compile-bytecode \
  --no-progress -r "$build/requirements.txt"
# Drop parts of the standard library the app never runs (headers, its test suite, IDLE).
stdlib="$contents/Resources/python/lib/python3.12"
rm -rf "$contents/Resources/python/include" "$contents/Resources/python/share" \
       "$stdlib/test" "$stdlib/idlelib" "$stdlib/turtledemo" "$stdlib/tkinter/test"
"$py" -c "import torch, demucs, bs_roformer, pedalboard, webview, imageio_ffmpeg; print('torch', torch.__version__, 'mps', torch.backends.mps.is_available())"

cp backend/*.py "$contents/Resources/app/backend/"
cp -R frontend/dist "$contents/Resources/app/frontend/dist"
cp assets/stemdeck.icns "$contents/Resources/app/assets/"
cp assets/stemdeck.icns "$contents/Resources/stemdeck.icns"
cp launcher/macos/StemDeck "$contents/MacOS/StemDeck"
chmod +x "$contents/MacOS/StemDeck"
sed "s/@VERSION@/$version/g" launcher/macos/Info.plist > "$contents/Info.plist"
plutil -lint "$contents/Info.plist" >/dev/null

# Ad-hoc signature: Apple Silicon requires native code to be signed. Without a
# Developer ID it is not notarized, so Gatekeeper asks once on first launch.
codesign --force --deep --sign - --timestamp=none "$app"
codesign --verify --deep --strict "$app"

rm -f "$dmg" "$dmg.sha256"
dmg_root="$build/dmg"
mkdir -p "$dmg_root"
ditto "$app" "$dmg_root/StemDeck.app"
ln -s /Applications "$dmg_root/Applications"
hdiutil create -volname "StemDeck $version" -srcfolder "$dmg_root" -fs APFS -format ULFO -ov "$dmg" >/dev/null 2>&1
(cd "$root/dist" && shasum -a 256 "$(basename "$dmg")" | sed 's/  / */' > "$(basename "$dmg").sha256")
echo "App:  $app ($(du -sh "$app" | cut -f1))"
echo "DMG:  $dmg ($(du -h "$dmg" | cut -f1))"
echo "SHA256: $(cut -d' ' -f1 "$dmg.sha256")"
