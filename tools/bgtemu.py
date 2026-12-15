"""Run pieces of the BGT runtime (rpg.exe) in the Unicorn CPU emulator.

Used to reproduce BGT's exact crypto (string_decrypt key derivation, AES modes) without
re-implementing it by hand. Allocation/free helpers of the statically linked CRT are replaced by
Python implementations; everything else runs as original machine code.
"""
import struct
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_32, UC_HOOK_CODE, UC_HOOK_MEM_UNMAPPED, UcError
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_ESP, UC_X86_REG_EIP

EXE = r"C:\Program Files (x86)\VGStorm.com\Manamon\rpg.exe"
STACK = 0x0F000000
STACK_SIZE = 0x00400000
HEAP = 0x10000000
HEAP_SIZE = 0x08000000
MAGIC_RET = 0x0EFF0000

# CRT helpers in rpg.exe (addresses at image base 0x400000)
ALLOC_FASTCALL = {0x4450F0}           # size in ECX, returns pointer
ALLOC_CDECL = {0x49F955, 0x4A03D8}    # malloc / operator new: size on stack
FREE_CDECL = {0x49F905, 0x4A03A0, 0x446610, 0x4A0321, 0x445400}


class BGTEmu:
    def __init__(self):
        pe = pefile.PE(EXE)
        self.base = pe.OPTIONAL_HEADER.ImageBase
        img = pe.get_memory_mapped_image()
        size = (len(img) + 0xFFF) & ~0xFFF
        uc = Uc(UC_ARCH_X86, UC_MODE_32)
        uc.mem_map(self.base, size)
        uc.mem_write(self.base, img)
        uc.mem_map(STACK, STACK_SIZE)
        uc.mem_map(HEAP, HEAP_SIZE)
        uc.mem_map(MAGIC_RET, 0x1000)
        self.uc = uc
        self.heap_top = HEAP + 0x1000
        self.unmapped = []
        uc.hook_add(UC_HOOK_CODE, self._code_hook)
        uc.hook_add(UC_HOOK_MEM_UNMAPPED, self._unmapped_hook)

    # ---------- memory helpers ----------
    def alloc(self, n):
        p = self.heap_top
        self.heap_top += (n + 15) & ~15
        self.uc.mem_write(p, b'\0' * n)
        return p

    def write(self, data):
        p = self.alloc(len(data) + 1)
        self.uc.mem_write(p, data + b'\0')
        return p

    def read(self, p, n):
        return bytes(self.uc.mem_read(p, n))

    def u32(self, p):
        return struct.unpack('<I', self.read(p, 4))[0]

    def cstr(self, p, maxn=4096):
        b = self.read(p, maxn)
        return b.split(b'\0')[0]

    # ---------- hooks ----------
    def _ret(self, value):
        uc = self.uc
        esp = uc.reg_read(UC_X86_REG_ESP)
        ra = self.u32(esp)
        uc.reg_write(UC_X86_REG_ESP, esp + 4)
        uc.reg_write(UC_X86_REG_EAX, value)
        uc.reg_write(UC_X86_REG_EIP, ra)

    def _code_hook(self, uc, address, size, user):
        if address in ALLOC_FASTCALL:
            self._ret(self.alloc(uc.reg_read(UC_X86_REG_ECX)))
        elif address in ALLOC_CDECL:
            esp = uc.reg_read(UC_X86_REG_ESP)
            self._ret(self.alloc(self.u32(esp + 4)))
        elif address in FREE_CDECL:
            self._ret(0)

    def _unmapped_hook(self, uc, access, address, size, value, user):
        self.unmapped.append((access, hex(address), hex(uc.reg_read(UC_X86_REG_EIP))))
        return False

    # ---------- calling ----------
    def call(self, addr, ecx=0, edx=0, args=()):
        uc = self.uc
        esp = STACK + STACK_SIZE - 0x1000
        for a in reversed(args):
            esp -= 4
            uc.mem_write(esp, struct.pack('<I', a & 0xFFFFFFFF))
        esp -= 4
        uc.mem_write(esp, struct.pack('<I', MAGIC_RET))
        uc.reg_write(UC_X86_REG_ESP, esp)
        uc.reg_write(UC_X86_REG_ECX, ecx)
        uc.reg_write(UC_X86_REG_EDX, edx)
        try:
            uc.emu_start(addr, MAGIC_RET, count=200_000_000)
        except UcError as e:
            raise RuntimeError('emulation error %s at eip=%#x unmapped=%r' %
                               (e, uc.reg_read(UC_X86_REG_EIP), self.unmapped[-3:]))
        return uc.reg_read(UC_X86_REG_EAX), uc.reg_read(UC_X86_REG_EDX)


if __name__ == '__main__':
    import sys
    e = BGTEmu()
    key = sys.argv[1].encode() if len(sys.argv) > 1 else b'ze'
    kp = e.write(key)
    r, _ = e.call(0x44F040, ecx=kp, edx=len(key))
    print('derived key ptr %#x' % r)
    print(e.cstr(r).hex(), len(e.cstr(r)))
