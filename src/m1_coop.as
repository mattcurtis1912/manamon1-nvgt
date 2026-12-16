// Live co-op story battles (port feature).
//
// A player who wants help opens a co-op room on a server ("Ask for help with story battles" at the
// online communication center) and keeps playing. A helper joins from their own communication
// center and waits. Whenever the asking player starts a tamer battle, the helper's team joins as
// a partner (the story's partner system) and both games run the same battle in lockstep, the way
// the game's own online battles work:
// - each player chooses the moves of their own Manamon; the opponent's AI runs on the asking
//   player's game and its moves are sent to the helper;
// - both games start from the same random state; AI choices, the AI's replacements and
//   experience awards are taken "off the record" (the random state is restored afterwards) so the
//   two games never drift apart;
// - if the helper disconnects mid-battle, their Manamon are taken over by the computer and the
//   battle continues normally.
//
// Control messages (outside battles) travel as relay messages on channel 200: "coop:<kind>:<data>".

const int M1_COOP_CHANNEL = 200;

bool m1_coop_hosting = false;     // asking player: a helper is with us
bool m1_coop_is_host = false;
bool m1_coop_battle = false;      // a co-op battle is running
string m1_coop_peer = "";         // the other player's name

// ---------------------------------------------------------------------------------------------
// Random state guard: keeps AI and experience randomness out of the shared random sequence in
// online battles.

string m1_rng_saved;
int m1_rng_depth = 0;

void m1_rng_guard_begin()
{
	if (fight is null || !fight.is_online_battle()) return;
	if (m1_rng_depth == 0) m1_rng_saved = random_get_state();
	m1_rng_depth++;
}

void m1_rng_guard_end()
{
	if (m1_rng_depth == 0) return;
	m1_rng_depth--;
	if (m1_rng_depth == 0) random_set_state(m1_rng_saved);
}

// The asking player's game sends the AI opponent's replacement choice to the helper.
void m1_coop_send_ai_replacement(battle@ b, tamer@ t, character@ c)
{
	if (!m1_coop_battle || b.online_battle is null || online is null) return;
	online.send_event(0, "newmanamon:" + (c is null ? -1 : get_party_member_index(t.party, c)));
}

// The helper disconnected during a battle: the computer takes over their Manamon.
bool m1_coop_takeover(battle@ b)
{
	if (!m1_coop_battle || !m1_coop_is_host) return false;
	for (uint i = 0; i < b.player_team.length(); i++)
	{
		tamer@ t = b.player_team[i];
		if (!t.foreign_tamer) continue;
		t.foreign_tamer = false;
		for (uint k = 0; k < t.party.length(); k++)
		{
			t.party[k].foreign_battler = false;
			t.party[k].controlled = false;
		}
	}
	@b.online_battle = null;
	m1_coop_battle = false;
	m1_coop_hosting = false;
	speak(m1_coop_peer + " has disconnected. The computer controls their Manamon for the rest of the battle.", false, true, false);
	return true;
}

// Tamers rebuilt from network data must own their Manamon (owner_party/owner_tamer), otherwise
// the battle cannot tell which side they are on (it worked by accident in player-versus-player
// battles, where the received tamer is always the opponent).
tamer@ m1_coop_received_tamer(foreign_battle@ fb, const string&in data)
{
	tamer@ t = fb.deserialize_received_tamer(data);
	for (uint i = 0; i < t.party.length(); i++)
	{
		@t.party[i].owner_party = t.party;
		@t.party[i].owner_tamer = t;
	}
	return t;
}

void m1_coop_log_teams(battle@ b, const string&in who)
{
	string text = who + " battle setup:";
	for (uint i = 0; i < b.player_team.length(); i++)
	{
		tamer@ t = b.player_team[i];
		text += " [ally " + t.name + " allowed " + t.allowed_creatures_on_field + " partners " + t.partners.length() + " party " + t.party.length() + "]";
	}
	for (uint i = 0; i < b.opponent_team.length(); i++)
	{
		tamer@ t = b.opponent_team[i];
		text += " [opponent " + t.name + " allowed " + t.allowed_creatures_on_field + " party " + t.party.length() + "]";
	}
	m1_debug(text);
	m1_flush_logs();
}

// ---------------------------------------------------------------------------------------------
// Control messages

void m1_coop_send(const string&in kind, const string&in data = "")
{
	json_object@ m = m1_msg("relay");
	m["channel"] = M1_COOP_CHANNEL;
	m["data"] = string_base64_encode("coop:" + kind + ":" + data);
	m1_online.send(m);
}

// Takes the next co-op control message of a kind ("" = any). Returns its data via the out
// parameter; the kind is returned.
string m1_coop_take(const string&in want, string&out data)
{
	m1_online.pump();
	for (uint i = 0; i < m1_online.inbox.length(); i++)
	{
		json_object@ o = m1_online.inbox[i];
		if (string(o["type"]) != "relay" || int(o["channel"]) != M1_COOP_CHANNEL) continue;
		string text = string_base64_decode(string(o["data"]));
		if (text.substr(0, 5) != "coop:") continue;
		int sep = text.find(":", 5);
		if (sep < 0) continue;
		string kind = text.substr(5, sep - 5);
		if (want != "" && kind != want) continue;
		data = text.substr(sep + 1);
		m1_online.inbox.remove_at(i);
		return kind;
	}
	data = "";
	return "";
}

string m1_coop_wait(const string&in want, int timeout_ms)
{
	timer t;
	string data;
	while (t.elapsed < timeout_ms)
	{
		if (m1_coop_take(want, data) != "") return data;
		if (!m1_online.connected) return "";
		if (m1_online.take("peer_left") !is null)
		{
			m1_coop_peer_left();
			return "";
		}
		wait(10);
	}
	return "";
}

void m1_coop_peer_left()
{
	if (m1_coop_following) m1_coop_stop_following(false);
	m1_peer_sound_off();
	if (m1_coop_is_host && m1_coop_hosting)
	{
		play_me("partner", true, true, true);
		speak(m1_coop_peer + " has left you.", true, true, false);
	}
	if (m1_coop_helping)
	{
		play_me("partner", true, true, true);
		speak(m1_coop_peer + " is no longer asking for help.", true, true, false);
	}
	m1_coop_hosting = false;
	m1_coop_helping = false;
	m1_peer_map = "";
}

// Called from the server keep-alive while the asking player walks around.
void m1_coop_idle()
{
	if ((!m1_coop_hosting && !m1_coop_helping) || m1_coop_battle) return;
	if (m1_online.take("peer_left") !is null) m1_coop_peer_left();
	if (!m1_online.connected && (m1_coop_hosting || m1_coop_helping))
	{
		if (m1_coop_following) m1_coop_stop_following(false);
		m1_peer_sound_off();
		m1_coop_hosting = false;
		m1_coop_helping = false;
		speak("The connection to the server was lost, so the co-op session has ended.", false, true, false);
	}
}

// Puts a battle's online object into the "already connected" state over the server room.
void m1_coop_prepare_connection(foreign_battle@ fb, bool host, const string&in peer)
{
	wireless_manager@ w = fb.wireless;
	w.reset();
	w.is_server = host;
	w.active = true;
	w.started = true;
	w.allowed_peers = 1;
	w.com.relay = true;
	w.com.hosting = host;
	w.com.joined = !host;
	w.com.pending.resize(0);
	w.add_peer(M1_PEER, peer).server = !host;
	@online = w;
	fb.side = host ? 0 : 1;
}

void m1_coop_end_connection(foreign_battle@ fb)
{
	// keep the server room open for the next battle: no leave_room
	fb.wireless.com.relay = false;
	fb.wireless.active = false;
	@online = null;
	m1_coop_battle = false;
}

// ---------------------------------------------------------------------------------------------
// Asking for help

void m1_coop_ask_for_help()
{
	if (m1_coop_hosting)
	{
		speak(m1_coop_peer + " is already helping you.", true, true, false);
		return;
	}
	m1_server_entry@ e = m1_choose_server("Ask for help on which server?");
	if (e is null || !m1_online_sign_in(e)) return;
	json_object@ m = m1_msg("host_room");
	m["kind"] = "coop";
	m["name"] = m1_online.username + " would like help with story battles";
	json_object@ r = m1_request(m, "room_hosted");
	if (r is null) return;
	speak("Waiting for a helper on " + m1_online.server_name + ". Press Escape to stop waiting.", true, true, false);
	while (true)
	{
		json_object@ j = m1_online.take("peer_joined");
		if (j !is null)
		{
			m1_coop_peer = string(j["name"]);
			m1_coop_hosting = true;
			m1_coop_is_host = true;
			m1_peer_map = "";
			m1_last_sent_pos = "";
			play_me("partner", true, true, true);
			speak(m1_coop_peer + " has joined up with you. They will fight beside you in your tamer battles. Press F6 to hear where they are, and F7 to follow them.", true, true, false);
			return;
		}
		if (backup_keys() || !m1_online.connected)
		{
			m1_online.send(m1_msg("leave_room"));
			speak("You stopped waiting for help.", true, true, false);
			return;
		}
		m1_online_show_notices();
		wait(10);
	}
}

void m1_coop_stop_asking()
{
	if (m1_coop_following) m1_coop_stop_following(false);
	m1_peer_sound_off();
	m1_online.send(m1_msg("leave_room"));
	bool helping = m1_coop_helping;
	m1_coop_hosting = false;
	m1_coop_helping = false;
	speak(helping ? "You stopped helping." : "You are no longer asking for help.", true, true, false);
}

// Hook at the start of battle::start(): a tamer battle runs as a co-op battle when a helper is
// with us. Returns true when the battle was played (as co-op); false lets it start normally.
bool m1_coop_intercept(battle@ b)
{
	if (!m1_coop_hosting || m1_coop_battle || !m1_online.connected) return false;
	if (b.battle_type != 1 || b.online_battle !is null || b.is_recorded_battle()) return false;
	if (b.player_team.length() != 1 || b.player_team[0] !is player) return false;
	if (player.partners.length() > 0) return false;  // a story partner is already with us
	if (b.opponent_team.length() != 1 || b.opponent_team[0].partners.length() > 0)
	{
		speak("This battle has more than one opposing tamer, so you fight it without " + m1_coop_peer + ".", false, true, false);
		return false;
	}
	return m1_coop_run_battle(b, b.opponent_team[0]);
}

bool m1_coop_run_battle(battle@ b, tamer@ opponent)
{
	speak("Calling " + m1_coop_peer + " to help.", false, true, false);
	string data;
	while (m1_coop_take("", data) != "") {}  // drop stale control messages
	m1_coop_send("battle");
	string team = m1_coop_wait("team", 20000);
	if (team == "")
	{
		if (m1_coop_hosting) speak(m1_coop_peer + " did not answer, so you fight this battle alone.", true, true, false);
		return false;
	}
	foreign_battle@ fb = foreign_battle();
	tamer@ helper = m1_coop_received_tamer(fb, team);
	dictionary setup;
	string seed = random_get_state();
	setup.set("seed", seed);
	setup.set("host", fb.get_tamer_data(player));
	setup.set("opponent", fb.get_tamer_data(opponent));
	setup.set("host_allowed", int64(player.allowed_creatures_on_field));
	setup.set("opponent_allowed", int64(opponent.allowed_creatures_on_field));
	setup.set("opponent_original_allowed", int64(opponent.original_allowed_creatures));
	setup.set("bgm", b.bgm);
	setup.set("victory_bgm", b.victory_bgm);
	m1_coop_send("setup", serialize(setup));
	m1_coop_prepare_connection(fb, true, m1_coop_peer);
	player.set_partner(helper, true);
	@b.online_battle = fb;
	m1_coop_battle = true;
	@recorder = battle_recorder();
	recorder.give_tamer(player, 0);
	recorder.give_tamer(helper, 1);
	random_set_state(seed);
	bool inventory = allow_inventory_access;
	allow_inventory_access = false;
	b.start();
	allow_inventory_access = inventory;
	player.remove_partner(helper);
	@recorder = null;
	m1_coop_end_connection(fb);
	return true;
}

// ---------------------------------------------------------------------------------------------
// Helping

void m1_coop_help()
{
	m1_server_entry@ e = m1_choose_server("Help someone on which server?");
	if (e is null || !m1_online_sign_in(e)) return;
	string room;
	while (true)
	{
		json_object@ q = m1_msg("rooms");
		q["kind"] = "coop";
		json_object@ r = m1_request(q, "rooms");
		if (r is null) return;
		json_array@ rooms = r.get_array("rooms");
		menu_reset(false);
		int open = 0;
		for (uint i = 0; i < rooms.length(); i++)
		{
			json_object@ rm = rooms.get_object(i);
			if (bool(rm["full"])) continue;
			menu_add_item(string(rm["name"]), string(rm["id"]) + "|" + string(rm["host"]), false);
			open++;
		}
		menu_add_item("Refresh", "refresh", false);
		int c = menu_run_extended(open == 0 ? "Nobody is asking for help right now. Choose Refresh to look again." : "Players asking for help: " + open + ".", true, 1, true, false, true);
		if (c <= 0) return;
		room = menu_get_item_name(c);
		if (room != "refresh") break;
	}
	int bar = room.find("|");
	string room_id = room.substr(0, bar);
	m1_coop_peer = room.substr(bar + 1);
	json_object@ jm = m1_msg("join_room");
	jm["id"] = room_id;
	json_object@ jr = m1_request(jm, "join_result");
	if (!m1_reply_ok(jr))
	{
		speak(m1_reply_text(jr), true, true, false);
		return;
	}
	m1_coop_is_host = false;
	m1_coop_helping = true;
	m1_peer_map = "";
	m1_last_sent_pos = "";
	play_me("partner", true, true, true);
	speak("You are helping " + m1_coop_peer + ". Keep playing: their tamer battles will call you to fight beside them. Press F6 to hear where they are, and F7 to follow them.", true, true, false);
}

void m1_coop_helper_battle()
{
	heal_all(your_party);
	foreign_battle@ fb = foreign_battle();
	m1_coop_send("team", fb.get_tamer_data(player));
	string raw = m1_coop_wait("setup", 20000);
	if (raw == "") return;
	dictionary@ setup = deserialize(raw);
	if (setup is null) return;
	string seed, host_data, opponent_data, bgm;
	int64 host_allowed = 1, opponent_allowed = 1, opponent_original = 1;
	setup.get("seed", seed);
	setup.get("host", host_data);
	setup.get("opponent", opponent_data);
	setup.get("bgm", bgm);
	string victory_bgm;
	setup.get("victory_bgm", victory_bgm);
	setup.get("host_allowed", host_allowed);
	setup.get("opponent_allowed", opponent_allowed);
	setup.get("opponent_original_allowed", opponent_original);
	tamer@ host = m1_coop_received_tamer(fb, host_data);
	tamer@ opponent = m1_coop_received_tamer(fb, opponent_data);
	host.allowed_creatures_on_field = int(host_allowed);
	opponent.allowed_creatures_on_field = int(opponent_allowed);
	opponent.original_allowed_creatures = int(opponent_original);
	// the same battle as on the asking player's game: their team first, us as their partner
	host.set_partner(player, true);
	battle@ b = battle();
	b.battle_type = 1;
	b.fade_environment = false;
	b.player_team.insert_last(host);
	b.opponent_team.insert_last(opponent);
	b.can_flee = false;
	b.bgm = bgm;
	b.victory_bgm = victory_bgm;
	b.allow_loss = true;
	m1_coop_prepare_connection(fb, false, m1_coop_peer);
	@b.online_battle = fb;
	m1_coop_battle = true;
	@recorder = battle_recorder();
	recorder.give_tamer(host, 0);
	recorder.give_tamer(player, 1);
	int gold = total_gold;
	random_set_state(seed);
	bool inventory = allow_inventory_access;
	allow_inventory_access = false;
	b.start();
	allow_inventory_access = inventory;
	total_gold = gold;  // the prize money belongs to the asking player
	host.remove_partner(player);
	player.temp_partner = false;
	@recorder = null;
	m1_coop_end_connection(fb);
	heal_all(your_party);
	current_map.play_map_music();
}

// ---------------------------------------------------------------------------------------------
// Communication center

void m1_coop_menu()
{
	menu_reset(false);
	if (m1_coop_hosting)
	{
		menu_add_item(m1_coop_peer + " is helping you. Stop asking for help", "stop", false);
	}
	else if (m1_coop_helping)
	{
		menu_add_item("You are helping " + m1_coop_peer + ". Stop helping", "stop", false);
	}
	else
	{
		menu_add_item("Ask for help with story battles", "ask", false);
		menu_add_item("Help another player with their story battles", "help", false);
	}
	menu_add_item("More info", "info", false);
	int c = menu_run_extended("Co-op story battles", true, 1, true, false, true);
	if (c <= 0) return;
	string k = menu_get_item_name(c);
	if (k == "ask") m1_coop_ask_for_help();
	if (k == "stop") m1_coop_stop_asking();
	if (k == "help") m1_coop_help();
	if (k == "info")
	{
		storyline_scroll("Co-op story battles let another player fight beside you, live, through a server.[/]Ask for help here, then keep playing. A helper joins from their own communication center.[/]In your tamer battles, their team joins you as a partner, and each of you chooses the moves of your own Manamon.[/]If your helper disconnects, the computer controls their Manamon until the battle ends.[/]Helpers keep the experience their Manamon earn, and the prize money stays with you.[/]While you play together, you hear each other's footsteps when you are on the same map. Press F6 to hear where the other player is.[/]Press F7 to follow them: you hear the area as they walk it, which is handy when guiding someone over voice chat. Press F7 again to stop and return to where you were.", true, true, false, null);
	}
}

// Replaces the communication center's first question, adding co-op. Returns the original
// choices (1 trading, 2 battles, 3 more info, 4 cancel).
int m1_trading_center_choice()
{
	while (true)
	{
		int c = multiple_choice("How can I help you?", "Online trading[nc]Online battles[nc]Co-op story battles[nc]More Info[nc]Cancel", "question", false, true, true);
		if (c == 3)
		{
			m1_coop_menu();
			continue;
		}
		if (c >= 4) return c - 1;
		return c;
	}
	return 4;
}

// Before an online move is sent, its target positions are recalculated from its actual targets
// (the original kept appending to target_indexes, so a reused turn carried stale positions).
void m1_refresh_target_indexes(turn@ t)
{
	t.target_indexes.resize(0);
	for (uint i = 0; i < t.targets.length(); i++)
	{
		character@ c = t.targets[i];
		if (c is null) continue;
		array<character@>@ side = fight.get_friendly_party(c);
		if (t.action == 4) @side = c.owner_party;
		t.target_indexes.insert_last(get_party_member_index(side, c));
	}
	if (t.target_indexes.length() > 0) t.target_index = t.target_indexes[t.target_indexes.length() - 1];
}

// ---------------------------------------------------------------------------------------------
// Hearing each other and following (while a co-op session is open, outside battles)
//
// Each game sends its position (map, x, y) when it changes. On the same map you hear the other
// player's footsteps where they walk, and a soft "person" sound where they stand. F6 says where
// they are. F7 follows them: your game moves with them, so you hear the area as they walk it.
// While following, your own map does nothing but listen (no walking, events or encounters), and
// when you stop (F7 again) you return to where you were; places you passed through are not added
// to your Pocket Copter, visited maps or return points.

bool m1_coop_helping = false;     // helper side of a session
bool m1_coop_following = false;
string m1_peer_map = "";
int m1_peer_x = -1;
int m1_peer_y = -1;
int m1_peer_slot = -1;
string m1_last_sent_pos = "";
timer m1_pos_timer;

// follow snapshot
string m1_follow_map;
int m1_follow_x, m1_follow_y, m1_follow_facing;
array<datapoint> m1_follow_fly_points;
array<bool> m1_follow_visited;
datapoint m1_follow_death_point;
datapoint m1_follow_no_dungeon;

bool m1_coop_session()
{
	return (m1_coop_hosting || m1_coop_helping) && m1_online.connected;
}

void m1_peer_sound_off()
{
	if (m1_peer_slot >= 0) pool.destroy_sound(m1_peer_slot);
	m1_peer_slot = -1;
}

void m1_peer_sound_update()
{
	if (current_map is null || m1_peer_map != current_map.internal_name || m1_coop_following)
	{
		m1_peer_sound_off();
		return;
	}
	if (m1_peer_slot >= 0 && pool.sound_is_playing(m1_peer_slot))
	{
		pool.update_sound_2d(m1_peer_slot, m1_peer_x, m1_peer_y);
		return;
	}
	m1_peer_slot = pool.play_extended_2d("sounds/interacts/person.wav", xpos, ypos, m1_peer_x, m1_peer_y, 0, 0, 0, 0, true, 0.0, 0.0f, -6.0f, 1.12e+02f, false);
}

void m1_coop_send_position()
{
	if (current_map is null || m1_coop_following) return;
	string pos = current_map.internal_name + "|" + xpos + "|" + ypos;
	if (pos == m1_last_sent_pos || m1_pos_timer.elapsed < 100) return;
	m1_last_sent_pos = pos;
	m1_pos_timer.restart();
	m1_coop_send("pos", pos);
}

void m1_coop_on_position(const string&in data)
{
	array<string>@ parts = string_split(data, "|", true);
	if (parts.length() != 3) return;
	string mp = parts[0];
	int x = int(string_to_number(parts[1]));
	int y = int(string_to_number(parts[2]));
	bool moved = mp == m1_peer_map && (x != m1_peer_x || y != m1_peer_y);
	m1_peer_map = mp;
	m1_peer_x = x;
	m1_peer_y = y;
	if (m1_coop_following)
	{
		m1_follow_move_to_peer();
		return;
	}
	if (current_map !is null && mp == current_map.internal_name && moved)
	{
		play_footstep(x, y, false);
	}
	m1_peer_sound_update();
}

string m1_direction_text(int dx, int dy)
{
	array<string> bits;
	if (dy > 0) bits.insert_last(dy + " north");
	if (dy < 0) bits.insert_last((-dy) + " south");
	if (dx > 0) bits.insert_last(dx + " east");
	if (dx < 0) bits.insert_last((-dx) + " west");
	if (bits.length() == 0) return "right where you are";
	return join(bits, " and ") + " of you";
}

void m1_coop_where_is_peer()
{
	if (m1_peer_map == "")
	{
		speak("No position from " + m1_coop_peer + " yet.", true, true, false);
		return;
	}
	map@ m = map_from_name(m1_peer_map);
	string place = m is null ? m1_peer_map : m.name;
	if (m1_coop_following)
	{
		speak("Following " + m1_coop_peer + " in " + place + ". Press F7 to stop.", true, true, false);
		return;
	}
	if (current_map !is null && m1_peer_map == current_map.internal_name)
	{
		speak(m1_coop_peer + " is " + m1_direction_text(m1_peer_x - xpos, m1_peer_y - ypos) + ".", true, true, false);
		return;
	}
	speak(m1_coop_peer + " is in " + place + ".", true, true, false);
}

void m1_follow_move_to_peer()
{
	if (m1_peer_map == "" || current_map is null) return;
	if (m1_peer_map != current_map.internal_name)
	{
		map@ m = map_from_name(m1_peer_map);
		if (m is null) return;
		current_map.exit_map();
		m.enter_map(m1_peer_x, m1_peer_y);
		update();
		speak(m.name, false, true, true);
		return;
	}
	if (xpos == m1_peer_x && ypos == m1_peer_y) return;
	move_player(m1_peer_x, m1_peer_y);
	play_footstep(xpos, ypos, true);
	update();
}

void m1_coop_start_following()
{
	if (m1_peer_map == "")
	{
		speak("No position from " + m1_coop_peer + " yet. They need to move first.", true, true, false);
		return;
	}
	m1_follow_map = current_map.internal_name;
	m1_follow_x = xpos;
	m1_follow_y = ypos;
	m1_follow_facing = facing;
	m1_follow_fly_points = fly_points;
	m1_follow_visited.resize(world.length());
	for (uint i = 0; i < world.length(); i++) m1_follow_visited[i] = world[i].visited;
	m1_follow_death_point = death_point;
	m1_follow_no_dungeon = no_dungeon;
	m1_coop_following = true;
	m1_peer_sound_off();
	speak("Following " + m1_coop_peer + ". You hear what they hear as they walk. Press F7 to stop and return.", true, true, false);
	m1_follow_move_to_peer();
}

void m1_coop_stop_following(bool announce = true)
{
	if (!m1_coop_following) return;
	m1_coop_following = false;
	map@ home = map_from_name(m1_follow_map);
	if (home !is null)
	{
		if (current_map !is home)
		{
			current_map.exit_map();
			home.enter_map(m1_follow_x, m1_follow_y);
		}
		else
		{
			move_player(m1_follow_x, m1_follow_y);
		}
	}
	facing = m1_follow_facing;
	fly_points = m1_follow_fly_points;
	for (uint i = 0; i < world.length() && i < m1_follow_visited.length(); i++) world[i].visited = m1_follow_visited[i];
	death_point = m1_follow_death_point;
	no_dungeon = m1_follow_no_dungeon;
	update();
	m1_last_sent_pos = "";
	if (announce) speak("You stopped following and are back where you were.", true, true, false);
}

// Called every frame of the map loop.
void m1_coop_frame()
{
	if (!m1_coop_session())
	{
		if (m1_coop_following) m1_coop_stop_following(false);
		m1_peer_sound_off();
		return;
	}
	string data;
	while (true)
	{
		string kind = m1_coop_take("", data);
		if (kind == "") break;
		if (kind == "pos") m1_coop_on_position(data);
		else if (kind == "battle" && m1_coop_helping)
		{
			m1_peer_sound_off();
			m1_coop_helper_battle();
			m1_peer_sound_update();
		}
	}
	if (m1_key_pressed(KEY_F6)) m1_coop_where_is_peer();
	if (m1_key_pressed(KEY_F7))
	{
		if (m1_coop_following) m1_coop_stop_following();
		else m1_coop_start_following();
	}
	m1_coop_send_position();
	if (!m1_coop_following && m1_peer_slot >= 0 && !pool.sound_is_playing(m1_peer_slot)) m1_peer_sound_update();
}

// While following, the map does nothing but listen. Returns true when it handled the frame.
bool m1_coop_spectate_frame()
{
	if (!m1_coop_following) return false;
	m1_coop_frame();
	waiting(true, true);
	return true;
}
