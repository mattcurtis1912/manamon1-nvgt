// Unknown gift files (.mgft) for the port.
//
// The gift maker (F1 debug panel > Create Unknown Gift) asks for a Manamon, an item, equipment,
// gold, an optional item the player must have, and a message. The port adds:
// - an explanation at the start and a summary with a save question at the end;
// - an automatic unique identifier (the game remembers it so a gift is only received once; a
//   blank or repeated identifier would block later gifts);
// - saving in the game's gifts folder (type a name) or anywhere (Windows save dialog).
// Gift files go on a server with the game's server administration (Unknown gifts > Upload) or the
// Manamon Server Manager (Gifts tab). Players get them from Unknown Gifts in the game.

string m1_gift_folder()
{
	return cwdir() + "/gifts";
}

string m1_new_gift_id()
{
	return "gift-" + ticks() + "-" + random(100000, 999999) + "-" + random(100000, 999999);
}

void m1_gift_maker_intro()
{
	speak("Gift maker. You will choose what the gift contains: first a Manamon (any species, or one from your party), then an item, equipment, an amount of gold, and an item the player must already have. Press Escape at any step to leave that part out. Last, type the message players hear when they receive the gift.", true, true, false);
}

string m1_gift_summary(unknown_gift@ g)
{
	array<string> parts;
	for (uint i = 0; i < g.gifts.length(); i++)
	{
		unknown_gift_item@ it = g.gifts[i];
		if (it.creature !is null) parts.insert_last(it.creature.name + " at level " + it.creature.level);
		if (it.item_id >= 0) parts.insert_last(it.item_quantity + " " + get_item_name(it.item_id));
		if (it.equipment_id >= 0)
		{
			equipment@ eq = create_equipment(it.equipment_id);
			if (eq !is null) parts.insert_last(eq.name);
		}
		if (it.gold > 0) parts.insert_last(it.gold + " gold");
	}
	string text = parts.length() == 0 ? "This gift is empty." : "The gift contains " + join(parts, ", ") + ".";
	if (g.criteria.length() > 0) text += " Players must already have an item to receive it.";
	return text;
}

// Called by make_new_gift before saving.
bool m1_confirm_gift(unknown_gift@ g)
{
	speak(m1_gift_summary(g), true, true, false);
	return m1_yes_no("Save this gift?");
}

// Asks where to save. Returns the path without the .mgft extension, or "" when cancelled.
string m1_choose_gift_save_path()
{
	menu_reset(false);
	menu_add_item("Save in the game's gifts folder", "folder", false);
	menu_add_item("Choose where to save", "dialog", false);
	int c = menu_run_extended("Save the gift file", true, 1, true, false, true);
	if (c <= 0) return "";
	string path;
	if (menu_get_item_name(c) == "folder")
	{
		string name = input_box("Gift file name", "Type a name for the gift file, for example holiday_gift.");
		name = name.trim_whitespace();
		if (name == "") return "";
		if (name.length() > 5 && name.substr(name.length() - 5).lower() == ".mgft") name = name.substr(0, name.length() - 5);
		directory_create(m1_gift_folder());
		path = m1_gift_folder() + "/" + name;
	}
	else
	{
		path = save_file_dialog("Manamon gift:mgft", "");
		if (path == "") return "";
		if (path.length() > 5 && path.substr(path.length() - 5).lower() == ".mgft") path = path.substr(0, path.length() - 5);
	}
	return path;
}

// Writes an encrypted gift; replaces the end of unknown_gift::create_gift.
void m1_write_gift_file(string path, const string&in data)
{
	if (path == "") path = m1_choose_gift_save_path();
	if (path == "")
	{
		speak("The gift was not saved.", true, true, false);
		return;
	}
	file f;
	if (!f.open(path + ".mgft", "wb"))
	{
		speak("The gift file could not be written to " + path + ".mgft.", true, true, false);
		return;
	}
	f.write(data);
	f.close();
	speak("Gift saved as " + path + ".mgft.", true, true, false);
}

// Gift files available for upload: the gifts folder and the game folder.
array<string>@ m1_local_gift_files()
{
	array<string> found;
	array<string>@ a = find_files(m1_gift_folder() + "/*.mgft");
	if (a !is null) for (uint i = 0; i < a.length(); i++) found.insert_last(m1_gift_folder() + "/" + a[i]);
	array<string>@ b = find_files("*.mgft");
	if (b !is null) for (uint i = 0; i < b.length(); i++) found.insert_last(b[i]);
	return found;
}
