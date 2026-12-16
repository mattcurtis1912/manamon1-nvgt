// Port options and features that are not part of the original game.
//
// Options are stored with the game's own settings (settings.dat) by small patches in
// serialize_options / deserialize_options (see src/patches.json).

// ---------------------------------------------------------------------------------------------
// Puzzles option (like "puzzles_enabled" in the Manamon 2 NVGT port).
// On (default): the original puzzles. Off: pushing a puzzle object solves its puzzle:
// - a box or boulder on a map with an unsolved switch goes onto the nearest switch, and the
//   switch's own event runs (teleporters, falling trees, story battles stay exactly as written);
// - letter tablets line up to form their word, and the word's own event runs;
// - a box or boulder that only blocks a path is moved out of the way (it returns when you leave
//   the area, like a box you pushed yourself).

bool m1_puzzles_enabled = true;

void m1_port_options_save(dictionary@ d)
{
	d.set("puzzles_enabled", m1_puzzles_enabled);
	d.set("obtain_perfect_manamon", m1_obtain_perfect);
}

void m1_port_options_load(dictionary@ d)
{
	if (d is null) return;
	bool b;
	if (d.get("puzzles_enabled", b)) m1_puzzles_enabled = b;
	if (d.get("obtain_perfect_manamon", b)) m1_obtain_perfect = b;
}

void m1_toggle_puzzles()
{
	m1_puzzles_enabled = !m1_puzzles_enabled;
	if (m1_puzzles_enabled)
	{
		speak("Puzzles turned on. You solve puzzles yourself.", true, true, false);
	}
	else
	{
		speak("Puzzles turned off. Pushing a puzzle object solves its puzzle for you.", true, true, false);
	}
}

string m1_puzzles_menu_label()
{
	return "Puzzles, currently " + on_or_off(m1_puzzles_enabled) + ". When off, pushing a puzzle object solves the puzzle";
}

int m1_distance(interact@ a, interact@ b)
{
	return abs(a.x - b.x) + abs(a.y - b.y);
}

// Called from movable_interact::act and letter_tablet::act when puzzles are off.
// Returns true when the push was handled here.
bool m1_auto_solve_push(movable_interact@ obj)
{
	if (m1_puzzles_enabled || obj is null || current_map is null) return false;
	if (obj.type == 33)
	{
		return m1_auto_solve_word(cast<letter_tablet>(obj));
	}
	// Unsolved switches on this map. Each switch is matched with its nearest box, so maps with
	// several boxes and switches pair them up sensibly.
	array<interact@>@ all = current_map.interacts;
	interact@ best;
	int best_distance = 0;
	for (uint i = 0; i < all.length(); i++)
	{
		interact@ sw = all[i];
		if (sw is null || sw.type != 32 || !sw.is_active()) continue;
		if (m1_nearest_box(sw) !is obj) continue;
		int d = m1_distance(obj, sw);
		if (best is null || d < best_distance)
		{
			@best = sw;
			best_distance = d;
		}
	}
	if (best is null)
	{
		// The switch near another box may be the only one left: fall back to any unsolved switch.
		for (uint i = 0; i < all.length(); i++)
		{
			interact@ sw = all[i];
			if (sw is null || sw.type != 32 || !sw.is_active()) continue;
			int d = m1_distance(obj, sw);
			if (best is null || d < best_distance)
			{
				@best = sw;
				best_distance = d;
			}
		}
	}
	if (best !is null)
	{
		obj.move(best.x, best.y);
		obj.play_push_sound();
		speak("Puzzle solved.", true, true, false);
		best.impact(obj);
		obj.check_events();
		return true;
	}
	obj.play_push_sound();
	obj.set_inactive();
	speak("Moved out of your way.", true, true, false);
	return true;
}

interact@ m1_nearest_box(interact@ sw)
{
	array<interact@>@ all = current_map.interacts;
	interact@ best;
	int best_distance = 0;
	for (uint i = 0; i < all.length(); i++)
	{
		interact@ b = all[i];
		if (b is null || b.type != 24 || !b.is_active()) continue;
		int d = m1_distance(b, sw);
		if (best is null || d < best_distance)
		{
			@best = b;
			best_distance = d;
		}
	}
	return best;
}

// The root tablet carries the word and its event; the others point at it with root_slot.
letter_tablet@ m1_word_root(letter_tablet@ t)
{
	if (t.root_slot <= -1) return t;
	return cast<letter_tablet>(global_interacts[t.root_slot]);
}

bool m1_tile_free_for_tablet(int x, int y, array<letter_tablet@>@ word_tablets)
{
	if (x < 0 || y < 0) return false;
	if (solid_tile_in_location(x, y, false, -1, -1)) return false;
	if (x == xpos && y == ypos) return false;
	array<interact@>@ all = current_map.interacts;
	for (uint i = 0; i < all.length(); i++)
	{
		interact@ o = all[i];
		if (o is null || !o.is_active()) continue;
		bool ours = false;
		for (uint j = 0; j < word_tablets.length(); j++)
		{
			if (o is word_tablets[j]) ours = true;
		}
		if (ours) continue;
		int orx = o.rx < 0 ? o.x : o.rx;
		int oby = o.by < 0 ? o.y : o.by;
		if (x >= o.x && x <= orx && y >= oby && y <= o.y) return false;
	}
	return true;
}

bool m1_auto_solve_word(letter_tablet@ t)
{
	if (t is null) return false;
	letter_tablet@ root = m1_word_root(t);
	if (root is null || root.desired_word == "") return false;
	if (root.currently_forming_word) return false;
	string word = root.desired_word;
	// Collect the tablets of this word in word order.
	array<letter_tablet@> tablets;
	tablets.insert_last(root);
	array<interact@>@ all = current_map.interacts;
	for (uint i = 1; i < word.length(); i++)
	{
		letter_tablet@ found;
		for (uint j = 0; j < all.length(); j++)
		{
			if (all[j] is null || all[j].type != 33) continue;
			letter_tablet@ lt = cast<letter_tablet>(all[j]);
			if (lt is root || lt.root_slot <= -1) continue;
			if (global_interacts[lt.root_slot] !is root) continue;
			if (lt.letter != word.substr(i, 1)) continue;
			bool used = false;
			for (uint k = 0; k < tablets.length(); k++)
			{
				if (tablets[k] is lt) used = true;
			}
			if (used) continue;
			@found = lt;
			break;
		}
		if (found is null) return false;
		tablets.insert_last(found);
	}
	// Find a straight free line from the root tablet for the remaining letters.
	array<int> dxs = {1, -1, 0, 0};
	array<int> dys = {0, 0, 1, -1};
	int use_dir = -1;
	for (uint d = 0; d < 4 && use_dir < 0; d++)
	{
		bool ok = true;
		for (uint i = 1; i < tablets.length(); i++)
		{
			if (!m1_tile_free_for_tablet(root.x + dxs[d] * i, root.y + dys[d] * i, tablets))
			{
				ok = false;
				break;
			}
		}
		if (ok) use_dir = d;
	}
	if (use_dir < 0)
	{
		// Very tight room: line the tablets up anyway; they return to place when you leave.
		use_dir = 0;
	}
	for (uint i = 1; i < tablets.length(); i++)
	{
		tablets[i].move(root.x + dxs[use_dir] * i, root.y + dys[use_dir] * i);
	}
	t.play_push_sound();
	speak("The tablets spell " + word + ". Puzzle solved.", true, true, false);
	root.handle_forming_word();
	return true;
}

// ---------------------------------------------------------------------------------------------
// Menu type-ahead (like the Manamon 2 port): type the start of an item's name to jump to it.
// Typing the same letter again moves to the next item starting with it; letters typed within a
// second of each other search for the longer text. Only in menus without letter hotkeys (not the
// Manapedia, party, item, skill or shop lists, and not menus with letter shortcuts).

string m1_type_buffer = "";
timer m1_type_timer;
timer m1_type_seen;

bool m1_menu_has_letter_hotkeys(dynamic_menu@ m, int count)
{
	if (menu_manapedia || menu_focus_character !is null || menu_focus_party !is null || menu_focus_item_list !is null || menu_focus_skills !is null || menu_focus_shop !is null) return true;
	for (int i = 0; i < count; i++)
	{
		array<int>@ keys = m.item_list[i].key_shortcut;
		for (uint k = 0; k < keys.length(); k++)
		{
			if (keys[k] >= KEY_A && keys[k] <= KEY_Z) return true;
		}
	}
	return false;
}

bool m1_menu_type_ahead(dynamic_menu@ m, int count)
{
	// Ctrl+Up / Ctrl+Down: jump 20 items (all menus).
	if (count > 0 && control_keys_down())
	{
		int jump = 0;
		if (m1_key_pressed(KEY_UP)) jump = -20;
		else if (m1_key_pressed(KEY_DOWN)) jump = 20;
		if (jump != 0)
		{
			int target = m.menu_position + jump;
			if (target < 1) target = 1;
			if (target > count) target = count;
			if (target == m.menu_position) return false;
			m.menu_position = target;
			return true;
		}
	}
	// Text typed while no menu was polling (walking around, a previous screen) is discarded.
	bool fresh = m1_type_seen.elapsed > 300;
	m1_type_seen.restart();
	string typed = get_characters();
	if (fresh || typed == "" || count <= 0) return false;
	if (m1_menu_has_letter_hotkeys(m, count)) return false;
	typed = typed.lower();
	if (m1_type_timer.elapsed > 1000) m1_type_buffer = "";
	m1_type_timer.restart();
	for (uint i = 0; i < typed.length(); i++)
	{
		string c = typed.substr(i, 1);
		if (c == " " && m1_type_buffer == "") continue;
		m1_type_buffer += c;
	}
	if (m1_type_buffer == "") return false;
	// Repeating one letter cycles through items starting with that letter.
	bool same_letter = true;
	for (uint i = 1; i < m1_type_buffer.length(); i++)
	{
		if (m1_type_buffer.substr(i, 1) != m1_type_buffer.substr(0, 1)) same_letter = false;
	}
	string needle = same_letter ? m1_type_buffer.substr(0, 1) : m1_type_buffer;
	int start = m.menu_position; // 1-based current item; search from the item after it
	if (!same_letter) start = m.menu_position - 1;
	for (int n = 0; n < count; n++)
	{
		int idx = (start + n) % count;
		if (idx < 0) idx += count;
		string option = m.item_list[idx].option.lower();
		if (option.substr(0, needle.length()) == needle)
		{
			if (idx + 1 == m.menu_position) return false;
			m.menu_position = idx + 1;
			return true;
		}
	}
	return false;
}

// ---------------------------------------------------------------------------------------------
// Obtain perfect Manamon (like the Manamon 2 port; off by default): every Manamon you receive
// (caught, given, gifted) is born with perfect potential in every stat (variation 40, what the
// stat judge calls "perfect"). Manamon you already own and Manamon received in trades keep theirs.

bool m1_obtain_perfect = false;

void m1_toggle_obtain_perfect()
{
	m1_obtain_perfect = !m1_obtain_perfect;
	speak(m1_obtain_perfect ? "Manamon you obtain from now on have perfect stats." : "Manamon you obtain have normal, random stats.", true, true, false);
}

void m1_make_perfect(character@ c)
{
	if (c is null) return;
	for (uint i = 0; i < c.stat.length(); i++)
	{
		internal_stat@ s = c.stat[i];
		if (s is null || s.battle_stat) continue;
		double old_base = s.base;
		s.variation = double(max_variation);
		s.calculate_stat(c.level, true);
		if (s.current >= old_base) s.current = s.base;
	}
}

// ---------------------------------------------------------------------------------------------
// Menus reopen on the item chosen last time (like the Manamon 2 port), remembered per menu title.
// Not for Yes/No questions (their default, often No, is deliberate) or when the game asks for a
// particular starting item.

dictionary m1_menu_memory;

bool m1_menu_is_question()
{
	for (uint i = 0; i < menu.item_list.length(); i++)
	{
		string o = menu.item_list[i].option;
		if (o == "Yes" || o == "No") return true;
	}
	return false;
}

int m1_menu_start_position(const string&in title, int requested)
{
	if (requested != 1 || title == "" || m1_menu_is_question()) return requested;
	int64 pos = 0;
	if (!m1_menu_memory.get(title, pos)) return requested;
	if (pos < 1 || pos > int64(menu.item_list.length())) return requested;
	return int(pos);
}

void m1_menu_remember(const string&in title, int result)
{
	if (result <= 0 || title == "" || m1_menu_is_question()) return;
	if (result <= int(menu.item_list.length()) && menu.item_list[result - 1].option == "Cancel") return;
	m1_menu_memory.set(title, int64(result));
}

// ---------------------------------------------------------------------------------------------
// Debug panel: hidden items on the current map (like "See all hidden items" in the Manamon 2
// port's advanced menu). Items lying on the map can be walked to directly.

string m1_treasure_name(collect@ item, int gold)
{
	if (item !is null) return item.get_name();
	if (gold > 0) return gold + " gold";
	return "";
}

void m1_hidden_items_menu()
{
	if (current_map is null) return;
	array<string> texts;
	array<int> xs;
	array<int> ys;
	array<bool> walkable;
	for (uint i = 0; i < current_map.interacts.length(); i++)
	{
		interact@ o = current_map.interacts[i];
		if (o is null || !o.is_active()) continue;
		if (o.type == 20 && o.hidden)
		{
			chest@ c = cast<chest>(o);
			string name = m1_treasure_name(c.treasure, c.gold);
			if (name == "") continue;
			texts.insert_last(name + ", lying hidden at x " + o.x + ", y " + o.y);
			xs.insert_last(o.x);
			ys.insert_last(o.y);
			walkable.insert_last(true);
			continue;
		}
		int mode = int(o.mode);
		if (mode < 0 || mode >= int(o.hidden_items.length()) || o.hidden_items[mode] is null) continue;
		hidden_object@ h = o.hidden_items[mode];
		for (uint k = 0; k < h.items.length(); k++)
		{
			string name = m1_treasure_name(h.items[k].item, h.items[k].gold);
			if (name == "") continue;
			string where = o.sound_file != "" ? o.sound_file : "an object";
			texts.insert_last(name + ", found by examining " + string_replace(where, "_", " ", true) + " at x " + o.x + ", y " + o.y);
			xs.insert_last(o.x);
			ys.insert_last(o.y);
			walkable.insert_last(false);
		}
	}
	if (texts.length() == 0)
	{
		speak("There are no hidden items left on " + current_map.name + ".", true, true, false);
		return;
	}
	menu_reset(false);
	for (uint i = 0; i < texts.length(); i++) menu_add_item(texts[i], "h" + i, false);
	int c = menu_run_extended("Hidden items on " + current_map.name + ": " + texts.length() + ". Choose one lying on the map to go to it.", true, 1, true, false, true);
	if (c <= 0) return;
	if (!walkable[c - 1])
	{
		speak("Walk up to the object at x " + xs[c - 1] + ", y " + ys[c - 1] + " and examine it.", true, true, false);
		return;
	}
	teleport(xs[c - 1], ys[c - 1], current_map, "", true, 0, null);
	speak("You are standing on it. Press Enter to pick it up.", true, true, false);
}

// ---------------------------------------------------------------------------------------------
// Debug panel: obtain any Manamon, set walking speed (from the Manamon 2 port's advanced menu)

void m1_obtain_manamon_menu()
{
	menu_reset(false);
	array<int> types;
	for (uint i = 0; i < manamon_table.length(); i++)
	{
		character@ c = create_manamon(i);
		if (c is null || c.name == "") continue;
		types.insert_last(i);
		menu_add_item(c.name + ", number " + i, "m" + i, false);
	}
	int pick = menu_run_extended("Obtain which Manamon? " + types.length() + " species.", true, 1, true, false, true);
	if (pick <= 0) return;
	string lv = input_box("Level", "Level, 1 to 100. Leave blank for 5.");
	int level = lv == "" ? 5 : int(string_to_number(lv));
	if (level < 1 || level > 100)
	{
		speak("Levels go from 1 to 100.", true, true, false);
		return;
	}
	character@ c = create_manamon(types[pick - 1]);
	c.set_level(level, false, false);
	heal_character(c);
	obtain_creature(c);
}

void m1_walking_speed_menu()
{
	array<int> speeds = {250, 200, 150, 120, 100};
	array<string> names = {"Normal", "A little faster", "Faster", "Very fast", "Fastest"};
	menu_reset(false);
	for (uint i = 0; i < speeds.length(); i++)
	{
		menu_add_item(names[i] + ", " + speeds[i] + " milliseconds per step" + (current_walking_speed == speeds[i] ? ", current" : ""), "s" + i, false);
	}
	int c = menu_run_extended("Walking speed (until the game is reloaded)", true, 1, true, false, true);
	if (c <= 0) return;
	current_walking_speed = speeds[c - 1];
	speak("Walking speed set to " + names[c - 1] + ".", true, true, false);
}

// ---------------------------------------------------------------------------------------------
// Opening Manamon order (like the Manamon 2 port): when a battle sends out several of your
// Manamon at once and more are healthy than there are places, you choose them in order. Fainted
// and already chosen Manamon are not offered; a sole remaining choice is filled automatically;
// Escape keeps the original order. Online battles and recording playback stay automatic.

int m1_choose_opener(tamer@ t, array<int>@ chosen, int nth)
{
	int fallback = get_first_alive(t.party, nth);
	if (t !is player || t.allowed_creatures_on_field <= 1) return fallback;
	if (recorder.playing) return fallback;
	if (fight !is null && fight.is_online_battle()) return fallback;
	array<int> options;
	int alive = 0;
	for (uint i = 0; i < t.party.length(); i++)
	{
		if (t.party[i] is null || t.party[i].is_dead()) continue;
		alive++;
		if (chosen.find(i) >= 0) continue;
		options.insert_last(i);
	}
	if (alive <= t.allowed_creatures_on_field || options.length() == 0) return fallback;
	if (options.length() == 1) return options[0];
	// once the player escaped for this battle, keep the original order for the rest
	if (m1_opener_escaped && chosen.length() > 0) return options[0];
	m1_opener_escaped = false;
	menu_reset(false);
	for (uint i = 0; i < options.length(); i++)
	{
		character@ c = t.party[options[i]];
		menu_add_item(c.display_name + ", level " + c.level + ", " + int(c.stat[0].current) + " of " + int(c.stat[0].base) + " health", "o" + i, false);
	}
	int pick = menu_run_extended("Choose opening Manamon " + nth + " of " + t.allowed_creatures_on_field + ".", true, 1, true, false, true);
	if (pick <= 0)
	{
		m1_opener_escaped = true;
		return options[0];
	}
	return options[pick - 1];
}

bool m1_opener_escaped = false;

// ---------------------------------------------------------------------------------------------
// Warping safely: after a debug warp, if the player is boxed in (walls, solid objects, deep
// water), move them to the nearest open spot with room to walk.

bool m1_tile_open(int x, int y)
{
	if (current_map is null || x < 0 || y < 0 || x >= current_map.level_width || y >= current_map.level_height) return false;
	if (x >= int(current_map.world.length()) || y >= int(current_map.world[x].length())) return false;
	if (current_map.world[x][y] is null) return false;
	if (current_map.world[x][y].id == 27) return false;  // deep water needs swimming
	if (solid_tile_in_location(x, y, false, -1, -1)) return false;
	for (uint i = 0; i < current_map.interacts.length(); i++)
	{
		interact@ o = current_map.interacts[i];
		if (o is null || !o.active || !o.solid) continue;
		int orx = o.rx < 0 ? o.x : o.rx;
		int oby = o.by < 0 ? o.y : o.by;
		if (x >= o.x && x <= orx && y >= oby && y <= o.y) return false;
	}
	return true;
}

// Counts open tiles reachable from (x, y), stopping at limit.
int m1_open_area(int x, int y, int limit)
{
	if (!m1_tile_open(x, y)) return 0;
	array<int> qx = {x};
	array<int> qy = {y};
	dictionary seen;
	seen.set(x + "," + y, true);
	uint head = 0;
	while (head < qx.length() && int(qx.length()) < limit)
	{
		int cx = qx[head], cy = qy[head];
		head++;
		array<int> dx = {1, -1, 0, 0};
		array<int> dy = {0, 0, 1, -1};
		for (uint d = 0; d < 4; d++)
		{
			int nx = cx + dx[d], ny = cy + dy[d];
			string k = nx + "," + ny;
			if (seen.exists(k) || !m1_tile_open(nx, ny)) continue;
			seen.set(k, true);
			qx.insert_last(nx);
			qy.insert_last(ny);
		}
	}
	return qx.length();
}

void m1_unstick_player()
{
	if (current_map is null) return;
	const int room = 10;
	if (m1_open_area(xpos, ypos, room) >= room) return;
	int w = current_map.level_width, h = current_map.level_height;
	int maxr = w > h ? w : h;
	for (int r = 1; r <= maxr; r++)
	{
		for (int dx = -r; dx <= r; dx++)
		{
			for (int dy = -r; dy <= r; dy++)
			{
				if (abs(dx) != r && abs(dy) != r) continue;  // only the ring at distance r
				int nx = xpos + dx, ny = ypos + dy;
				if (m1_open_area(nx, ny, room) >= room)
				{
					move_player(nx, ny);
					update();
					speak("That spot was closed in, so you were moved to x " + nx + ", y " + ny + ", where you can walk.", true, true, false);
					return;
				}
			}
		}
	}
}
