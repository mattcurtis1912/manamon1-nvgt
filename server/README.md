# Manamon 1 community server

Anyone can run one. Players add it to the server list in the game (name, host, port).
Adapted from the PlayPalace v11 server (MIT License, Copyright (c) 2026 RoryMichie).

## Running

    python -m venv .venv
    .venv\Scripts\python -m pip install websockets argon2-cffi
    copy config.example.toml config.toml      (then edit it)
    run_server.bat

The first account created on a new server becomes its owner.

## Roles

- owner: everything, including making other owners, and turning sign-ups and manual approval on or off
- admin: approve or deny sign-ups, kick, ban and unban users, set users to admin or user, manage gifts
- user: play online
- banned: cannot log in

With `auto_approve_new_accounts = false`, each new account waits until an owner or admin approves it.

## Protocol (JSON text messages over a WebSocket, each with a "type")

Server to client on connect: `welcome` {server, motd, protocol, registration_open}

| Client sends | Server replies |
| --- | --- |
| `register` {username, password} | `register_result` {ok, approved, message} |
| `login` {username, password} | `login_result` {ok, username, role, message, pending?} |
| `change_password` {old, new} | `result` |
| `who` | `who` {users} |
| `rooms` {kind?} | `rooms` {rooms: [{id, kind, name, host, full}]} |
| `host_room` {kind: battle, trade or coop, name} | `room_hosted` {room} |
| `join_room` {id} | `join_result` {ok, room}; both players get `peer_joined` {name} |
| `leave_room` | the other player gets `peer_left` {name} |
| `relay` {channel, data} | the other player in the room gets `relay` {channel, data} |
| `gifts` | `gifts` {gifts: [{id, name, data (base64 gift file)}]} |
| `admin` {action, ...} | `result` {ok, message, ...} |

Admin actions: pending, users, approve, deny, ban, unban, kick, set_role {role}, reset_password
{password}, settings, set_auto_approve {value}, set_registration {value}, add_gift {name, data},
remove_gift {id}.

Battles and trades use the game's own peer-to-peer messages; the server only passes them between
the two players in a room (`relay`), so nobody needs to forward ports or share an IP address.

Server messages that can arrive at any time: `notice` {message}, `kicked` {message}, `error` {message}.

## Control service (remote management)

On a VPS, `deploy/setup_manamon_server.sh` runs `python -m manamon_server.control` as the systemd
service. It starts the game server and lets the Manamon Server Manager start, stop, restart and
configure it with the control key (file `control_token`, printed at the end of the setup). It
listens on the `[control]` port (default 9590), remembers whether the server should run (also after
a reboot) and restarts the server if it exits unexpectedly. Messages: control_hello, auth {token},
status, start, stop, restart, log, get_settings, set_settings {name, motd, port, approval, signups}.

## Tests

    .venv\Scripts\python tests\test_server.py
