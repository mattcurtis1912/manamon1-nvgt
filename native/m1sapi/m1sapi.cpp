// m1sapi.dll - minimal SAPI 5 speech for the Manamon 1 NVGT port.
//
// NVGT's built-in tts_voice hangs on systems with many SAPI voices installed (it appears to load
// every voice up front). This DLL talks to SAPI directly on its own worker thread, so the game
// never blocks: speak/stop calls just queue a command.
//
// Exported C functions (called from NVGT through the `library` object):
//   int  m1sapi_init()                     start the worker; 1 on success
//   int  m1sapi_speak(const char* utf8, int interrupt)
//   int  m1sapi_stop()
//   int  m1sapi_is_speaking()
//   int  m1sapi_set_rate(int rate)          -10..10
//   int  m1sapi_set_volume(int volume)      0..100
//   int  m1sapi_set_pitch(int pitch)        -10..10
//   int  m1sapi_voice_count()
//   int  m1sapi_write_voice_names(const char* path)  names, one per line (UTF-8)
//   int  m1sapi_set_voice(int index)
//   int  m1sapi_get_voice()

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <sapi.h>
#include <atomic>
#include <condition_variable>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#define EXPORT extern "C" __declspec(dllexport)

namespace {

enum class Cmd { Speak, Stop, Rate, Volume, Voice };

struct Command {
	Cmd type;
	std::wstring text;
	int value = 0;
	bool interrupt = false;
};

std::mutex g_mutex;
std::condition_variable g_cv;
std::deque<Command> g_queue;
std::thread g_worker;
std::atomic<bool> g_ready{false};
std::atomic<bool> g_failed{false};
std::atomic<bool> g_stop{false};
std::atomic<bool> g_exited{false};
std::atomic<bool> g_speaking{false};
std::atomic<int> g_pitch{0};
std::atomic<int> g_voice{-1};

std::mutex g_names_mutex;
std::vector<std::string> g_names;     // UTF-8 voice descriptions
std::vector<ISpObjectToken*> g_tokens; // worker-thread only, same order as g_names

std::wstring utf8_to_wide(const char* s) {
	if (!s) return std::wstring();
	int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, nullptr, 0);
	if (n <= 0) return std::wstring();
	std::wstring w(n - 1, L'\0');
	MultiByteToWideChar(CP_UTF8, 0, s, -1, &w[0], n);
	return w;
}

std::string wide_to_utf8(const wchar_t* s) {
	if (!s) return std::string();
	int n = WideCharToMultiByte(CP_UTF8, 0, s, -1, nullptr, 0, nullptr, nullptr);
	if (n <= 0) return std::string();
	std::string r(n - 1, '\0');
	WideCharToMultiByte(CP_UTF8, 0, s, -1, &r[0], n, nullptr, nullptr);
	return r;
}

std::wstring xml_escape(const std::wstring& s) {
	std::wstring r;
	r.reserve(s.size() + 16);
	for (wchar_t c : s) {
		switch (c) {
		case L'&': r += L"&amp;"; break;
		case L'<': r += L"&lt;"; break;
		case L'>': r += L"&gt;"; break;
		default: r += c;
		}
	}
	return r;
}

void enumerate_voices() {
	ISpObjectTokenCategory* cat = nullptr;
	if (FAILED(CoCreateInstance(CLSID_SpObjectTokenCategory, nullptr, CLSCTX_ALL, IID_ISpObjectTokenCategory, (void**)&cat))) return;
	if (FAILED(cat->SetId(SPCAT_VOICES, FALSE))) { cat->Release(); return; }
	IEnumSpObjectTokens* tokens = nullptr;
	if (FAILED(cat->EnumTokens(nullptr, nullptr, &tokens))) { cat->Release(); return; }
	ULONG count = 0;
	tokens->GetCount(&count);
	std::vector<std::string> names;
	std::vector<ISpObjectToken*> toks;
	for (ULONG i = 0; i < count; i++) {
		ISpObjectToken* token = nullptr;
		if (FAILED(tokens->Item(i, &token)) || !token) continue;
		WCHAR* desc = nullptr;
		token->GetStringValue(nullptr, &desc);
		names.push_back(wide_to_utf8(desc ? desc : L"(unknown voice)"));
		toks.push_back(token);
		if (desc) CoTaskMemFree(desc);
	}
	tokens->Release();
	cat->Release();
	g_tokens.swap(toks);
	std::lock_guard<std::mutex> lock(g_names_mutex);
	g_names.swap(names);
}

void worker_main() {
	if (FAILED(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED))) {
		g_failed = true;
		return;
	}
	{
		ISpVoice* voice = nullptr;
		if (FAILED(CoCreateInstance(CLSID_SpVoice, nullptr, CLSCTX_ALL, IID_ISpVoice, (void**)&voice))) {
			g_failed = true;
			CoUninitialize();
			return;
		}
		enumerate_voices();
		g_ready = true;
		while (!g_stop) {
			Command c;
			{
				std::unique_lock<std::mutex> lock(g_mutex);
				g_cv.wait_for(lock, std::chrono::milliseconds(20), [] { return !g_queue.empty() || g_stop.load(); });
				if (g_stop) break;
				if (g_queue.empty()) {
					SPVOICESTATUS st{};
					if (SUCCEEDED(voice->GetStatus(&st, nullptr)))
						g_speaking = st.dwRunningState == SPRS_IS_SPEAKING;
					continue;
				}
				c = std::move(g_queue.front());
				g_queue.pop_front();
			}
			switch (c.type) {
			case Cmd::Speak: {
				std::wstring xml = L"<pitch absmiddle=\"" + std::to_wstring(g_pitch.load()) + L"\">" +
					xml_escape(c.text) + L"</pitch>";
				DWORD flags = SPF_ASYNC | SPF_IS_XML;
				if (c.interrupt) flags |= SPF_PURGEBEFORESPEAK;
				voice->Speak(xml.c_str(), flags, nullptr);
				g_speaking = true;
				break;
			}
			case Cmd::Stop:
				voice->Speak(nullptr, SPF_PURGEBEFORESPEAK, nullptr);
				g_speaking = false;
				break;
			case Cmd::Rate:
				voice->SetRate(c.value);
				break;
			case Cmd::Volume:
				voice->SetVolume((USHORT)c.value);
				break;
			case Cmd::Voice: {
				if (c.value >= 0 && c.value < (int)g_tokens.size()) {
					voice->Speak(nullptr, SPF_PURGEBEFORESPEAK, nullptr);
					if (SUCCEEDED(voice->SetVoice(g_tokens[c.value]))) g_voice = c.value;
				}
				break;
			}
			}
		}
		voice->Speak(nullptr, SPF_PURGEBEFORESPEAK, nullptr);
		for (auto t : g_tokens) t->Release();
		g_tokens.clear();
		voice->Release();
	}
	CoUninitialize();
	g_exited = true;
}

void push(Command c) {
	{
		std::lock_guard<std::mutex> lock(g_mutex);
		if (c.type == Cmd::Speak && c.interrupt) {
			// drop queued speech that would be purged anyway
			std::deque<Command> keep;
			for (auto& q : g_queue)
				if (q.type != Cmd::Speak) keep.push_back(std::move(q));
			g_queue.swap(keep);
		}
		g_queue.push_back(std::move(c));
	}
	g_cv.notify_one();
}

} // namespace

EXPORT int m1sapi_init() {
	if (g_ready) return 1;
	if (!g_worker.joinable()) {
		g_worker = std::thread(worker_main);
		g_worker.detach();
	}
	for (int i = 0; i < 300 && !g_ready && !g_failed; i++) Sleep(10);
	return g_ready ? 1 : 0;
}

EXPORT int m1sapi_speak(const char* utf8, int interrupt) {
	if (!g_ready && !m1sapi_init()) return 0;
	Command c{Cmd::Speak};
	c.text = utf8_to_wide(utf8);
	c.interrupt = interrupt != 0;
	push(std::move(c));
	return 1;
}

EXPORT int m1sapi_stop() {
	if (!g_ready) return 0;
	push(Command{Cmd::Stop});
	return 1;
}

EXPORT int m1sapi_is_speaking() {
	if (!g_ready) return 0;
	std::lock_guard<std::mutex> lock(g_mutex);
	for (auto& q : g_queue)
		if (q.type == Cmd::Speak) return 1;
	return g_speaking ? 1 : 0;
}

EXPORT int m1sapi_set_rate(int rate) {
	if (!g_ready && !m1sapi_init()) return 0;
	Command c{Cmd::Rate};
	c.value = rate < -10 ? -10 : rate > 10 ? 10 : rate;
	push(std::move(c));
	return 1;
}

EXPORT int m1sapi_set_volume(int volume) {
	if (!g_ready && !m1sapi_init()) return 0;
	Command c{Cmd::Volume};
	c.value = volume < 0 ? 0 : volume > 100 ? 100 : volume;
	push(std::move(c));
	return 1;
}

EXPORT int m1sapi_set_pitch(int pitch) {
	g_pitch = pitch < -10 ? -10 : pitch > 10 ? 10 : pitch;
	return 1;
}

EXPORT int m1sapi_voice_count() {
	if (!g_ready && !m1sapi_init()) return 0;
	std::lock_guard<std::mutex> lock(g_names_mutex);
	return (int)g_names.size();
}

// Writes the voice names (UTF-8, one per line) to `path`; returns the number of voices.
// (NVGT's library object cannot receive strings from native code, so names go through a file.)
EXPORT int m1sapi_write_voice_names(const char* path) {
	if (!g_ready && !m1sapi_init()) return 0;
	std::lock_guard<std::mutex> lock(g_names_mutex);
	HANDLE h = CreateFileW(utf8_to_wide(path).c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
	if (h == INVALID_HANDLE_VALUE) return 0;
	for (auto& n : g_names) {
		std::string line = n + "\r\n";
		DWORD written = 0;
		WriteFile(h, line.data(), (DWORD)line.size(), &written, nullptr);
	}
	CloseHandle(h);
	return (int)g_names.size();
}

EXPORT int m1sapi_set_voice(int index) {
	if (!g_ready && !m1sapi_init()) return 0;
	{
		std::lock_guard<std::mutex> lock(g_names_mutex);
		if (index < 0 || index >= (int)g_names.size()) return 0;
	}
	Command c{Cmd::Voice};
	c.value = index;
	push(std::move(c));
	return 1;
}

EXPORT int m1sapi_get_voice() {
	return g_voice;
}

// Stops the speech thread; call before the game exits (otherwise unloading the DLL while the
// thread runs can hang the process on exit).
EXPORT int m1sapi_shutdown() {
	if (!g_ready) return 1;
	g_stop = true;
	g_cv.notify_all();
	for (int i = 0; i < 200 && !g_exited; i++) Sleep(10);
	g_ready = false;
	return g_exited ? 1 : 0;
}

// ---------------------------------------------------------------------------------------------
// Windows Credential Manager (protected by DPAPI for the signed-in Windows user).
// The game keeps remembered server passwords here instead of in its settings files.
#include <wincred.h>
#pragma comment(lib, "advapi32.lib")

static std::string g_cred;  // last secret read; wiped by m1cred_clear

EXPORT int m1cred_write(const char* target, const char* user, const char* secret) {
	std::wstring t = utf8_to_wide(target), u = utf8_to_wide(user);
	size_t len = secret ? strlen(secret) : 0;
	if (t.empty() || len > CRED_MAX_CREDENTIAL_BLOB_SIZE) return 0;
	CREDENTIALW c = {};
	c.Type = CRED_TYPE_GENERIC;
	c.TargetName = &t[0];
	c.UserName = u.empty() ? nullptr : &u[0];
	c.CredentialBlobSize = (DWORD)len;
	c.CredentialBlob = (LPBYTE)secret;
	c.Persist = CRED_PERSIST_LOCAL_MACHINE;
	return CredWriteW(&c, 0) ? 1 : 0;
}

// Reads a secret into a private buffer; returns its length in bytes, or -1 when there is none.
EXPORT int m1cred_read(const char* target) {
	SecureZeroMemory(g_cred.data(), g_cred.size());
	g_cred.clear();
	std::wstring t = utf8_to_wide(target);
	PCREDENTIALW c = nullptr;
	if (t.empty() || !CredReadW(t.c_str(), CRED_TYPE_GENERIC, 0, &c)) return -1;
	g_cred.assign((const char*)c->CredentialBlob, c->CredentialBlobSize);
	SecureZeroMemory(c->CredentialBlob, c->CredentialBlobSize);
	CredFree(c);
	return (int)g_cred.size();
}

// Address of the buffer filled by m1cred_read (read it, then call m1cred_clear).
EXPORT const char* m1cred_buffer() {
	return g_cred.c_str();
}

EXPORT int m1cred_clear() {
	SecureZeroMemory(g_cred.data(), g_cred.size());
	g_cred.clear();
	return 1;
}

EXPORT int m1cred_delete(const char* target) {
	std::wstring t = utf8_to_wide(target);
	if (t.empty()) return 0;
	return CredDeleteW(t.c_str(), CRED_TYPE_GENERIC, 0) ? 1 : (GetLastError() == ERROR_NOT_FOUND ? 1 : 0);
}

// ---------------------------------------------------------------------------------------------
// WebSocket connections through WinHTTP, so encrypted connections (wss://) verify the server's
// certificate against the Windows certificate store. (NVGT's own https client accepts any
// certificate, which would let an impostor server read passwords.)
#include <winhttp.h>
#include <map>
#pragma comment(lib, "winhttp.lib")

namespace {
struct WsConn {
	HINTERNET session = nullptr, connect = nullptr, ws = nullptr;
	std::thread reader;
	std::mutex m;
	std::deque<std::string> inbox;
	std::atomic<bool> closed{false};
};
std::mutex g_ws_mutex;
std::map<int, WsConn*> g_ws;
int g_ws_next = 1;
std::string g_ws_msg;
DWORD g_ws_error = 0;

WsConn* ws_get(int h) {
	std::lock_guard<std::mutex> lock(g_ws_mutex);
	auto it = g_ws.find(h);
	return it == g_ws.end() ? nullptr : it->second;
}

void ws_reader(WsConn* c) {
	std::vector<char> buf(65536);
	std::string message;
	for (;;) {
		DWORD read = 0;
		WINHTTP_WEB_SOCKET_BUFFER_TYPE type;
		DWORD r = WinHttpWebSocketReceive(c->ws, buf.data(), (DWORD)buf.size(), &read, &type);
		if (r != NO_ERROR || type == WINHTTP_WEB_SOCKET_CLOSE_BUFFER_TYPE) break;
		message.append(buf.data(), read);
		if (type == WINHTTP_WEB_SOCKET_UTF8_MESSAGE_BUFFER_TYPE || type == WINHTTP_WEB_SOCKET_BINARY_MESSAGE_BUFFER_TYPE) {
			std::lock_guard<std::mutex> lock(c->m);
			c->inbox.push_back(std::move(message));
			message.clear();
		}
	}
	c->closed = true;
}

void ws_free(WsConn* c) {
	if (c->ws) WinHttpWebSocketClose(c->ws, WINHTTP_WEB_SOCKET_SUCCESS_CLOSE_STATUS, nullptr, 0);
	if (c->ws) WinHttpCloseHandle(c->ws);
	if (c->reader.joinable()) c->reader.join();
	if (c->connect) WinHttpCloseHandle(c->connect);
	if (c->session) WinHttpCloseHandle(c->session);
	delete c;
}
}  // namespace

// Connects; returns a handle (> 0) or -1 cannot connect, -2 certificate not trusted,
// -3 not a WebSocket server. m1ws_last_error gives the Windows error code.
EXPORT int m1ws_connect(const char* host, int port, int secure, int timeout_ms) {
	g_ws_error = 0;
	WsConn* c = new WsConn();
	std::wstring whost = utf8_to_wide(host);
	c->session = WinHttpOpen(L"Manamon 1 NVGT", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
	if (!c->session) { g_ws_error = GetLastError(); ws_free(c); return -1; }
	WinHttpSetTimeouts(c->session, timeout_ms, timeout_ms, timeout_ms, timeout_ms);
	c->connect = WinHttpConnect(c->session, whost.c_str(), (INTERNET_PORT)port, 0);
	if (!c->connect) { g_ws_error = GetLastError(); ws_free(c); return -1; }
	HINTERNET req = WinHttpOpenRequest(c->connect, L"GET", L"/", nullptr, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, secure ? WINHTTP_FLAG_SECURE : 0);
	if (!req) { g_ws_error = GetLastError(); ws_free(c); return -1; }
	WinHttpSetOption(req, WINHTTP_OPTION_UPGRADE_TO_WEB_SOCKET, nullptr, 0);
	if (!WinHttpSendRequest(req, WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0) || !WinHttpReceiveResponse(req, nullptr)) {
		g_ws_error = GetLastError();
		WinHttpCloseHandle(req);
		ws_free(c);
		return g_ws_error == ERROR_WINHTTP_SECURE_FAILURE ? -2 : -1;
	}
	DWORD status = 0, size = sizeof(status);
	WinHttpQueryHeaders(req, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX, &status, &size, WINHTTP_NO_HEADER_INDEX);
	if (status != 101) { WinHttpCloseHandle(req); ws_free(c); return -3; }
	c->ws = WinHttpWebSocketCompleteUpgrade(req, 0);
	WinHttpCloseHandle(req);
	if (!c->ws) { g_ws_error = GetLastError(); ws_free(c); return -3; }
	c->reader = std::thread(ws_reader, c);
	std::lock_guard<std::mutex> lock(g_ws_mutex);
	int h = g_ws_next++;
	g_ws[h] = c;
	return h;
}

EXPORT int m1ws_last_error() {
	return (int)g_ws_error;
}

EXPORT int m1ws_send(int h, const char* utf8) {
	WsConn* c = ws_get(h);
	if (!c || c->closed || !utf8) return 0;
	DWORD len = (DWORD)strlen(utf8);
	return WinHttpWebSocketSend(c->ws, WINHTTP_WEB_SOCKET_UTF8_MESSAGE_BUFFER_TYPE, (PVOID)utf8, len) == NO_ERROR ? 1 : 0;
}

// Takes the next received message into a buffer: returns its length, -1 when none is waiting,
// -2 when the connection is closed and nothing is left. Read it with m1ws_message.
EXPORT int m1ws_next(int h) {
	WsConn* c = ws_get(h);
	if (!c) return -2;
	std::lock_guard<std::mutex> lock(c->m);
	if (c->inbox.empty()) return c->closed ? -2 : -1;
	g_ws_msg = std::move(c->inbox.front());
	c->inbox.pop_front();
	return (int)g_ws_msg.size();
}

EXPORT const char* m1ws_message() {
	return g_ws_msg.c_str();
}

EXPORT int m1ws_close(int h) {
	WsConn* c = nullptr;
	{
		std::lock_guard<std::mutex> lock(g_ws_mutex);
		auto it = g_ws.find(h);
		if (it == g_ws.end()) return 0;
		c = it->second;
		g_ws.erase(it);
	}
	ws_free(c);
	return 1;
}
