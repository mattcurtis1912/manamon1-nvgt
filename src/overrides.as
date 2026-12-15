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
string save_directory = get_DIRECTORY_APPDATA() + "/Manamon 1 NVGT/";

// override: setup_registry
// Settings ("registry") also live in the port's own folder.
void setup_registry()
{
	if (reg.setup("Manamon 1 NVGT", game_name, false))
	{
		return;
	}
	alert("Error!", "Error creating the settings store. " + get_last_error_text());
}

// override: @locator
// NVGT's pathfinder refuses BGT-style (legacy) callbacks while path caching is on, which aborted
// the game during start-up. The game's callback depends on the current map, so caching is off.
pathfinder locator(1024, false);
