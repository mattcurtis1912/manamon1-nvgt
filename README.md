# Manamon 1 NVGT

An independent NVGT port of **Manamon 1**.

## This is not my game

**Manamon 1 was created by Aaron Baker of [VGStorm](https://www.vgstorm.com).** He wrote the
story, designed the world, the puzzles, the Manamon and everything else that makes the game what it
is. All credit for Manamon 1 goes to him.

This repository is only an **NVGT porting project**. The original game was built with BGT, which no
longer runs well on modern systems, so it has been brought over to [NVGT](https://nvgt.gg) with
fewer bugs and some extras. It is an independent, unofficial, fan-made version:

- It is **not** made, endorsed or supported by VGStorm or Aaron Baker.
- Nothing here is meant to take credit for the original work.
- Please do **not** contact VGStorm for support with this version.

The story and game content are used with the permission the project owner obtained. If you hold
rights to Manamon 1 and have a concern, please open an issue and it will be dealt with promptly.

## Download

See [Releases](../../releases):

- **Manamon1-NVGT-setup** installs the game (no administrator rights needed) with Start menu
  shortcuts and an uninstaller. Saves go to `%APPDATA%\Manamon 1 NVGT`.
- **Manamon1-NVGT-portable** is a zip: unpack it anywhere and run `manamon1.exe`. Saves stay in the
  `saves` folder next to the game.

Your original Manamon 1 saves are never touched; File menu > Import a Manamon 1 save brings one in.

## What the port adds

- No demo or registration; screen reader support that works (SAPI 5 also available).
- Three save slots, importing original saves, and replaying any story moment you have reached.
- Options from the Manamon 2 NVGT port: puzzles solved for you (optional), obtain perfect Manamon,
  storyline auto-scroll with a screen reader, menu type-ahead, Ctrl+Up/Down, remembered menu
  positions, choosing opening Manamon.
- Debug panel (F1) for everyone, with safe warping (you always land somewhere you can walk).
- Online play through community servers: trades, battles, Unknown Gifts, and live co-op story
  battles where another player fights beside you, plus hearing and following each other.
- The Manamon Server Manager: run a server on your computer or control one on a VPS without the
  command line.

The official server is listed in the game by default:
`manamon.mattcurtisproductions.me`, port `9589`.

## Security

- **Encryption in transit:** the game, the Server Manager and the control service talk over TLS
  (`wss://`). Certificates are checked against Windows' trusted certificates, so an impostor
  server is refused before anything secret is sent. A server that has been encrypted once is never
  used unencrypted again (no downgrade). Servers without encryption (for example one hosted on a
  home computer) are only used after a clear warning.
- **Passwords on the server:** hashed with Argon2id (argon2-cffi defaults: 64 MiB, 3 passes,
  4 lanes, random salt). Passwords must be 10 to 128 characters.
- **Guessing protection:** 5 wrong passwords from one address, or 10 for one account, lock logins
  for 10 minutes; at most 3 new accounts per address per hour; the control key allows 5 failures a
  minute per address and is compared in constant time.
- **On your computer:** remembered passwords and the control key are kept in Windows Credential
  Manager (protected by DPAPI for your Windows account), never in the game's or manager's files.
  Older settings files are converted automatically.
- **VPS:** `deploy/setup_manamon_tls.sh` gets a free Let's Encrypt certificate that renews by
  itself and turns on TLS for the server and its control service.

## Repository layout

| Folder | What it is |
| --- | --- |
| `tools/decomp` | The decompiler that turns the original game's compiled BGT script into AngelScript for NVGT |
| `src` | The port: generated game source plus the port's own modules (`m1_*.as`, `overrides.as`, `patches.json`) |
| `server` | The community server (Python), adapted from PlayPalace |
| `manager` | The Manamon Server Manager (wxPython) |
| `deploy` | VPS setup scripts for the server, its control service and TLS |
| `native/m1sapi` | Small helper DLL: SAPI 5 speech, Windows Credential Manager, verified encrypted connections (WinHTTP) |
| `tools/make_release.py` | Builds the portable zip and the installer |

The converted game data (sounds, maps, tamer data) is not stored in this repository; it is
included in the releases.

## Credits

- **Manamon 1:** Aaron Baker, VGStorm. Story, puzzles, world, Manamon, sounds and design.
- **NVGT:** the NVGT developers.
- **Server:** adapted from PlayPalace (MIT License, Copyright (c) 2026 RoryMichie).
- **Extra options:** modelled on the Manamon 2 NVGT port.
- **NVGT port:** Matt Curtis Productions.
