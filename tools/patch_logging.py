"""Rewrite the compat layer's logging (buffered) and pump (loading-only) helpers."""
import re

p = r'E:\manamon1-nvgt\src\bgt_m1_compat.nvgt'
s = open(p, 'rb').read().decode('utf-8')
BS = chr(92)
CRLF = BS + 'r' + BS + 'n'


def replace_func(src, header_regex, new_text):
    m = re.search(header_regex, src, re.M)
    if not m:
        raise SystemExit('not found: ' + header_regex)
    start = m.start()
    depth = 0
    i = src.index('{', start)
    while True:
        if src[i] == '{':
            depth += 1
        elif src[i] == '}':
            depth -= 1
            if depth == 0:
                break
        i += 1
    return src[:start] + new_text + src[i + 1:]


# m1_pump: only refresh the window during long stretches without a wait() (loading)
s = replace_func(s, r'^void m1_pump\(\) \{', '''void m1_pump() {
	// Only during long stretches of work without a wait() (i.e. loading); never during normal play,
	// where the game's own wait() calls keep the window responsive.
	if (m1_wait_timer.elapsed >= 250 && m1_pump_timer.elapsed >= 30) {
		m1_pump_timer.restart();
		refresh_window();
	}
}
timer m1_wait_timer;
void m1_wait(int ms) {
	wait(ms);
	m1_wait_timer.restart();
}''')

# speech log: buffered
s = s.replace('bool m1_speech_log_started = false;\n', '')
s = replace_func(s, r'^void m1_log_speech\(const string&in text\) \{', '''array<string> m1_speech_buf;
timer m1_speech_flush_timer;
bool m1_speech_log_started = false;
void m1_log_speech(const string&in text) {
	m1_speech_buf.insert_last(text);
	if (m1_speech_buf.length() >= 40 || m1_speech_flush_timer.elapsed >= 3000) m1_flush_logs();
}''')

# debug log: buffered
s = s.replace('bool m1_debug_started = false;\n', '')
s = replace_func(s, r'^void m1_debug\(const string&in text\) \{', '''array<string> m1_debug_buf;
bool m1_debug_started = false;
void m1_debug(const string&in text) {
	m1_debug_buf.insert_last(text);
	if (m1_debug_buf.length() >= 200 || m1_speech_flush_timer.elapsed >= 3000) m1_flush_logs();
}
// Writes buffered speech/debug log lines (few writes instead of one per line, so no hitches).
void m1_flush_logs() {
	m1_speech_flush_timer.restart();
	if (!m1_speech_buf.is_empty()) {
		file f;
		if (f.open("speech.log", m1_speech_log_started ? "ab" : "wb")) {
			m1_speech_log_started = true;
			f.write(join(m1_speech_buf, "CRLF") + "CRLF");
			f.close();
		}
		m1_speech_buf.resize(0);
	}
	if (!m1_debug_buf.is_empty()) {
		file f;
		if (f.open("m1_debug.log", m1_debug_started ? "ab" : "wb")) {
			m1_debug_started = true;
			f.write(join(m1_debug_buf, "CRLF") + "CRLF");
			f.close();
		}
		m1_debug_buf.resize(0);
	}
}'''.replace('CRLF', CRLF))

# flush on exit
s = s.replace('void m1_exit(int code = 0) {\n', 'void m1_exit(int code = 0) {\n\tm1_flush_logs();\n', 1)
open(p, 'wb').write(s.encode('utf-8'))
print('ok')
