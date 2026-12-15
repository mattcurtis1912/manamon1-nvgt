"""Replace raw NUL bytes in a source file with the AngelScript escape \\x00."""
import sys

p = sys.argv[1]
data = open(p, 'rb').read()
fixed = data.replace(b'\x00', b'\\x00')
open(p, 'wb').write(fixed)
print('replaced', data.count(b'\x00'), 'NUL bytes')
