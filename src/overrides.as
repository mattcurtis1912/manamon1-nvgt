// Hand-written replacements for decompiled functions.
// Each block starts with "// override: <function name>" (global functions) or
// "// override: <class>::<method>" and replaces that function in the generated source.
// Keep changes minimal: the goal is the original game, minus the demo/registration system and
// the VGStorm.com servers.

// override: is_registered
// The free, unlocked edition: every player is registered.
bool is_registered(bool p0 = true)
{
	return true;
}

// override: register_software
bool register_software()
{
	return true;
}

// override: terminate_demo
// Used to quit when a demo player went past the demo area. No demo any more.
void terminate_demo()
{
}

// override: end_demo
void end_demo()
{
}

// override: check_for_updates
// The original asked vgstorm.com for updates. Updates will come from the community server later.
void check_for_updates(bool p0 = true)
{
}

// override: common_validator
// The original validated the registration key with vgstorm.com before online play.
bool common_validator(int p0 = 5, bool p1 = true, string p2 = "", bool p3 = false, bool p4 = false)
{
	return true;
}

// override: handle_beta_registration
// Beta-period bulletin check against vgstorm.com; it quit the game when offline.
void handle_beta_registration()
{
}

// override: @save_directory
// The port keeps its own save folder so it never touches an original Manamon 1 installation.
// Portable copies (portable.txt next to the game) keep saves in a saves folder beside the game.
string save_directory = file_exists("portable.txt") ? cwdir() + "/saves/" : get_DIRECTORY_APPDATA() + "/Manamon 1 NVGT/";

// override: setup_registry
// Settings ("registry") also live in the port's own folder.
void setup_registry()
{
	if (reg.setup("Manamon 1 NVGT", game_name, false))
	{
		return;
	}
	m1_alert("Error!", "Error creating the settings store. " + get_last_error_text());
}

// override: @locator
// NVGT's pathfinder refuses BGT-style (legacy) callbacks while path caching is on, which aborted
// the game during start-up. The game's callback depends on the current map, so caching is off.
pathfinder locator(1024, false);

// override: debug_panel_menu
// The original developer debug panel (F1), extended with testing tools for the port.
// Available to everyone (port decision).
void debug_panel_menu()
{
	int v6;
	string v13;
	menu_reset(false);
	menu_add_item("Force encounter", "", false);
	if (debug_encounters_off)
	{
		menu_add_item("Enable random encounters", "", false);
	}
	else
	{
		menu_add_item("Disable encounters", "", false);
	}
	menu_add_item("Battle Simulator", "", false);
	menu_add_item("Edit Manamon", "edit", false);
	menu_add_item("Create Unknown Gift", "", false);
	menu_add_item("Warp", "", false);
	menu_add_item("Heal party", "", false);
	menu_add_item("Get gold", "", false);
	menu_add_item("Get an item", "", false);
	menu_add_item("Set level of a party Manamon", "", false);
	menu_add_item("Warp to a map from a list", "", false);
	menu_add_item("Save game now", "", false);
	menu_add_item("Speak position", "", false);
	menu_add_item("Show hidden items on this map", "", false);
	menu_add_item("Obtain a Manamon", "", false);
	menu_add_item("Set walking speed", "", false);
	v6 = menu_run_extended("Debug panel", true, 1, true, false, true);
	if (v6 == 1)
	{
		current_map.encounter_enemy();
	}
	if (v6 == 2)
	{
		debug_encounters_off = !debug_encounters_off;
		speak(debug_encounters_off ? "Encounters off." : "Encounters on.", true, true, false);
	}
	if (v6 == 3)
	{
		simulator();
	}
	if (v6 == 4)
	{
		debug_edit_manamon();
	}
	if (v6 == 5)
	{
		make_new_gift();
	}
	if (v6 == 6)
	{
		v13 = input_box("Input", "Input destination map.");
		if (v13 == "")
		{
			v13 = current_map.internal_name;
		}
		map@ wm = map_from_name(v13);
		if (wm is null)
		{
			speak("There is no map called " + v13 + ".", true, true, false);
			return;
		}
		string wx = input_box("X", "X position. Leave blank for the middle of the map.");
		string wy = input_box("Y", "Y position. Leave blank for the middle of the map.");
		wm.load_map_file(false);
		int tx = wx == "" ? wm.level_width / 2 : int(string_to_number(wx));
		int ty = wy == "" ? wm.level_height / 2 : int(string_to_number(wy));
		teleport(tx, ty, wm, "", true, 0, null);
		m1_unstick_player();
	}
	if (v6 == 7)
	{
		heal_all(your_party);
		speak("Party healed.", true, true, false);
	}
	if (v6 == 8)
	{
		string amount = input_box("Gold", "How much gold?");
		if (amount != "")
		{
			get_gold(int(string_to_number(amount)));
		}
	}
	if (v6 == 9)
	{
		menu_reset(false);
		array<int> ids;
		for (int i = 0; i <= 72; i++)
		{
			item@ it = create_item(i);
			if (it is null) continue;
			ids.insert_last(i);
			menu_add_item(it.name, string(i), false);
		}
		int pick = menu_run_extended("Which item?", true, 1, true, false, true);
		if (pick > 0)
		{
			int item_id = ids[pick - 1];
			string qty = input_box("Quantity", "How many " + get_item_name(item_id) + "? (blank for 1)");
			int n = qty == "" ? 1 : int(string_to_number(qty));
			if (n < 1) n = 1;
			get_item(generate_item(item_id, n), "", true, true);
		}
	}
	if (v6 == 10)
	{
		menu_reset(false);
		for (uint i = 0; i < your_party.length(); i++)
		{
			menu_add_item(your_party[i].display_name + ", level " + your_party[i].level, string(i), false);
		}
		int pick = menu_run_extended("Choose a Manamon", true, 1, true, false, true);
		if (pick > 0)
		{
			string lv = input_box("Level", "New level, 1 to 100.");
			int level = int(string_to_number(lv));
			if (level >= 1 && level <= 100)
			{
				your_party[pick - 1].set_level(level, true, true);
				speak(your_party[pick - 1].display_name + " is now level " + level + ".", true, true, false);
			}
		}
	}
	if (v6 == 11)
	{
		menu_reset(false);
		for (uint i = 0; i < world.length(); i++)
		{
			menu_add_item(world[i].name + " (" + world[i].internal_name + ")", world[i].internal_name, false);
		}
		int pick = menu_run_extended("Warp to which map?", true, 1, true, false, true);
		if (pick > 0)
		{
			string x = input_box("X", "X position. Leave blank for the middle of the map.");
			string y = input_box("Y", "Y position. Leave blank for the middle of the map.");
			map@ wm = world[pick - 1];
			wm.load_map_file(false);
			int tx = x == "" ? wm.level_width / 2 : int(string_to_number(x));
			int ty = y == "" ? wm.level_height / 2 : int(string_to_number(y));
			teleport(tx, ty, wm, "", true, 0, null);
			m1_unstick_player();
		}
	}
	if (v6 == 12)
	{
		if (save())
		{
			speak("Game saved.", true, true, false);
		}
	}
	if (v6 == 13)
	{
		speak(current_map.name + ", x " + xpos + ", y " + ypos, true, true, false);
	}
	if (v6 == 14)
	{
		m1_hidden_items_menu();
	}
	if (v6 == 15)
	{
		m1_obtain_manamon_menu();
	}
	if (v6 == 16)
	{
		m1_walking_speed_menu();
	}
}

// override: preload_add
// Sounds are loaded from memory (m1_sound_load), so preloading only warms the byte cache.
// An empty sound object is still stored so remove_preload/reset_preloads work unchanged.
bool preload_add(string p0)
{
	m1_pump();
	if (preloads.exists(p0))
	{
		return false;
	}
	string data;
	if (!m1_sound_bytes_get(p0, data) && !file_exists(p0))
	{
		m1_alert("error!", "Unable to load " + p0 + ".");
		return false;
	}
	sound@ v2 = sound();
	preloads.set(p0, @v2);
	return true;
}

// override: save
// Keeps the previous save as <file>.bak before writing (save slots, see m1_slots.as).
bool save(string p0 = save_filename)
{
	save_options();
	if (file_exists(p0))
	{
		file_copy(p0, p0 + ".bak", true);
	}
	return save_save_file(serialize_all(), p0);
}

// override: play_game
// The original start-up, with the File menu reworked for save slots (m1_slots.as):
// Load game lists occupied slots, New Game picks a slot, and original Manamon 1 saves can be imported.
void play_game(bool p0 = false, string p1 = "V1.1")
{
	sound@ v4;
	bool v8;
	int v21;
	string v24;
	if (p1 != VID)
	{
		m1_alert("Version", "Versioning info not updated. Please inform the developer.");
		m1_exit();
	}
	manamon_intro.stream("sounds/scene/manamon_intro.wav");
	manamon_intro.play_looped();
	if (!p0)
	{
		@v4 = play_se("loading", false, 0.0f, 0, "sounds/game_voice/", false);
		load_resources();
		initialize_voices();
	}
	init_game();
	if (!p0)
	{
		while (v4.get_playing())
		{
			waiting(true, true);
		}
		@v4 = play_se("load_done", false, 0.0f, 0, "sounds/game_voice/", false);
	}
	while (!interact_keys())
	{
		waiting(true, true);
	}
	audio.fade(manamon_intro, 0, -40, 500);
	if (v4 !is null)
	{
		v8 = v4.get_playing();
	}
	else
	{
		v8 = false;
	}
	if (v8)
	{
		audio.fade(v4, 0, -40, 500);
	}
	while (!audio.all_concluded())
	{
		waiting(true, true);
	}
	manamon_intro.stop();
	manamon_intro.close();
	if (v4 !is null)
	{
		v4.stop();
	}
	if (screen_reader)
	{
		speak("Initializing Screen Reader.", false, true, true);
	}
	while (true)
	{
		menu_reset(false);
		if (m1_any_slot_used())
		{
			menu_add_item("Load game", "load", false);
		}
		menu_add_item("New Game", "new", false);
		if (m1_any_story_moments())
		{
			menu_add_item("Replay a story moment", "replay", false);
		}
		menu_add_item("Import a Manamon 1 save", "import", false);
		menu_add_item("Online servers", "online", false);
		menu_add_item("Options", "options", false);
		menu_add_item("Learn Game Sounds", "lgs", false);
		menu_add_item("Exit", "exit", false);
		v21 = menu_run_extended("File menu", true, 1, true, false, true);
		if (v21 == 0)
		{
			play_scene("manamon_intro", true, true);
			continue;
		}
		v24 = menu_get_item_name(v21);
		if (v24 == "load")
		{
			int slot = m1_choose_slot_to_load();
			if (slot == 0)
			{
				continue;
			}
			dictionary@ d = m1_read_slot(slot);
			if (d is null)
			{
				speak("That save could not be read.", true, true, false);
				continue;
			}
			m1_set_active_slot(slot);
			@save_data = d;
			deserialize_calendar(start_adventure, save_data, "start_adventure");
			if (start_adventure.get_year() <= 0)
			{
				start_adventure.reset();
			}
			allow_reset_game = true;
			load(save_data);
			break;
		}
		if (v24 == "new")
		{
			int slot = m1_choose_new_game_slot();
			if (slot == 0)
			{
				continue;
			}
			m1_set_active_slot(slot);
			@save_data = dictionary();
			start_adventure.reset();
			allow_reset_game = true;
			new_game();
			break;
		}
		if (v24 == "replay")
		{
			int slot = m1_story_replay_menu();
			if (slot == 0)
			{
				continue;
			}
			dictionary@ d = m1_read_slot(slot);
			if (d is null)
			{
				continue;
			}
			m1_set_active_slot(slot);
			@save_data = d;
			deserialize_calendar(start_adventure, save_data, "start_adventure");
			if (start_adventure.get_year() <= 0)
			{
				start_adventure.reset();
			}
			allow_reset_game = true;
			load(save_data);
			break;
		}
		if (v24 == "online")
		{
			m1_online_servers_menu();
		}
		if (v24 == "import")
		{
			m1_import_save_menu();
		}
		if (v24 == "options")
		{
			options_menu();
		}
		if (v24 == "lgs")
		{
			learn_game_sounds();
		}
		if (v24 == "exit")
		{
			speak("Goodbye.", true, true, false);
			exit_game();
		}
	}
	initial_map.enter_map(xpos, ypos);
	check_cheating();
	m1_run_pending_story_event();
	if (!applied_landscape_patch)
	{
		patch_landscapes();
		applied_landscape_patch = true;
	}
	while (true)
	{
		current_map.play();
	}
}

// override: download_gift
// Unknown gifts come from a community server (the original fetched them from vgstorm.com).
void download_gift()
{
	m1_download_gift_from_server();
}

// override: add_manamon_to_gift
// The gift maker can put any Manamon in a gift (species list and level), not only one from your
// party (port change; the party choice is still there).
void add_manamon_to_gift(unknown_gift_item@ p0)
{
	character@ v1;
	menu_reset(false);
	menu_add_item("No Manamon in this gift", "none", false);
	menu_add_item("Any Manamon: choose the species and level", "any", false);
	menu_add_item("A Manamon from your party", "party", false);
	int how = menu_run_extended("Add a Manamon to the gift?", true, 1, true, false, true);
	if (how <= 0 || menu_get_item_name(how) == "none")
	{
		return;
	}
	if (menu_get_item_name(how) == "any")
	{
		menu_reset(false);
		array<int> types;
		for (uint i = 0; i < manamon_table.length(); i++)
		{
			character@ c = create_manamon(i);
			if (c is null || c.name == "") continue;
			types.insert_last(i);
			menu_add_item(c.name, "m" + i, false);
		}
		int pick = menu_run_extended("Which Manamon? " + types.length() + " species. Type the first letters to jump.", true, 1, true, false, true);
		if (pick <= 0)
		{
			return;
		}
		int level = get_numeric_input("What level should it be? 1 to 100.", 1, 100, false);
		if (level < 1)
		{
			level = 5;
		}
		@v1 = create_manamon(types[pick - 1]);
		v1.set_level(level, false, false);
		heal_character(v1);
		if (m1_yes_no("Give it perfect stats?"))
		{
			m1_make_perfect(v1);
		}
	}
	else
	{
		@v1 = select_party_member(your_party, true, "Please select the creature you want to add to the gift.", 1, true, null);
		if (v1 is null)
		{
			return;
		}
		if ((v1.original_tamer != "") && (multiple_choice("Reset original tamer?", "Yes[nc]No", "question", false, true, true) == 1))
		{
			v1.original_tamer = "";
		}
	}
	@p0.creature = v1;
	v1.capture_text = get_input("What is the obtain text? For example: You received a " + v1.name + "!", true, 256, false);
}
