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
}

void m1_port_options_load(dictionary@ d)
{
	if (d is null) return;
	bool b;
	if (d.get("puzzles_enabled", b)) m1_puzzles_enabled = b;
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
