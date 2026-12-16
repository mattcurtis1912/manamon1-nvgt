// Online play through a Manamon 1 community server (see server/README.md).
//
// Manamon 1's own online play is peer-to-peer: one player hosts (and forwards UDP ports), the
// other types the host's IP address. The port keeps that ("Direct connection") and adds servers:
// players sign in to a server from their server list, open or join a room there, and the server
// passes the game's own battle/trade messages between the two players.
//
// m1_network replaces the game's network object. In direct mode it simply forwards to NVGT's
// network (exactly the original behaviour); in server mode it turns setup_server/connect/
// send_reliable/request into room messages on the server connection.

// ---------------------------------------------------------------------------------------------
// Server list (saved in the save folder). Remembered passwords are kept in Windows Credential
// Manager (protected by DPAPI for the Windows user), never in the game's files.

class m1_server_entry
{
	string name;
	string host;
	int port = 8765;
	string username;
	string password;
	// 1 = this server has used encryption: never connect to it unencrypted (stops downgrade
	// attacks); 0 = not known yet; -1 = the player agreed to use this unencrypted server
	int secure = 0;
}

array<m1_server_entry@> m1_servers;
const string M1_SERVER_LIST_KEY = "Manamon 1 NVGT server list";

string m1_server_list_file()
{
	return save_directory + "servers.dat";
}

// Servers listed for new players (name|host|port|tls per line in default_servers.txt next to the
// game; "tls" means the server must always be encrypted).
void m1_load_default_servers()
{
	file f;
	if (!f.open("default_servers.txt", "rb")) return;
	array<string>@ lines = string_split(f.read(), "\n", false);
	f.close();
	for (uint i = 0; i < lines.length(); i++)
	{
		string line = lines[i].trim_whitespace();
		if (line == "" || line.substr(0, 1) == "#") continue;
		array<string>@ parts = string_split(line, "|", true);
		if (parts.length() < 2) continue;
		m1_server_entry e;
		e.name = parts[0].trim_whitespace();
		e.host = parts[1].trim_whitespace();
		e.port = parts.length() > 2 ? int(string_to_number(parts[2])) : 8765;
		if (parts.length() > 3 && parts[3].trim_whitespace().lower() == "tls") e.secure = 1;
		if (e.name != "" && e.host != "" && e.port > 0) m1_servers.insert_last(e);
	}
}

void m1_load_servers()
{
	m1_servers.resize(0);
	file f;
	if (!f.open(m1_server_list_file(), "rb"))
	{
		m1_load_default_servers();
		return;
	}
	string raw = f.read();
	f.close();
	dictionary@ d = deserialize(raw);
	if (d is null) return;
	int64 count = 0;
	d.get("count", count);
	bool migrate = false;
	for (int i = 0; i < count; i++)
	{
		m1_server_entry e;
		int64 port = 8765;
		d.get("name" + i, e.name);
		d.get("host" + i, e.host);
		d.get("port" + i, port);
		e.port = int(port);
		int64 secure = 0;
		d.get("secure" + i, secure);
		e.secure = int(secure);
		d.get("username" + i, e.username);
		// older versions stored the password (AES with a built-in key) in this file: move it to
		// Credential Manager and rewrite the file without it
		string old_pw;
		d.get("password" + i, old_pw);
		if (old_pw != "")
		{
			string pw = string_aes_decrypt(string_base64_decode(old_pw), M1_SERVER_LIST_KEY);
			if (pw != "" && e.username != "") m1_cred_write(m1_server_cred_target(e), e.username, pw);
			migrate = true;
		}
		if (e.username != "") e.password = m1_cred_read(m1_server_cred_target(e));
		m1_servers.insert_last(e);
	}
	if (migrate) m1_save_servers();
}

// Credential Manager entry for a server account.
string m1_server_cred_target(m1_server_entry@ e)
{
	return "Manamon 1 NVGT/" + e.host.lower() + ":" + e.port + "/" + e.username.lower();
}

void m1_save_servers()
{
	dictionary d;
	d.set("count", int64(m1_servers.length()));
	for (uint i = 0; i < m1_servers.length(); i++)
	{
		d.set("name" + i, m1_servers[i].name);
		d.set("host" + i, m1_servers[i].host);
		d.set("port" + i, int64(m1_servers[i].port));
		d.set("secure" + i, int64(m1_servers[i].secure));
		d.set("username" + i, m1_servers[i].username);
		if (m1_servers[i].username != "")
		{
			if (m1_servers[i].password != "") m1_cred_write(m1_server_cred_target(m1_servers[i]), m1_servers[i].username, m1_servers[i].password);
			else m1_cred_delete(m1_server_cred_target(m1_servers[i]));
		}
	}
	file f;
	if (f.open(m1_server_list_file(), "wb"))
	{
		f.write(serialize(d));
		f.close();
	}
}

// ---------------------------------------------------------------------------------------------
// Connection

// Checks that something accepts connections at host:port before the (blocking) WebSocket
// handshake, waiting in small steps so the game stays responsive. Escape cancels.
// Returns 1 reachable, 0 refused, 2 no answer (timeout), 3 cancelled, -1 address not found.
int m1_online_probe(const string&in host, int port, int timeout_ms = 8000)
{
	socket_address addr;
	try
	{
		addr = socket_address(host, uint16(port));
	}
	catch
	{
		return -1;
	}
	try
	{
		stream_socket s(addr.family);
		s.blocking = false;
		s.connect_nonblocking(addr);
		timer t;
		while (t.elapsed < timeout_ms)
		{
			if (s.poll(timespan(0), SOCKET_SELECT_ERROR))
			{
				s.close();
				return 0;
			}
			if (s.poll(timespan(0), SOCKET_SELECT_WRITE))
			{
				int e = s.error;
				s.close();
				return e == 0 ? 1 : 0;
			}
			if (backup_keys())
			{
				s.close();
				return 3;
			}
			waiting(true, true);
		}
		s.close();
		return 2;
	}
	catch
	{
		return 0;
	}
	return 0;
}

string m1_online_probe_text(int r, const string&in host, int port)
{
	if (r == -1) return "The address " + host + " could not be found. Check the server's address.";
	if (r == 0) return "Nothing is answering at " + host + ", port " + port + ". The server may not be running, or the port may be wrong.";
	if (r == 2) return "No answer from " + host + ", port " + port + ". The server may be offline, or a firewall may be blocking that port.";
	if (r == 3) return "Connecting was cancelled.";
	return "";
}

// The connection itself goes through m1sapi.dll (Windows WinHTTP): encrypted connections (wss://)
// check the server's certificate against Windows' trusted certificates, so an impostor server
// cannot read passwords. NVGT's built-in https client does not check certificates.
class m1_online_session
{
	int handle = 0;
	bool connected = false;
	bool encrypted = false;
	bool logged_in = false;
	string server_name;
	string username;
	string role;
	array<json_object@> inbox;
	timer keepalive;

	// Returns 1 connected, -1 cannot connect (or not encrypted when secure), -2 the server's
	// certificate is not trusted, -3 not a Manamon server, -4 m1sapi.dll is missing.
	int connect(const string&in host, int port, bool secure)
	{
		close();
		if (!m1_native()) return -4;
		int h = m1_sapi_int(m1_sapi_lib.call("int m1ws_connect(ptr, int, int, int)", host, port, secure ? 1 : 0, 8000));
		if (h <= 0)
		{
			m1_debug("online connect failed (" + (secure ? "encrypted" : "unencrypted") + "): " + h + ", Windows error " + m1_sapi_int(m1_sapi_lib.call("int m1ws_last_error()")));
			return h;
		}
		handle = h;
		connected = true;
		encrypted = secure;
		keepalive.restart();
		return 1;
	}

	void close()
	{
		if (handle > 0) m1_sapi_lib.call("int m1ws_close(int)", handle);
		handle = 0;
		connected = false;
		encrypted = false;
		logged_in = false;
		inbox.resize(0);
	}

	bool send(json_object@ msg)
	{
		if (!connected || handle <= 0) return false;
		if (m1_sapi_int(m1_sapi_lib.call("int m1ws_send(int, ptr)", handle, msg.stringify())) == 1) return true;
		lost();
		return false;
	}

	void lost()
	{
		if (connected) m1_debug("online connection lost");
		if (handle > 0) m1_sapi_lib.call("int m1ws_close(int)", handle);
		handle = 0;
		connected = false;
		logged_in = false;
	}

	// Reads everything that has arrived into the inbox. Never blocks.
	void pump()
	{
		if (!connected || handle <= 0) return;
		while (true)
		{
			int n = m1_sapi_int(m1_sapi_lib.call("int m1ws_next(int)", handle));
			if (n == -1) break;
			if (n == -2)
			{
				lost();
				return;
			}
			if (n <= 0) continue;
			dictionary@ r = m1_sapi_lib.call("uint64 m1ws_message()");
			uint64 address = 0;
			if (r !is null) r.get("0", address);
			if (address == 0) continue;
			string text = string_create_from_pointer(address, n);
			var@ v = parse_json(text);
			json_object@ o = v;
			if (o !is null) inbox.insert_last(o);
		}
		if (keepalive.elapsed > 20000)
		{
			keepalive.restart();
			json_object ping;
			ping["type"] = "ping";
			send(ping);
		}
	}

	// Takes the first waiting message of a type ("" = any).
	json_object@ take(const string&in type = "")
	{
		pump();
		for (uint i = 0; i < inbox.length(); i++)
		{
			if (type == "" || string(inbox[i]["type"]) == type)
			{
				json_object@ o = inbox[i];
				inbox.remove_at(i);
				return o;
			}
		}
		return null;
	}

	// Waits (keeping the game responsive) for a message of the given type.
	json_object@ wait_for(const string&in type, int timeout_ms = 10000)
	{
		timer t;
		while (t.elapsed < timeout_ms)
		{
			json_object@ o = take(type);
			if (o !is null) return o;
			if (!connected) return null;
			m1_online_show_notices();
			wait(10);
		}
		return null;
	}
}

m1_online_session m1_online;

void m1_online_keepalive()
{
	if (!m1_online.connected)
	{
		m1_coop_idle();
		return;
	}
	m1_online.pump();
	m1_coop_idle();
	// drop room traffic nobody is reading (not in a trade or battle)
	if (m1_online.inbox.length() > 200) m1_online.inbox.remove_range(0, m1_online.inbox.length() - 200);
}

// Notices from the server (sign-up waiting for approval, being kicked) are spoken when they arrive.
void m1_online_show_notices()
{
	while (true)
	{
		json_object@ n = m1_online.take("notice");
		if (n is null) break;
		speak(string(n["message"]), false, false, false);
	}
	json_object@ k = m1_online.take("kicked");
	if (k !is null)
	{
		speak(string(k["message"]), true, true, false);
		m1_online.close();
	}
}

json_object@ m1_msg(const string&in type)
{
	json_object o;
	o["type"] = type;
	return o;
}

// Sends a request and waits for its reply type. Speaks an error when there is no reply.
json_object@ m1_request(json_object@ msg, const string&in reply_type, int timeout_ms = 10000)
{
	if (!m1_online.send(msg))
	{
		speak("You are not connected to a server.", true, true, false);
		return null;
	}
	json_object@ r = m1_online.wait_for(reply_type, timeout_ms);
	if (r is null) speak("The server did not answer.", true, true, false);
	return r;
}

bool m1_reply_ok(json_object@ r)
{
	return r !is null && r.exists("ok") && bool(r["ok"]);
}

string m1_reply_text(json_object@ r)
{
	if (r is null || !r.exists("message")) return "";
	return string(r["message"]);
}

// Connects to a server from the list and signs in (asking for the name and password when needed).
bool m1_online_sign_in(m1_server_entry@ e, bool create_account = false)
{
	if (!create_account && m1_online.connected && m1_online.logged_in && m1_online.server_name == e.name) return true;
	speak("Connecting to " + e.name + ". Press Escape to cancel.", true, true, false);
	int reach = m1_online_probe(e.host, e.port);
	if (reach != 1)
	{
		speak(m1_online_probe_text(reach, e.host, e.port), true, true, false);
		return false;
	}
	int c = m1_online.connect(e.host, e.port, true);
	if (c == -2)
	{
		speak("Stopped: the security certificate of " + e.host + " is not trusted, so this may not be the real server. Your password was not sent.", true, true, false);
		return false;
	}
	if (c == -1 && e.secure == 1)
	{
		speak("Stopped: " + e.name + " normally uses encryption, but this time it did not. Someone may be trying to read your password, so nothing was sent. Try again later.", true, true, false);
		return false;
	}
	if (c == -1)
	{
		// the server does not offer encryption (for example one hosted on a home computer)
		if (e.secure != -1)
		{
			if (!m1_yes_no(e.name + " does not use encryption. Your password and everything you send could be read by others on the network. Connect anyway?")) return false;
		}
		c = m1_online.connect(e.host, e.port, false);
		if (c == 1 && e.secure != -1)
		{
			e.secure = -1;
			m1_save_servers();
		}
	}
	else if (c == 1 && e.secure != 1)
	{
		e.secure = 1;
		m1_save_servers();
	}
	if (c == -4)
	{
		speak("The file m1sapi.dll is missing from the game folder, so online play cannot start.", true, true, false);
		return false;
	}
	if (c != 1)
	{
		speak("Could not connect to " + e.name + " at " + e.host + ", port " + e.port + ".", true, true, false);
		return false;
	}
	json_object@ welcome = m1_online.wait_for("welcome", 10000);
	if (welcome is null)
	{
		speak("That address did not answer like a Manamon 1 server.", true, true, false);
		m1_online.close();
		return false;
	}
	m1_online.server_name = e.name;
	string motd = welcome.exists("motd") ? string(welcome["motd"]) : "";
	speak("Connected to " + string(welcome["server"]) + "." + (motd != "" ? " " + motd : ""), false, true, false);
	while (true)
	{
		if (create_account || e.username == "" || e.password == "")
		{
			string choice = "register";
			if (!create_account)
			{
				menu_reset(false);
				menu_add_item("Log in", "login", false);
				menu_add_item("Create an account", "register", false);
				int c = menu_run_extended("You need an account on " + e.name + ".", true, 1, true, false, true);
				if (c <= 0)
				{
					m1_online.close();
					return false;
				}
				choice = menu_get_item_name(c);
			}
			create_account = false;
			string name = input_box(choice == "register" ? "Create an account" : "Account name", choice == "register" ? "Choose an account name for " + e.name + " (3 to 24 letters, numbers, spaces, dots, dashes or underscores)." : "Your account name on " + e.name + ".", choice == "register" ? "" : e.username);
			if (name == "") continue;
			string pw = input_box("Password", choice == "register" ? "Choose a password (at least 10 characters)." : "Your password.");
			if (pw == "") continue;
			if (choice == "register")
			{
				json_object@ reg = m1_msg("register");
				reg["username"] = name;
				reg["password"] = pw;
				json_object@ rr = m1_request(reg, "register_result");
				if (rr is null) return false;
				speak(m1_reply_text(rr), true, true, false);
				if (!m1_reply_ok(rr)) continue;
				e.username = name;
				e.password = pw;
				m1_save_servers();
				if (!bool(rr["approved"]))
				{
					m1_online.close();
					return false;
				}
			}
			else
			{
				e.username = name;
				e.password = pw;
			}
		}
		json_object@ login = m1_msg("login");
		login["username"] = e.username;
		login["password"] = e.password;
		json_object@ lr = m1_request(login, "login_result");
		if (lr is null)
		{
			m1_online.close();
			return false;
		}
		if (m1_reply_ok(lr))
		{
			m1_online.logged_in = true;
			m1_online.username = string(lr["username"]);
			m1_online.role = string(lr["role"]);
			m1_save_servers();
			string text = m1_reply_text(lr);
			if (lr.exists("pending") && int(lr["pending"]) > 0)
			{
				text += " " + int(lr["pending"]) + " sign-ups are waiting for approval.";
			}
			speak(text, true, true, false);
			return true;
		}
		speak(m1_reply_text(lr), true, true, false);
		string msg = m1_reply_text(lr);
		if (msg.find("approval") >= 0 || msg.find("banned") >= 0)
		{
			m1_online.close();
			return false;
		}
		// wrong name or password: ask again
		e.password = "";
		wait(1100);
	}
	return false;
}

// Picks a server from the list (or offers to add one). Returns null when cancelled.
m1_server_entry@ m1_choose_server(const string&in title)
{
	m1_load_servers();
	while (true)
	{
		menu_reset(false);
		for (uint i = 0; i < m1_servers.length(); i++)
		{
			menu_add_item(m1_servers[i].name + ", " + m1_servers[i].host + " port " + m1_servers[i].port, "s" + i, false);
		}
		menu_add_item("Add a server", "add", false);
		int c = menu_run_extended(title, true, 1, true, false, true);
		if (c <= 0) return null;
		if (menu_get_item_name(c) == "add")
		{
			m1_add_server();
			continue;
		}
		return m1_servers[c - 1];
	}
	return null;
}

bool m1_add_server()
{
	string name = input_box("Add a server", "A name for this server, for example My friend's server.");
	if (name == "") return false;
	string host = input_box("Add a server", "The server's address (a host name or IP address).");
	if (host == "") return false;
	string port_text = input_box("Add a server", "The server's port. Leave blank for 8765.");
	int port = port_text == "" ? 8765 : int(string_to_number(port_text));
	if (port <= 0 || port > 65535)
	{
		speak("That is not a valid port.", true, true, false);
		return false;
	}
	m1_server_entry e;
	e.name = name;
	e.host = host.trim_whitespace();
	e.port = port;
	m1_servers.insert_last(e);
	m1_save_servers();
	speak(name + " added.", true, true, false);
	return true;
}

// File menu > Online servers: manage the list, sign in, change password, admin tools.
void m1_online_servers_menu()
{
	m1_load_servers();
	while (true)
	{
		menu_reset(false);
		for (uint i = 0; i < m1_servers.length(); i++)
		{
			string status = "";
			if (m1_online.logged_in && m1_online.server_name == m1_servers[i].name) status = ", signed in as " + m1_online.username;
			menu_add_item(m1_servers[i].name + ", " + m1_servers[i].host + " port " + m1_servers[i].port + status, "s" + i, false);
		}
		menu_add_item("Add a server", "add", false);
		int c = menu_run_extended("Online servers. " + m1_servers.length() + " servers.", true, 1, true, false, true);
		if (c <= 0) return;
		if (menu_get_item_name(c) == "add")
		{
			m1_add_server();
			continue;
		}
		m1_server_menu(c - 1);
	}
}

void m1_server_menu(int index)
{
	while (index < int(m1_servers.length()))
	{
		m1_server_entry@ e = m1_servers[index];
		bool here = m1_online.logged_in && m1_online.server_name == e.name;
		menu_reset(false);
		if (!here)
		{
			menu_add_item("Sign in", "signin", false);
			menu_add_item("Create an account", "register", false);
		}
		else
		{
			menu_add_item("Who is online", "who", false);
			menu_add_item("Change my password", "password", false);
			if (m1_online.role == "admin" || m1_online.role == "owner")
			{
				menu_add_item("Server administration", "admin", false);
			}
			menu_add_item("Sign out", "signout", false);
		}
		menu_add_item("Edit this server", "edit", false);
		menu_add_item("Forget saved password", "forget", false);
		menu_add_item("Remove this server", "remove", false);
		int c = menu_run_extended(e.name, true, 1, true, false, true);
		if (c <= 0) return;
		string k = menu_get_item_name(c);
		if (k == "signin") m1_online_sign_in(e);
		if (k == "register") m1_online_sign_in(e, true);
		if (k == "signout")
		{
			m1_online.close();
			speak("Signed out.", true, true, false);
		}
		if (k == "who")
		{
			json_object@ r = m1_request(m1_msg("who"), "who");
			if (r !is null)
			{
				json_array@ users = r.get_array("users");
				string text = users.length() + " online: ";
				for (uint i = 0; i < users.length(); i++) text += (i > 0 ? ", " : "") + string(users[i]);
				speak(text, true, true, false);
			}
		}
		if (k == "password")
		{
			string old = input_box("Change password", "Your current password.");
			if (old == "") continue;
			string nw = input_box("Change password", "Your new password (at least 10 characters).");
			if (nw == "") continue;
			json_object@ m = m1_msg("change_password");
			m["old"] = old;
			m["new"] = nw;
			json_object@ r = m1_request(m, "result");
			speak(m1_reply_text(r), true, true, false);
			if (m1_reply_ok(r))
			{
				e.password = nw;
				m1_save_servers();
			}
		}
		if (k == "admin") m1_admin_menu();
		if (k == "edit")
		{
			string name = input_box("Edit server", "Name.", e.name);
			if (name == "") continue;
			string host = input_box("Edit server", "Address.", e.host);
			if (host == "") continue;
			string port = input_box("Edit server", "Port.", "" + e.port);
			int p = int(string_to_number(port));
			if (p <= 0 || p > 65535) p = e.port;
			if (e.username != "") m1_cred_delete(m1_server_cred_target(e));
			if (host.lower() != e.host.lower() || p != e.port) e.secure = 0;
			e.name = name;
			e.host = host;
			e.port = p;
			m1_save_servers();
			speak("Saved.", true, true, false);
		}
		if (k == "forget")
		{
			e.password = "";
			m1_save_servers();
			speak("The saved password was removed.", true, true, false);
		}
		if (k == "remove")
		{
			if (m1_yes_no("Remove " + e.name + " from your list?"))
			{
				if (here) m1_online.close();
				if (e.username != "") m1_cred_delete(m1_server_cred_target(e));
				m1_servers.remove_at(index);
				m1_save_servers();
				return;
			}
		}
	}
}

// ---------------------------------------------------------------------------------------------
// Administration (owners and admins)

json_object@ m1_admin(const string&in action)
{
	json_object@ m = m1_msg("admin");
	m["action"] = action;
	return m;
}

void m1_admin_menu()
{
	while (m1_online.logged_in)
	{
		menu_reset(false);
		menu_add_item("Sign-ups waiting for approval", "pending", false);
		menu_add_item("All accounts", "users", false);
		if (m1_online.role == "owner")
		{
			menu_add_item("Server settings", "settings", false);
		}
		menu_add_item("Unknown gifts", "gifts", false);
		int c = menu_run_extended("Server administration", true, 1, true, false, true);
		if (c <= 0) return;
		string k = menu_get_item_name(c);
		if (k == "pending") m1_admin_pending();
		if (k == "users") m1_admin_users();
		if (k == "settings") m1_admin_settings();
		if (k == "gifts") m1_admin_gifts();
	}
}

void m1_admin_pending()
{
	while (true)
	{
		json_object@ r = m1_request(m1_admin("pending"), "result");
		if (r is null) return;
		json_array@ users = r.get_array("users");
		if (users is null || users.length() == 0)
		{
			speak("No sign-ups are waiting.", true, true, false);
			return;
		}
		menu_reset(false);
		for (uint i = 0; i < users.length(); i++) menu_add_item(string(users[i]), string(users[i]), false);
		int c = menu_run_extended("Sign-ups waiting for approval", true, 1, true, false, true);
		if (c <= 0) return;
		string name = string(users[c - 1]);
		menu_reset(false);
		menu_add_item("Approve", "approve", false);
		menu_add_item("Deny", "deny", false);
		int a = menu_run_extended(name, true, 1, true, false, true);
		if (a <= 0) continue;
		json_object@ m = m1_admin(menu_get_item_name(a));
		m["username"] = name;
		speak(m1_reply_text(m1_request(m, "result")), true, true, false);
	}
}

void m1_admin_users()
{
	while (true)
	{
		json_object@ r = m1_request(m1_admin("users"), "result");
		if (r is null) return;
		json_array@ users = r.get_array("users");
		menu_reset(false);
		for (uint i = 0; i < users.length(); i++)
		{
			json_object@ u = users.get_object(i);
			string text = string(u["username"]) + ", " + string(u["role"]);
			if (!bool(u["approved"])) text += ", waiting for approval";
			menu_add_item(text, string(u["username"]), false);
		}
		int c = menu_run_extended("All accounts. " + users.length() + " accounts.", true, 1, true, false, true);
		if (c <= 0) return;
		json_object@ u = users.get_object(c - 1);
		string name = string(u["username"]);
		menu_reset(false);
		if (!bool(u["approved"])) menu_add_item("Approve", "approve", false);
		menu_add_item("Disconnect", "kick", false);
		if (string(u["role"]) == "banned") menu_add_item("Unban", "unban", false);
		else menu_add_item("Ban", "ban", false);
		menu_add_item("Make user", "role:user", false);
		menu_add_item("Make admin", "role:admin", false);
		if (m1_online.role == "owner") menu_add_item("Make owner", "role:owner", false);
		menu_add_item("Set a new password", "reset_password", false);
		int a = menu_run_extended(name, true, 1, true, false, true);
		if (a <= 0) continue;
		string act = menu_get_item_name(a);
		json_object@ m;
		if (act.substr(0, 5) == "role:")
		{
			@m = m1_admin("set_role");
			m["role"] = act.substr(5);
		}
		else
		{
			@m = m1_admin(act);
		}
		m["username"] = name;
		if (act == "reset_password")
		{
			string pw = input_box("New password", "The new password for " + name + ".");
			if (pw == "") continue;
			m["password"] = pw;
		}
		if (act == "ban" && !m1_yes_no("Ban " + name + "?")) continue;
		speak(m1_reply_text(m1_request(m, "result")), true, true, false);
	}
}

void m1_admin_settings()
{
	while (true)
	{
		json_object@ r = m1_request(m1_admin("settings"), "result");
		if (r is null) return;
		bool auto_approve = bool(r["auto_approve"]);
		bool open = bool(r["registration_open"]);
		menu_reset(false);
		menu_add_item("New accounts need approval, currently " + on_or_off(!auto_approve), "approval", false);
		menu_add_item("Players can create accounts, currently " + on_or_off(open), "registration", false);
		int c = menu_run_extended("Server settings", true, 1, true, false, true);
		if (c <= 0) return;
		json_object@ m;
		if (menu_get_item_name(c) == "approval")
		{
			@m = m1_admin("set_auto_approve");
			m["value"] = !auto_approve;
		}
		else
		{
			@m = m1_admin("set_registration");
			m["value"] = !open;
		}
		speak(m1_reply_text(m1_request(m, "result")), true, true, false);
	}
}

// ---------------------------------------------------------------------------------------------
// Rooms: the network object the game's online code uses

const int M1_PEER = 1;  // the other player, as seen by the game

class m1_network
{
	network real;
	bool relay = false;      // through a server room instead of a direct connection
	bool hosting = false;
	bool joined = false;
	array<bgt_network_event@> pending;

	void queue_event(int type, int channel = 0, const string&in message = "")
	{
		bgt_network_event e;
		e.type = type;
		e.peer_id = M1_PEER;
		e.channel = channel;
		e.message = message;
		pending.insert_last(e);
	}

	bool setup_client(int channels, int max_peers)
	{
		relay = m1_use_server_room;
		hosting = false;
		joined = false;
		pending.resize(0);
		if (!relay) return real.setup_client(channels, max_peers);
		return true;
	}

	bool setup_server(int port, int channels, int max_peers)
	{
		relay = m1_use_server_room;
		hosting = true;
		joined = false;
		pending.resize(0);
		if (!relay) return real.setup_server(port, channels, max_peers);
		json_object@ m = m1_msg("host_room");
		m["kind"] = port == battle_port ? "battle" : "trade";
		m["name"] = m1_online.username + "'s " + (port == battle_port ? "battle" : "trade");
		json_object@ r = m1_request(m, "room_hosted");
		if (r is null) return false;
		speak("Your room is open on " + m1_online.server_name + ". Waiting for someone to join.", false, true, false);
		return true;
	}

	// In server mode the "address" is a room id from the room list.
	uint connect(const string&in address, int port)
	{
		if (!relay) return real.connect(address, port);
		json_object@ m = m1_msg("join_room");
		m["id"] = address;
		json_object@ r = m1_request(m, "join_result");
		if (!m1_reply_ok(r))
		{
			if (r !is null) speak(m1_reply_text(r), true, true, false);
			return 0;
		}
		joined = true;
		return M1_PEER;
	}

	bool send_reliable(uint peer, const string&in message, int channel)
	{
		if (!relay) return real.send_reliable(peer, message, channel);
		json_object@ m = m1_msg("relay");
		m["channel"] = channel;
		m["data"] = string_base64_encode(message);
		return m1_online.send(m);
	}

	bool disconnect_peer(uint peer)
	{
		if (!relay) return real.disconnect_peer(peer);
		m1_online.send(m1_msg("leave_room"));
		return true;
	}

	void destroy()
	{
		if (!relay)
		{
			real.destroy();
			return;
		}
		m1_online.send(m1_msg("leave_room"));
		relay = false;
		pending.resize(0);
	}

	bgt_network_event@ request_event()
	{
		if (!relay) return bgt_network_request_real(real);
		m1_online.pump();
		// Room messages become network events in the order they arrived (join before messages).
		for (uint i = 0; i < m1_online.inbox.length(); i++)
		{
			json_object@ o = m1_online.inbox[i];
			string t = string(o["type"]);
			if (t == "relay") queue_event(event_receive, int(o["channel"]), string_base64_decode(string(o["data"])));
			else if (t == "peer_joined") queue_event(event_connect);
			else if (t == "peer_left") queue_event(event_disconnect);
			else continue;
			m1_online.inbox.remove_at(i);
			i--;
		}
		if (!m1_online.connected && pending.length() == 0 && (hosting || joined))
		{
			hosting = false;
			joined = false;
			queue_event(event_disconnect);
		}
		m1_online_show_notices();
		if (pending.length() == 0)
		{
			bgt_network_event none;
			return none;
		}
		bgt_network_event@ e = pending[0];
		pending.remove_at(0);
		return e;
	}
}

// Set by the communication center before a trade or battle starts.
bool m1_use_server_room = false;

// Replaces the original Host room / Join room question (wireless_manager::setup).
// Returns 0 to cancel, 1 to host, 2 to join. Sets m1_use_server_room.
int m1_online_setup_choice()
{
	m1_use_server_room = false;
	menu_reset(false);
	menu_add_item("Through a server", "server", false);
	menu_add_item("Direct connection by IP address (the original way; the host forwards UDP ports 15000 and 15001)", "direct", false);
	int how = menu_run_extended("How do you want to connect?", true, 1, true, false, true);
	if (how <= 0) return 0;
	if (menu_get_item_name(how) == "server")
	{
		m1_server_entry@ e = m1_choose_server("Choose a server.");
		if (e is null) return 0;
		if (!m1_online_sign_in(e)) return 0;
		m1_use_server_room = true;
	}
	return multiple_choice("What do you want to do.", "Host room[nc]Join room", "question", true, true, true);
}

// Join room in server mode: choose an open room instead of typing an IP address. Returns the room
// id, or "" when cancelled.
string m1_choose_room()
{
	while (true)
	{
		json_object@ q = m1_msg("rooms");
		q["kind"] = network_port == battle_port ? "battle" : "trade";
		json_object@ r = m1_request(q, "rooms");
		if (r is null) return "";
		json_array@ rooms = r.get_array("rooms");
		menu_reset(false);
		int open = 0;
		for (uint i = 0; i < rooms.length(); i++)
		{
			json_object@ room = rooms.get_object(i);
			if (bool(room["full"])) continue;
			menu_add_item(string(room["name"]), string(room["id"]), false);
			open++;
		}
		menu_add_item("Refresh", "refresh", false);
		int c = menu_run_extended(open == 0 ? "No rooms are open yet. Choose Refresh to look again." : "Open rooms: " + open + ".", true, 1, true, false, true);
		if (c <= 0) return "";
		string id = menu_get_item_name(c);
		if (id == "refresh") continue;
		return id;
	}
	return "";
}

// ---------------------------------------------------------------------------------------------
// Unknown gifts from a server

void m1_admin_gifts()
{
	while (m1_online.logged_in)
	{
		json_object@ r = m1_request(m1_msg("gifts"), "gifts");
		if (r is null) return;
		json_array@ gifts = r.get_array("gifts");
		menu_reset(false);
		for (uint i = 0; i < gifts.length(); i++)
		{
			menu_add_item("Remove gift: " + string(gifts.get_object(i)["name"]), "g" + i, false);
		}
		menu_add_item("Create a new gift file", "create", false);
		menu_add_item("Upload a gift file", "upload", false);
		int c = menu_run_extended("Unknown gifts on this server: " + gifts.length() + ".", true, 1, true, false, true);
		if (c <= 0) return;
		string k = menu_get_item_name(c);
		if (k == "create")
		{
			make_new_gift();
			continue;
		}
		if (k == "upload")
		{
			array<string>@ files = m1_local_gift_files();
			menu_reset(false);
			for (uint i = 0; i < files.length(); i++) menu_add_item(files[i], files[i], false);
			menu_add_item("Browse for a gift file", "browse", false);
			int f = menu_run_extended("Upload which gift file? " + files.length() + " found in the game's gifts folder and game folder.", true, 1, true, false, true);
			if (f <= 0) continue;
			string path = menu_get_item_name(f);
			if (path == "browse") path = m1_clean_path(open_file_dialog("Manamon gift:mgft|All files:*", ""));
			if (path == "") continue;
			file gf;
			if (!gf.open(path, "rb"))
			{
				speak("That file could not be read.", true, true, false);
				continue;
			}
			string data = gf.read();
			gf.close();
			unknown_gift check;
			if (check.read_gift_from_memory(data) != "")
			{
				speak("That is not a working gift file.", true, true, false);
				continue;
			}
			string base = path;
			int slash = base.rfind("/");
			if (base.rfind("\\") > slash) slash = base.rfind("\\");
			if (slash >= 0) base = base.substr(slash + 1);
			string name = input_box("Gift name", "The name players see for this gift.", string_replace(base, ".mgft", "", false));
			if (name == "") continue;
			json_object@ m = m1_admin("add_gift");
			m["name"] = name;
			m["data"] = string_base64_encode(data);
			speak(m1_reply_text(m1_request(m, "result")), true, true, false);
			continue;
		}
		json_object@ g = gifts.get_object(c - 1);
		if (!m1_yes_no("Remove the gift " + string(g["name"]) + " from the server?")) continue;
		json_object@ m = m1_admin("remove_gift");
		m["id"] = int(g["id"]);
		speak(m1_reply_text(m1_request(m, "result")), true, true, false);
	}
}

// Replaces download_gift: gifts come from a server in the player's list.
void m1_download_gift_from_server()
{
	m1_server_entry@ e = m1_choose_server("Check for gifts on which server?");
	if (e is null) return;
	if (!m1_online_sign_in(e)) return;
	speak("Searching for gift.", false, true, true);
	json_object@ r = m1_request(m1_msg("gifts"), "gifts");
	if (r is null) return;
	json_array@ gifts = r.get_array("gifts");
	if (gifts is null || gifts.length() == 0)
	{
		speak("There currently are no gifts available for download.", true, true, false);
		return;
	}
	int pick = 0;
	if (gifts.length() > 1)
	{
		menu_reset(false);
		for (uint i = 0; i < gifts.length(); i++) menu_add_item(string(gifts.get_object(i)["name"]), "g" + i, false);
		int c = menu_run_extended("Gifts available: " + gifts.length() + ". Choose one.", true, 1, true, false, true);
		if (c <= 0) return;
		pick = c - 1;
	}
	string data = string_base64_decode(string(gifts.get_object(pick)["data"]));
	unknown_gift@ g = unknown_gift();
	string result = g.read_gift_from_memory(data);
	if (result == "nogift")
	{
		speak("There currently are no gifts available for download.", true, true, false);
		return;
	}
	if (result == "")
	{
		g.give();
		return;
	}
	speak(result, true, true, false);
}
