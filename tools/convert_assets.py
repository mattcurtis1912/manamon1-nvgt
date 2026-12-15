"""Convert the original Manamon 1 data.dat (BGT pack) into plain files for the NVGT port.

- Sounds (SWCR entries) are AES-256-ECB encrypted with key SHA-256(sound password); they are
  decrypted natively here.
- Room maps are encrypted with BGT's string_encrypt (custom key derivation + AES); they are
  decrypted by running BGT's own routines from rpg.exe in the Unicorn emulator (bgtemu.py).

Usage: python convert_assets.py [manamon_install_dir] [output_dir]
"""
import hashlib
import os
import struct
import sys
import time

from Cryptodome.Cipher import AES

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

DEFAULT_SRC = r"C:\Program Files (x86)\VGStorm.com\Manamon"
# The 64-byte password BGT receives from set_sound_decryption_key(get("..."), false).
SOUND_PASSWORD = bytes.fromhex(
    'dabdeae095fc3fb966c694cd2bfbbf65bbab194170493cf721f55067139c1409'
    'a3e12bed60e9adff3b470beec819becfd8904f0d1d22392367928d37e61746ce')
ROOM_KEY = b"ze\x00levelinfo\x00dic\x000x08012373\x00ab00ffffffff"


def iter_pack(path):
    with open(path, 'rb') as f:
        hdr = f.read(16)
        if hdr[:4] != b'SFPv':
            raise ValueError('not a BGT pack: %s' % path)
        count = struct.unpack('<I', hdr[8:12])[0]
        pos = 16
        for _ in range(count):
            f.seek(pos)
            eh = f.read(16)
            nl = struct.unpack('<I', eh[4:8])[0]
            sz = struct.unpack('<I', eh[12:16])[0]
            name = f.read(nl).decode('latin-1')
            data = f.read(sz)
            pos += 16 + nl + sz
            yield name, data


def decrypt_sound(data, cipher):
    if data[:4] != b'SWCR':
        raise ValueError('not an encrypted sound')
    size = struct.unpack('<I', data[4:8])[0]
    if cipher.decrypt(data[16:32]) != b'\0' * 16:
        raise ValueError('wrong sound key')
    return cipher.decrypt(data[32:])[:size]


class BGTStringCrypto:
    """BGT string_decrypt via emulation of rpg.exe."""

    def __init__(self):
        from bgtemu import BGTEmu
        self.emu = BGTEmu()
        self.keys = {}

    def derived_key(self, key):
        if key not in self.keys:
            e = self.emu
            kp = e.write(key)
            self.keys[key] = e.call(0x44F040, ecx=kp, edx=len(key))[0]
        return self.keys[key]

    def decrypt(self, data, key):
        e = self.emu
        dk = self.derived_key(key)
        mark = e.heap_top
        inp = e.write(data)
        blk = e.alloc(len(data) + 1 + 4 + 16)
        e.uc.mem_write(blk, struct.pack('<I', len(data) + 1))
        r, _ = e.call(0x489C10, ecx=dk, args=(blk, inp, len(data), blk + 4))
        if r & 0x80000000:
            raise ValueError('string_decrypt failed (%d)' % (r - (1 << 32)))
        out = e.read(blk + 4, r)
        e.heap_top = mark  # release scratch memory
        return out


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SRC
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'game')
    dst = os.path.abspath(dst)
    sound_cipher = AES.new(hashlib.sha256(SOUND_PASSWORD).digest(), AES.MODE_ECB)
    crypto = None
    t0 = time.time()
    counts = {'sounds': 0, 'rooms': 0, 'other': 0}
    for name, data in iter_pack(os.path.join(src, 'data.dat')):
        out_path = os.path.join(dst, *name.replace('\\', '/').split('/'))
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        if data[:4] == b'SWCR':
            plain = decrypt_sound(data, sound_cipher)
            counts['sounds'] += 1
        elif name.lower().startswith('rooms/'):
            if crypto is None:
                crypto = BGTStringCrypto()
            plain = crypto.decrypt(data, ROOM_KEY)
            counts['rooms'] += 1
        else:
            plain = data
            counts['other'] += 1
        with open(out_path, 'wb') as f:
            f.write(plain)
    # loose files the game reads from its install folder
    for rel in ('data/tamerdata.dat',):
        p = os.path.join(src, *rel.split('/'))
        if os.path.exists(p):
            q = os.path.join(dst, *rel.split('/'))
            os.makedirs(os.path.dirname(q), exist_ok=True)
            with open(p, 'rb') as a, open(q, 'wb') as b:
                b.write(a.read())
    print('converted %r in %.1fs to %s' % (counts, time.time() - t0, dst))


if __name__ == '__main__':
    main()
