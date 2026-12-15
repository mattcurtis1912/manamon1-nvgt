p = r'E:\manamon1-nvgt\src\bgt_m1_compat.nvgt'
s = open(p, 'rb').read()
bs = chr(92).encode()
esc = b'"' + bs + b'r' + bs + b'n"'
start = s.find(b'join(m1_trace_buf, ')
end = s.find(b');', start) + 2
new = b'join(m1_trace_buf, ' + esc + b') + ' + esc + b');'
s = s[:start] + new + s[end:]
open(p, 'wb').write(s)
print(repr(s[start:start + 60]))
