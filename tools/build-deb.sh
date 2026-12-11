#!/usr/bin/env bash
# Builds optic-retro_<VERSION>_arm64.deb: the app and optic-pad (keyboard -> virtual Xbox pad, so
# games play from the keyboard). RetroArch and the emulators are downloaded by the app from the
# optic-retro-engine GitHub releases.   VERSION=0.1.0 tools/build-deb.sh -> build/out/
# optic-pad is cross-compiled with zig (ZIG=, default ~/r36s/toolchain/zig-linux-x86_64-0.13.0/zig).
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${VERSION:-0.1.0}"
A=app
P=build/pkg
rm -rf "$P"; mkdir -p build/out
L="$P/usr/lib/optic-retro"; S="$P/usr/share/optic-retro"
ZIG="${ZIG:-$HOME/r36s/toolchain/zig-linux-x86_64-0.13.0/zig}"
"$ZIG" cc -target aarch64-linux-gnu.2.36 -mcpu=cortex_a53 -O2 -Wall -s -o build/optic-pad "$A/src/optic-pad.c"
file build/optic-pad | grep -q 'ARM aarch64' || { echo "optic-pad: not aarch64" >&2; exit 1; }
install -Dm755 build/optic-pad "$P/usr/lib/optic-retro/optic-pad"
# optic-pad needs /dev/uinput: group input may write it (static_node: the node exists from boot and
# opening it loads the module; own file name, so optic-ports can be installed too)
install -Dm644 /dev/stdin "$P/usr/lib/udev/rules.d/60-optic-retro.rules" \
  <<< 'KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"'
sed "s/^VERSION = .*/VERSION = \"$VERSION\"/" "$A/optic-retro.py" > build/optic-retro.py
install -Dm755 build/optic-retro.py "$L/optic-retro.py"
install -Dm755 "$A/optic-retro-run" "$L/optic-retro-run"
install -Dm755 "$A/optic-keys.py" "$L/optic-keys.py"
install -Dm644 "$A/packaging/optic-retro.png" "$L/optic-retro.png"
install -Dm644 "$A/packaging/optic-retro.desktop" "$P/usr/share/APPLaunch/applications/optic-retro.desktop"
mkdir -p "$S"
cp -r "$A/data/icons" "$A/data/autoconfig" "$S/"
install -m644 "$A/data/systems.tsv" "$A/data/TerminusTTF-Bold.ttf" "$A/data/bpreplay_bold.otf" "$A/data/rgui-optic.cfg" "$A/data/controls.tsv" "$A/data/Uni2-TerminusBold14.psf.gz" "$A/data/Uni2-TerminusBold16.psf.gz" "$S/"
D="$P/usr/share/doc/optic-retro"; mkdir -p "$D"
cat > "$D/copyright" <<TXT
Optic Retro: retro consoles on the CardputerZero. Copyright (c) 2026 Zedward. MIT License.

Included, under their own licenses:
 - Console icons: RetroArch XMB "Monochrome" theme, libretro (retroarch-assets), CC BY 4.0
   (icons/LICENSE-CC-BY-4.0.txt).
 - Controller profiles: libretro retroarch-joypad-autoconfig.
 - Terminus Bold (console PSF 8x14/8x16 and TTF 4.49.3): SIL Open Font License 1.1 (terminus-OFL.txt).
 - BPreplay Bold (backpacker.gr): free font, used on a TV.
 - optic-pad (keyboard -> virtual Xbox pad), from Optic Ports, MIT.
Downloaded by the app (not in this package): RetroArch (GPLv3) and libretro emulators (their own
licenses; some are non-commercial), covers from libretro-thumbnails, free games from Homebrew Hub.
TXT
install -m644 "$A/data/terminus-OFL.txt" "$D/terminus-OFL.txt"
chmod -R u=rwX,go=rX "$P"
mkdir -p "$P/DEBIAN"
SIZE=$(du -sk --exclude=DEBIAN "$P" | cut -f1)
cat > "$P/DEBIAN/control" <<CTL
Package: optic-retro
Version: $VERSION
Architecture: arm64
Maintainer: Zedward <273751795+zedward856-spec@users.noreply.github.com>
Depends: cage, python3, python3-sdl2, libsdl2-2.0-0, libsdl2-image-2.0-0, libsdl2-ttf-2.0-0, libasound2t64 | libasound2, libudev1, libegl1, libgles2, libwayland-client0, libwayland-egl1, libxkbcommon0
Installed-Size: $SIZE
Section: games
Priority: optional
Description: Retro consoles on the CardputerZero (Optic)
 Folders of consoles, your games with their covers, and free homebrew to download. Plays with an
 Xbox controller or the keyboard. RetroArch and each console's emulator are downloaded on first use.
CTL
cat > "$P/DEBIAN/postinst" <<'PI'
#!/bin/sh
# /dev/uinput for optic-pad now, not only after the next boot
set -e
if [ "$1" = configure ]; then
    modprobe uinput 2>/dev/null || true
    udevadm control --reload 2>/dev/null || true
    udevadm trigger --subsystem-match=misc --sysname-match=uinput 2>/dev/null || true
fi
exit 0
PI
chmod 755 "$P/DEBIAN/postinst"
dpkg-deb --root-owner-group -Zxz --build "$P" "build/out/optic-retro_${VERSION}_arm64.deb" >/dev/null
ls -la "build/out/optic-retro_${VERSION}_arm64.deb"
