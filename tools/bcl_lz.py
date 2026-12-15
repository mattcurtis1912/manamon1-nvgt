import sys

def rvar(b, i):
    y = 0
    while True:
        c = b[i]; i += 1
        y = (y << 7) | (c & 0x7f)
        if not c & 0x80:
            return y, i

def lz_uncompress(inp, insize=None):
    if insize is None:
        insize = len(inp)
    marker = inp[0]
    i = 1
    out = bytearray()
    while i < insize:
        s = inp[i]; i += 1
        if s == marker:
            if inp[i] == 0:
                out.append(marker); i += 1
            else:
                length, i = rvar(inp, i)
                offset, i = rvar(inp, i)
                if offset > len(out) or offset == 0:
                    raise ValueError("bad offset %d at in %d out %d" % (offset, i, len(out)))
                for _ in range(length):
                    out.append(out[-offset])
        else:
            out.append(s)
    return bytes(out)

if __name__ == "__main__":
    d = open(sys.argv[1], 'rb').read()
    start = int(sys.argv[2], 0)
    end = int(sys.argv[3], 0) if len(sys.argv) > 3 else len(d)
    try:
        out = lz_uncompress(d[start:end])
    except Exception as e:
        print("error", e)
        raise
    open(sys.argv[4] if len(sys.argv) > 4 else 'out.bin', 'wb').write(out)
    print("out", len(out))
