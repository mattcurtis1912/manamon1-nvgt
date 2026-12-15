// Story replay for the Manamon 1 NVGT port.
//
// Manamon 1 keeps its story progress in hundreds of separate places (every character's mode,
// doors, defeated tamers, items), so a story point cannot be rebuilt from scratch. Instead the
// port records a checkpoint the first time each story moment starts: the decompiler puts
// m1_story_checkpoint(p0, "<event>", "<label>") at the start of every story event function
// (one that shows a scene or starts a story battle).
//
// A checkpoint is the whole game state just before the event, stored as two files in
// <save folder>/story/: <event>.m1info (label, map, play time, the interact the event belongs to)
// and <event>.m1story (the compressed save). Checkpoints in a "story" folder next to the game are
// shared ones (for example a set recorded in a full playthrough) and are listed too.
//
// File menu > Replay a story moment: pick a moment and a slot; the game loads the checkpoint
// into that slot and plays the event right away.

int m1_pending_story_interact = -1;
string m1_pending_story_event = "";

string m1_story_user_dir()
{
	return save_directory + "story/";
}

string m1_story_shared_dir()
{
	return cwdir() + "/story/";
}

void m1_story_checkpoint(interact@ who, const string&in event_name, const string&in label)
{
	if (current_map is null || battle_in_progress()) return;
	string base = m1_story_user_dir() + event_name;
	if (file_exists(base + ".m1info")) return;
	if (file_exists(m1_story_shared_dir() + event_name + ".m1info")) return;
	try
	{
		int index = -1;
		if (who !is null)
		{
			for (uint i = 0; i < global_interacts.length(); i++)
			{
				if (global_interacts[i] is who)
				{
					index = i;
					break;
				}
			}
		}
		string snapshot = string_deflate(serialize(serialize_all()), 6);
		dictionary info;
		info.set("event", event_name);
		info.set("label", label);
		info.set("map", current_map.name);
		info.set("interact", int64(index));
		info.set("gametime", int64(gametime));
		directory_create(string_trim_right(m1_story_user_dir(), 1));
		file f;
		if (!f.open(base + ".m1story", "wb")) return;
		f.write(snapshot);
		f.close();
		file g;
		if (!g.open(base + ".m1info", "wb")) return;
		g.write(serialize(info));
		g.close();
	}
	catch
	{
		m1_debug("story checkpoint " + event_name + " failed: " + get_exception_info());
	}
}

class m1_story_moment
{
	string event_name;
	string label;
	string map_name;
	int interact_index = -1;
	int64 gametime = 0;
	string folder;
}

void m1_story_scan(const string&in folder, array<m1_story_moment@>@ list)
{
	array<string>@ files = find_files(folder + "*.m1info");
	if (files is null) return;
	for (uint i = 0; i < files.length(); i++)
	{
		file f;
		if (!f.open(folder + files[i], "rb")) continue;
		string raw = f.read();
		f.close();
		dictionary@ d = deserialize(raw);
		if (d is null) continue;
		m1_story_moment m;
		d.get("event", m.event_name);
		d.get("label", m.label);
		d.get("map", m.map_name);
		int64 idx = -1;
		d.get("interact", idx);
		m.interact_index = int(idx);
		d.get("gametime", m.gametime);
		m.folder = folder;
		if (m.event_name == "") continue;
		bool dup = false;
		for (uint j = 0; j < list.length(); j++)
		{
			if (list[j].event_name == m.event_name) dup = true;
		}
		if (!dup) list.insert_last(m);
	}
}

array<m1_story_moment@>@ m1_story_moments()
{
	array<m1_story_moment@> list;
	m1_story_scan(m1_story_shared_dir(), list);
	m1_story_scan(m1_story_user_dir(), list);
	// story order: by play time when the moment was reached
	for (uint i = 1; i < list.length(); i++)
	{
		m1_story_moment@ m = list[i];
		int j = int(i) - 1;
		while (j >= 0 && list[j].gametime > m.gametime)
		{
			@list[j + 1] = list[j];
			j--;
		}
		@list[j + 1] = m;
	}
	return list;
}

bool m1_any_story_moments()
{
	array<string>@ a = find_files(m1_story_user_dir() + "*.m1info");
	if (a !is null && a.length() > 0) return true;
	array<string>@ b = find_files(m1_story_shared_dir() + "*.m1info");
	return b !is null && b.length() > 0;
}

// File menu > Replay a story moment. Returns the slot the moment was loaded into (0 = cancelled).
int m1_story_replay_menu()
{
	array<m1_story_moment@>@ list = m1_story_moments();
	if (list.length() == 0)
	{
		speak("No story moments have been recorded yet. They are recorded as you play.", true, true, false);
		return 0;
	}
	menu_reset(false);
	for (uint i = 0; i < list.length(); i++)
	{
		string text = list[i].map_name;
		if (list[i].label != "") text += ": " + list[i].label;
		menu_add_item(text, list[i].event_name, false);
	}
	int choice = menu_run_extended("Replay a story moment. " + list.length() + " moments, in story order.", true, 1, true, false, true);
	if (choice <= 0 || choice > int(list.length())) return 0;
	m1_story_moment@ m = list[choice - 1];
	file f;
	if (!f.open(m.folder + m.event_name + ".m1story", "rb"))
	{
		speak("That story moment could not be read.", true, true, false);
		return 0;
	}
	string plain = string_inflate(f.read());
	f.close();
	if (plain == "" || !m1_is_save_dictionary(m1_deserialize(plain)))
	{
		speak("That story moment is damaged.", true, true, false);
		return 0;
	}
	int slot = m1_choose_any_slot("Replay into which slot?", "Replace it with this story moment?");
	if (slot == 0) return 0;
	bool had_save = file_exists(m1_slot_file(slot));
	m1_backup_slot_file(slot, ".bak");
	file outf;
	if (!outf.open(m1_slot_file(slot), "wb"))
	{
		speak("The save file could not be created. " + get_last_error_text(), true, true, false);
		return 0;
	}
	outf.write(m1_string_encrypt(plain, M1_SAVE_KEY));
	outf.close();
	if (m1_read_slot(slot) is null)
	{
		speak("The story moment could not be written. The slot was not changed.", true, true, false);
		string fn = m1_slot_file(slot);
		if (had_save) file_copy(fn + ".bak", fn, true);
		else file_delete(fn);
		return 0;
	}
	m1_pending_story_event = m.event_name;
	m1_pending_story_interact = m.interact_index;
	return slot;
}

// Called once the map is entered after loading a replayed moment: plays the event again.
void m1_run_pending_story_event()
{
	string name = m1_pending_story_event;
	int index = m1_pending_story_interact;
	m1_pending_story_event = "";
	m1_pending_story_interact = -1;
	if (name == "") return;
	interact@ who;
	if (index >= 0 && index < int(global_interacts.length())) @who = global_interacts[index];
	m1_story_run_event(name, who);
}
