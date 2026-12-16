# Manamon 1 NVGT port: feature plan

Goal: the original Manamon 1 (story, inventory and everything else unchanged), with fewer bugs,
custom server support, and the quality-of-life features of the Manamon 2 NVGT port.

## Done
- Decompiled the original game and runs it under NVGT; demo/registration removed
- Own save folder (%APPDATA%/Manamon 1 NVGT); original saves untouched
- Screen reader by default, "not recommended" warning removed; SAPI 5 through native/m1sapi
- BGT data formats (sound pack, room maps, tamer data) converted or read natively

## From the Manamon 2 port (changelog in C:\Program Files\Manamon 2\changelog.txt)
Saves
- [x] Three independent save slots: New Game picks a slot, Load Game lists occupied slots (src/m1_slots.as)
- [x] Delete a slot from Load Game (Delete key, confirmation; No selected by default; kept as .deleted)
- [x] Import original Manamon 1 saves (data.dat) into a slot (BGT save crypto in bgt_m1_compat.nvgt)
- [~] Backups: previous save kept as .bak on every save; no hourly backups or restore points yet

Menus
- [x] Type letters to jump to a menu item (menus without letter hotkeys); Alt+letter not needed yet
- [x] Ctrl+Up/Down jumps 20 items
- [x] Focus returns to the chosen item when a menu reopens (not Yes/No questions or Cancel)
- [ ] Menus announce their purpose and title
- [ ] New menu sounds (option to use the legacy sounds)
- [ ] Number fields start with the current value selected

Gameplay options
- [x] Puzzles option (M2: puzzles_enabled). Off: pushing a box/boulder puts it on its switch and runs
  the switch event; pushing a letter tablet forms the word and runs its event; path-blocking boxes move
  aside (src/m1_port.as)
- [x] Escape in the main battle menu: already disabled in Manamon 1 (no turn lost)
- [x] Obtain perfect Manamon option (off by default)
- [x] Choose opening Manamon order for multi-battler battles
- [x] See all hidden items (F1 debug panel)
- [x] Pocket Copter indoors: already allowed in Manamon 1 (only dungeons and Master Stadium rooms blocked)
- [-] Complete trade-only Manapedia entries: Manamon 1 has no trade-only Manamon
- [x] Press N on an item for its description (already in Manamon 1; keys fixed)
- [ ] Realistic item names (optional; check whether wanted for M1)

Audio and speech
- [x] Page Up/Down music volume, Shift = master (already in Manamon 1); Ctrl = ambience not added
- [-] HRTF world audio: not wanted (user)
- [x] Storyline text auto-scroll with a screen reader (screen_reader_is_speaking)
- [ ] ZDSR support

Advanced (F1) menu
- [x] F1 debug panel: obtain Manamon, walking speed, levels, items, gold, warp, hidden items (no coin-sized copter)

Languages
- [ ] Spanish (and possibly Romanian) translations (only if M1 text is available)

## Port extras
- [x] Replay a story moment (src/m1_story.as): checkpoints recorded the first time each of the 173
  story events starts; File menu lists them in story order; shared checkpoints can ship in game/story/
- [ ] Record a full set of story checkpoints to ship with the game (needs one complete playthrough)

## Custom server (based on E:\PlayPalace11\server)
Manamon 1's own online play is peer-to-peer (Host room / Join room by IP, ENet). The server (server/)
adds accounts and rooms and relays the game's own battle/trade messages, so no port forwarding.
- [x] Server: accounts (argon2), roles, approval, rooms + relay, gifts, admin actions; tests pass
- [x] Client: server list (Add server), sign up / log in, File menu > Online servers (src/m1_online.as)
- [x] Client: m1_network replaces the game's network; communication center offers server or direct IP
- [x] Client: unknown gifts from the server; admin menu (approvals, accounts, roles, settings, gifts)
- [ ] Two-player test of a full trade and battle through a server (needs two copies of the game)
- [x] Decentralised: anyone hosts; in-game server list with Add server (name, host, port)
- [x] Roles: owner, admin, user; self sign-up with optional manual approval
- [x] Unknown gifts served by the server
- [x] Online battles and trades (through server rooms or direct IP)
- [x] Live co-op story battles (src/m1_coop.as): helper joins as partner, lockstep battle, AI and exp off the shared random sequence, computer takes over on disconnect; verified with two headless games
- [x] Co-op: hear each other on the same map (footsteps, position sound, F6 where), F7 follow (listen-only, returns you and undoes visited/fly points)

## Known issues to watch
- Sound effects going silent in long sessions (one file at a time: bagmove, end, save, get_item,
  wall). Worked around by loading sounds from memory (m1_sound_load in bgt_m1_compat.nvgt) so no
  sound shares NVGT's cached data; failures are still logged as "se RETRY" in m1_debug.log
- "Load complete" voice loses its first word on every launch (M2 port fixed "truncated sounds"
  in 1.3.7.8); temporary logging is in src/patches.json (DEBUG entries; remove when fixed)
