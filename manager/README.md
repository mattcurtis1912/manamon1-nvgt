# Manamon Server Manager

A Windows program for running and managing a Manamon 1 community server without Python or the
command line. It uses normal Windows controls, so screen readers read it, and it speaks status
messages through the running screen reader (NVDA, JAWS and others, via accessible_output2).

Download or build `Manamon Server Manager.exe` and run it. Nothing else needs installing.

## Tabs (Ctrl+Tab moves between them)

- **Host**: choose where your server runs.
  - *This computer*: name, welcome message, listen address, port, approval and sign-ups; Start,
    Stop, Allow through Windows Firewall; status and log. The first time a new server starts, the
    manager offers to create the owner account. Options: keep the manager in the system tray, and
    start the manager and this server when you sign in to Windows.
  - *A remote server (VPS)*: address, control port (9590) and control key from the server setup
    (deploy/setup_manamon_server.sh prints it). Start, Stop, Restart and Save settings act on the
    remote server through its control service; the status updates every few seconds and the log
    shows the remote server's log.
- **Connect**: sign in to any Manamon 1 server (this computer: 127.0.0.1, or a VPS address) with an
  owner or admin account. Create account makes a new account on that server.
- **Accounts**: approve or deny sign-ups, disconnect, ban, unban, set roles, set new passwords.
- **Online**: who is connected.
- **Gifts**: add unknown gift files (.mgft, made in the game with the F1 debug panel) or remove them.
- **Settings**: name, welcome message, approval and sign-ups of the connected server (owners).
- **Server control**: send a message to everyone online, read the server log, restart.

Settings and the local server's database live in `%APPDATA%\Manamon Server Manager`.

## Building

    python -m venv .venv
    .venv\Scripts\pip install wxPython accessible-output2 websockets argon2-cffi pyinstaller
    build.bat

The program is in `dist\`.
