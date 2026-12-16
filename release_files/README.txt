Manamon 1 NVGT
==============

An independent NVGT port of Manamon 1.

IMPORTANT: THIS IS NOT MY GAME
------------------------------
Manamon 1 was created by Aaron Baker of VGStorm (vgstorm.com). He wrote the story, designed the
world, the puzzles, the Manamon and everything else that makes the game what it is. All credit for
Manamon 1 goes to him.

This is only an NVGT porting project: the original game was made with BGT, which no longer runs
well on modern systems, so it has been brought over to NVGT with fewer bugs and some extras. It is
an independent, unofficial, fan-made version. It is not made, endorsed or supported by VGStorm, and
nothing in it is meant to take credit for the original work. Please do not ask VGStorm for support
with this version.

The story and game content are used with the permission the project owner obtained. If you hold
rights to Manamon 1 and have a concern, please open an issue on the project's GitHub page and it
will be dealt with promptly.

Getting started
---------------
Run manamon1.exe. The game speaks through your screen reader by default; you can switch to SAPI 5
in the Options menu.

Portable version: your saves are kept in the saves folder next to the game.
Installed version: your saves are kept in %APPDATA%\Manamon 1 NVGT.
Your original Manamon 1 saves are never touched. You can bring one in with File menu > Import a
Manamon 1 save (it finds the original game's save automatically, or you can browse to a data.dat).

What is new in this version
---------------------------
- No demo or registration, and screen reader support that works.
- Three save slots (New Game picks a slot; Load Game lists them; Delete clears one), and importing
  original Manamon 1 saves.
- Replay a story moment: story scenes you reach are recorded, and File menu > Replay a story moment
  plays any of them again.
- Options: Puzzles (turn off to have pushing puzzles solved for you), Obtain perfect Manamon,
  storyline auto-scroll with a screen reader.
- Menus: type the first letters of an item to jump to it, Ctrl+Up and Ctrl+Down jump 20 items,
  menus reopen on the item you chose last.
- Choose your opening Manamon when a battle sends out several at once.
- Debug panel (F1) for everyone: force encounters, heal, gold, items, any Manamon, levels, walking
  speed, warping (you are always put somewhere you can walk), hidden items on the map, Unknown
  Gift maker. F2 says your position.
- Online play through community servers (see below), with online trades, battles, Unknown Gifts
  and live co-op story battles.

Online play
-----------
File menu > Online servers. The official server is already in the list:
    Matt Curtis Productions official server, manamon.mattcurtisproductions.me, port 9589
Choose it, then Create an account (or Sign in). Anyone can run a server and add it with Add a
server (name, address, port).

Security: connections are encrypted and the server's certificate is checked, so a fake server is
refused before your password is sent. If a server does not use encryption, the game warns you
and asks first. Passwords must be at least 10 characters. If you choose to remember a password,
it is kept in Windows Credential Manager (protected by your Windows account), not in the game's
files.

At a hotel's online communication center:
- Online trading and Online battles: choose Through a server (no IP addresses or port forwarding
  needed) or Direct connection by IP address (the original way).
- Co-op story battles: ask for help, or help another player. A helper fights beside you in your
  tamer battles, choosing their own Manamon's moves live. F6 says where the other player is,
  F7 follows them so you hear the area as they walk it (F7 again returns you).
- Unknown Gifts come from the servers in your list.

Running your own server
-----------------------
The Server folder has the Manamon Server Manager, a program for running and managing a server
without the command line:
- Host on this computer, or control a server on a VPS (start, stop, restart, settings, log).
- Accounts (approve, ban, roles), who is online, Unknown Gifts, announcements.
- System tray and start-with-Windows options.
The first account created on a new server becomes its owner.
To install a server on a Linux VPS, see Server\VPS setup\README.txt.

Credits
-------
- Manamon 1: Aaron Baker, VGStorm. Story, puzzles, world, Manamon, sounds and design.
- NVGT (the engine this port runs on): the NVGT developers, nvgt.gg.
- The online server is adapted from PlayPalace (MIT License, Copyright (c) 2026 RoryMichie).
- Many of the extra options follow the Manamon 2 NVGT port.
- NVGT port: Matt Curtis Productions.
