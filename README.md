# Optic Retro

Retro consoles, handhelds and home computers on the **M5Stack CardputerZero** (and on a TV over HDMI). Pick a folder, a console, a game, play. Black and white, three big icons at a time, made for the 320x170 screen.

## How it works

- The app (`app/optic-retro.py`) is the menu. Games run in RetroArch, which isn't part of the package: RetroArch and each console's emulator core are downloaded on first use from [optic-retro-engine](https://github.com/zedward856-spec/optic-retro-engine), where their sources and licences are listed.
- Each console's first row is **Get games**: free homebrew downloaded from the internet. Your own games go in `~/roms/<console>/`.
- `app/src/optic-pad.c` turns the keyboard into a gamepad for RetroArch (uinput); `app/optic-keys.py` passes the keypad through to the game.

## Keys

Xbox controller (A open/play, B back, Y delete) or the keyboard: **F Z X C** or the Fn arrows to move, **Enter / J / Space** = A, **Esc / Backspace / K** = B, **Y** = delete.

## Building

```sh
VERSION=0.1.14 ZIG=<zig 0.13> tools/build-deb.sh
```

`tools/make-engine-release.sh` and `tools/make-games-json.py` build the engine release and the Get games list.

## Licences

- Optic Retro: MIT ([LICENSE](LICENSE)).
- Console icons: RetroArch XMB "Monochrome" theme by libretro (retroarch-assets), CC BY 4.0 ([app/data/icons/LICENSE-CC-BY-4.0.txt](app/data/icons/LICENSE-CC-BY-4.0.txt)).
- Terminus font: SIL OFL 1.1 ([app/data/terminus-OFL.txt](app/data/terminus-OFL.txt)).
- RetroArch and the emulator cores: GPL and others, see optic-retro-engine.
