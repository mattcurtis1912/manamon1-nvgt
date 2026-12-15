"""Generate game/preloadtest.nvgt: loads every sound the game preloads and logs failures."""
import os
import re

here = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(here, '..', 'src', 'manamon1_decompiled.as'), encoding='utf-8').read()
names = re.findall(r'preload_add\("([^"]*)"\)', src)
body = ', '.join('"%s"' % n for n in names)
script = r'''#include "bgt_compat.nvgt"
void w(string s) { file f; f.open("preloadtest.log", "ab"); f.write(s + "\r\n"); f.close(); }
void main() {
	w("storage: " + set_sound_storage("data.dat"));
	sound s1;
	w("single 3.wav: " + s1.load("sounds/steps/rubble/3.wav") + " active " + s1.active);
	array<string> names = {BODY};
	array<sound@> keep;
	int fails = 0;
	for (uint i = 0; i < names.length(); i++) {
		sound@ s = sound();
		s.load(names[i]);
		if (!s.active) { fails++; w("FAIL " + i + " " + names[i]); }
		keep.insert_last(s);
	}
	w("done, loaded " + names.length() + " fails " + fails);
	exit();
}
'''.replace('BODY', body)
open(os.path.join(here, '..', 'game', 'preloadtest.nvgt'), 'w', encoding='utf-8').write(script)
print(len(names), 'sounds')
