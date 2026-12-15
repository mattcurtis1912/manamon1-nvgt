// Save slots for the Manamon 1 NVGT port (modelled on the Manamon 2 NVGT port).
//
// - Three independent slots. Slot 1 is the original file name (data.dat), so existing progress
//   stays in slot 1; slots 2 and 3 are slot2.dat and slot3.dat in the same folder.
// - New Game picks a slot, Load Game lists occupied slots. Delete on a slot in Load Game clears it
//   (with a Yes/No question, No selected by default). Cleared and overwritten saves are kept as
//   backups next to the slot (.deleted / .bak).
// - Import an original Manamon 1 save (data.dat written by the BGT game) into any slot.

const int M1_SLOT_COUNT = 3;
int m1_active_slot = 1;

string m1_slot_file(int slot)
{
	return save_directory + (slot == 1 ? "data.dat" : "slot" + slot + ".dat");
}

void m1_set_active_slot(int slot)
{
	m1_active_slot = slot;
	save_filename = m1_slot_file(slot);
}

bool m1_is_save_dictionary(dictionary@ d)
{
	return d !is null && d.exists("gametime") && d.exists("current_map_name");
}

// Reads a slot written by the port. Returns null when the slot is empty or unreadable.
dictionary@ m1_read_slot(int slot)
{
	string fn = m1_slot_file(slot);
	if (!file_exists(fn)) return null;
	string old = save_filename;
	save_filename = fn;
	bool unused;
	dictionary@ d = load_save_file(unused);
	save_filename = old;
	return m1_is_save_dictionary(d) ? d : null;
}

string m1_save_summary(dictionary@ d)
{
	int64 gt = 0;
	d.get("gametime", gt);
	string location;
	d.get("current_map_name", location);
	calendar started;
	deserialize_calendar(started, d, "start_adventure");
	string played = calculate_gametime(int(gt), true);
	while (played.length() > 0 && played.substr(played.length() - 1) == ".") played = played.substr(0, played.length() - 1);
	string text = "Total playing time " + played + ", current location " + location;
	if (started.get_year() > 0)
	{
		text += ". Adventure started on " + started.get_month_name() + " " + started.get_day() + " " + started.get_year();
	}
	return text;
}

string m1_slot_label(int slot, dictionary@ d)
{
	if (d is null) return "Slot " + slot + ", empty";
	return "Slot " + slot + ". " + m1_save_summary(d);
}

bool m1_any_slot_used()
{
	for (int i = 1; i <= M1_SLOT_COUNT; i++)
	{
		if (m1_read_slot(i) !is null) return true;
	}
	return false;
}

bool m1_yes_no(const string&in question)
{
	// "No" first, so it is selected by default.
	return multiple_choice(question, "No[nc]Yes", "question", false, true, true) == 2;
}

// Keeps a copy of a slot file before it is replaced or cleared.
void m1_backup_slot_file(int slot, const string&in suffix)
{
	string fn = m1_slot_file(slot);
	if (file_exists(fn)) file_copy(fn, fn + suffix, true);
}

// Menu callback: Delete on an item ends the menu with 1000 + the item position.
int m1_slot_menu_callback(dynamic_menu@ m, string data)
{
	if (m1_key_pressed(KEY_DELETE)) return 1000 + m.get_position();
	return 0;
}

// Load Game: lists occupied slots. Returns the chosen slot, or 0 when cancelled
// (or when the last slot was cleared).
int m1_choose_slot_to_load()
{
	while (true)
	{
		array<int> slots;
		menu_reset(false);
		for (int i = 1; i <= M1_SLOT_COUNT; i++)
		{
			dictionary@ d = m1_read_slot(i);
			if (d is null) continue;
			slots.insert_last(i);
			menu_add_item(m1_slot_label(i, d), "slot" + i, false);
		}
		if (slots.length() == 0)
		{
			speak("There are no more games to load.", true, true, false);
			return 0;
		}
		// Borrow the menu callback for the Delete key, then give the game's own callback back
		// (rpg_callback handles the Manapedia, party, shop and item keys).
		menu_callback@ previous_callback = menu.callback_handle;
		string previous_data = menu.callback_data;
		menu.set_callback(m1_slot_menu_callback, "");
		int choice = menu_run_extended("Load game. Press Delete to clear a slot.", true, 1, true, false, true);
		menu.set_callback(previous_callback, previous_data);
		if (choice > 1000)
		{
			int pos = choice - 1000;
			if (pos < 1 || pos > int(slots.length())) continue;
			int slot = slots[pos - 1];
			if (m1_yes_no("Clear slot " + slot + "? Its adventure will be removed from Load Game."))
			{
				m1_backup_slot_file(slot, ".deleted");
				file_delete(m1_slot_file(slot));
				speak("Slot " + slot + " cleared.", true, true, false);
			}
			continue;
		}
		if (choice <= 0 || choice > int(slots.length())) return 0;
		return slots[choice - 1];
	}
	return 0;
}

// Lists all slots. Occupied slots ask before they are replaced. Returns 0 when cancelled.
int m1_choose_any_slot(const string&in title, const string&in replace_question)
{
	while (true)
	{
		menu_reset(false);
		array<dictionary@> saves;
		for (int i = 1; i <= M1_SLOT_COUNT; i++)
		{
			dictionary@ d = m1_read_slot(i);
			saves.insert_last(d);
			menu_add_item(m1_slot_label(i, d), "slot" + i, false);
		}
		int choice = menu_run_extended(title, true, 1, true, false, true);
		if (choice <= 0 || choice > M1_SLOT_COUNT) return 0;
		if (saves[choice - 1] is null) return choice;
		if (m1_yes_no("Slot " + choice + " already has an adventure. " + replace_question)) return choice;
	}
	return 0;
}

int m1_choose_new_game_slot()
{
	return m1_choose_any_slot("New game. Choose a slot.", "Replace it with a new game when you save?");
}

// ---------------------------------------------------------------------------------------------
// Importing original Manamon 1 saves

string m1_original_save_path()
{
	return get_DIRECTORY_APPDATA() + "/VGStorm.com/Manamon/data.dat";
}

// Reads a save file written either by the original game or by this port.
// Returns the decrypted, serialized save, or "" when the file is not a Manamon 1 save.
string m1_read_any_save(const string&in path)
{
	file f;
	if (!f.open(path, "rb")) return "";
	string raw = f.read();
	f.close();
	if (raw == "") return "";
	string plain = m1_bgt_save_decrypt(raw);
	if (plain != "" && m1_is_save_dictionary(m1_deserialize(plain))) return plain;
	plain = m1_string_decrypt(raw, M1_SAVE_KEY);
	if (plain != "" && m1_is_save_dictionary(m1_deserialize(plain))) return plain;
	return "";
}

// Trims spaces and the quotes Windows adds with "Copy as path".
string m1_clean_path(string p)
{
	p = p.trim_whitespace();
	if (p.length() >= 2 && p.substr(0, 1) == "\"" && p.substr(p.length() - 1) == "\"")
	{
		p = p.substr(1, p.length() - 2);
	}
	while (p.length() > 3 && (p.substr(p.length() - 1) == "\\" || p.substr(p.length() - 1) == "/"))
	{
		p = p.substr(0, p.length() - 1);
	}
	return p;
}

void m1_import_save_menu()
{
	string path;
	string original = m1_original_save_path();
	menu_reset(false);
	string original_plain;
	if (file_exists(original))
	{
		original_plain = m1_read_any_save(original);
		if (original_plain != "")
		{
			menu_add_item("Original Manamon 1 save. " + m1_save_summary(m1_deserialize(original_plain)), "original", false);
		}
	}
	else
	{
		menu_add_item("The original Manamon 1 save was not found on this computer", "none", true);
	}
	menu_add_item("Browse for a save file", "browse", false);
	menu_add_item("Type or paste the path to a save file", "type", false);
	int choice = menu_run_extended("Import a Manamon 1 save", true, 1, true, false, true);
	if (choice <= 0) return;
	string plain;
	string kind = menu_get_item_name(choice);
	if (kind == "none") return;
	if (kind == "original")
	{
		plain = original_plain;
	}
	else
	{
		if (kind == "browse")
		{
			// No starting folder: the Windows dialog rejects some paths (error 12290).
			path = open_file_dialog("Manamon 1 save:dat|All files:*", "");
		}
		else
		{
			path = input_box("Import a Manamon 1 save", "Type or paste the full path to the save file (usually data.dat). A folder containing data.dat also works.");
		}
		path = m1_clean_path(path);
		if (path == "") return;
		if (directory_exists(path)) path += "\\data.dat";
		if (!file_exists(path))
		{
			speak("No file was found at " + path + ".", true, true, false);
			return;
		}
		plain = m1_read_any_save(path);
		if (plain == "")
		{
			speak("That file is not a Manamon 1 save, or it is damaged.", true, true, false);
			return;
		}
	}
	speak(m1_save_summary(m1_deserialize(plain)), true, true, false);
	int slot = m1_choose_any_slot("Import into which slot?", "Replace it with the imported save?");
	if (slot == 0) return;
	bool had_save = file_exists(m1_slot_file(slot));
	m1_backup_slot_file(slot, ".bak");
	file outf;
	if (!outf.open(m1_slot_file(slot), "wb"))
	{
		speak("The save file could not be created. " + get_last_error_text(), true, true, false);
		return;
	}
	outf.write(m1_string_encrypt(plain, M1_SAVE_KEY));
	outf.close();
	if (m1_read_slot(slot) is null)
	{
		speak("The import could not be verified. The slot was not changed.", true, true, false);
		string fn = m1_slot_file(slot);
		if (had_save) file_copy(fn + ".bak", fn, true);
		else file_delete(fn);
		return;
	}
	speak("Save imported into slot " + slot + ".", true, true, false);
}
