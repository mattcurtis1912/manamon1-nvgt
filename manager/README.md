# Manamon Server Manager

A Windows program for running and managing a Manamon 1 community server without Python or the
command line. It uses normal Windows controls, so screen readers read it, and it speaks status
messages through the running screen reader (NVDA, JAWS and others, via accessible_output2).

Download or build `Manamon Server Manager.exe` and run it. Nothing else needs installing.

## Tabs (Ctrl+Tab moves between them)

- **Host on this computer**: server name, welcome message, port, approval and sign-up settings;
  Start server, Stop server, Allow through Windows Firewall; status and the server log. The first
  time a new server starts, the manager offers to create the owner account. Players outside your
  home network need your router to forward the port to this computer.
- **Connect**: sign in to any Manamon 1 server (this computer: 127.0.0.1, or a VPS address) with an
  owner or admin account. Create account makes a new account on that server.
- **Accounts**: approve or deny sign-ups, disconnect, ban, unban, set roles, set new passwords.
- **Online**: who is connected.
- **Gifts**: add unknown gift files (.mgft, made in the game with the F1 debug panel) or remove them.
- **Settings**: name, welcome message, approval and sign-ups of the connected server (owners).

Settings and the local server's database live in `%APPDATA%\Manamon Server Manager`.

## Building

    python -m venv .venv
    .venv\Scripts\pip install wxPython accessible-output2 websockets argon2-cffi pyinstaller
    build.bat

The program is in `dist\`.
