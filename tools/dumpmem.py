import ctypes, ctypes.wintypes as w, subprocess, sys, time, os

exe = r"C:\Program Files (x86)\VGStorm.com\Manamon\rpg.exe"
outdir = sys.argv[1]
delay = float(sys.argv[2]) if len(sys.argv) > 2 else 4
os.makedirs(outdir, exist_ok=True)

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_ulonglong), ("AllocationBase", ctypes.c_ulonglong),
                ("AllocationProtect", w.DWORD), ("__a1", w.DWORD), ("RegionSize", ctypes.c_ulonglong),
                ("State", w.DWORD), ("Protect", w.DWORD), ("Type", w.DWORD), ("__a2", w.DWORD)]

k32.OpenProcess.restype = w.HANDLE
k32.VirtualQueryEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
k32.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]

p = subprocess.Popen([exe], cwd=os.path.dirname(exe))
time.sleep(delay)
h = k32.OpenProcess(0x0410, False, p.pid)
addr = 0
regions = []
mbi = MBI()
while addr < 0x100000000:
    if not k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
        break
    if mbi.State == 0x1000 and not (mbi.Protect & 0x100) and mbi.Protect not in (0, 1):
        buf = ctypes.create_string_buffer(mbi.RegionSize)
        n = ctypes.c_size_t()
        if k32.ReadProcessMemory(h, ctypes.c_void_p(mbi.BaseAddress), buf, mbi.RegionSize, ctypes.byref(n)):
            fn = os.path.join(outdir, "%08x_%x.bin" % (mbi.BaseAddress, mbi.Type))
            open(fn, "wb").write(buf.raw[:n.value])
            regions.append((mbi.BaseAddress, n.value, mbi.Type))
    addr = mbi.BaseAddress + mbi.RegionSize
p.kill()
print("regions", len(regions), "bytes", sum(r[1] for r in regions))
