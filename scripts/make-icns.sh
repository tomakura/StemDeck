#!/bin/bash
# Render assets/stemdeck.svg into assets/stemdeck.icns (macOS app icon).
# Needs rsvg-convert (brew install librsvg) and the system iconutil.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
# macOS icons leave a margin around the body (about 824 of 1024 px): shrink the mark to match.
sed -e 's|viewBox="0 0 256 256">|viewBox="0 0 256 256"><g transform="translate(25.6 25.6) scale(0.8)">|' \
    -e 's|</svg>|</g></svg>|' "$root/assets/stemdeck.svg" > "$work/icon.svg"
set_dir="$work/stemdeck.iconset"
mkdir "$set_dir"
for size in 16 32 128 256 512; do
  rsvg-convert -w "$size" -h "$size" "$work/icon.svg" -o "$set_dir/icon_${size}x${size}.png"
  rsvg-convert -w $((size * 2)) -h $((size * 2)) "$work/icon.svg" -o "$set_dir/icon_${size}x${size}@2x.png"
done
iconutil -c icns "$set_dir" -o "$root/assets/stemdeck.icns"
echo "Wrote $root/assets/stemdeck.icns"
