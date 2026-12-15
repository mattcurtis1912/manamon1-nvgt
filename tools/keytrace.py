"""Minimal Win32 debugger: run rpg.exe and log every key passed to BGT's crypto context creation.

BGT's context-creation function (RVA 0x89430 in rpg.exe) receives the key as a C string in ECX
and the cipher mode in the first stack argument. We set an INT3 there, read ECX, log the bytes,
then single-step over the original instruction and re-arm the breakpoint.
Usage: python keytrace.py <seconds> <outfile>
"""
import ctypes
import ctypes.wintypes as w
import os
import sys
import time

EXE = r"C:\Program Files (x86)\VGStorm.com\Manamon\rpg.exe"
BP_RVA = 0x89430

k32 = ctypes.WinDLL('kernel32', use_last_error=True)

DEBUG_ONLY_THIS_PROCESS = 0x2
EXCEPTION_DEBUG_EVENT = 1
CREATE_PROCESS_DEBUG_EVENT = 3
EXIT_PROCESS_DEBUG_EVENT = 5
LOAD_DLL_DEBUG_EVENT = 6
DBG_CONTINUE = 0x00010002
DBG_EXCEPTION_NOT_HANDLED = 0x80010001
STATUS_BREAKPOINT = 0x80000003
STATUS_SINGLE_STEP = 0x80000004
STATUS_WX86_BREAKPOINT = 0x4000001F
STATUS_WX86_SINGLE_STEP = 0x4000001E
WOW64_CONTEXT_i386 = 0x00010000
WOW64_CONTEXT_CONTROL = WOW64_CONTEXT_i386 | 0x1
WOW64_CONTEXT_INTEGER = WOW64_CONTEXT_i386 | 0x2


class STARTUPINFO(ctypes.Structure):
    _fields_ = [('cb', w.DWORD), ('lpReserved', w.LPWSTR), ('lpDesktop', w.LPWSTR), ('lpTitle', w.LPWSTR),
                ('dwX', w.DWORD), ('dwY', w.DWORD), ('dwXSize', w.DWORD), ('dwYSize', w.DWORD),
                ('dwXCountChars', w.DWORD), ('dwYCountChars', w.DWORD), ('dwFillAttribute', w.DWORD),
                ('dwFlags', w.DWORD), ('wShowWindow', w.WORD), ('cbReserved2', w.WORD),
                ('lpReserved2', ctypes.c_void_p), ('hStdInput', w.HANDLE), ('hStdOutput', w.HANDLE),
                ('hStdError', w.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [('hProcess', w.HANDLE), ('hThread', w.HANDLE), ('dwProcessId', w.DWORD), ('dwThreadId', w.DWORD)]


class EXCEPTION_RECORD(ctypes.Structure):
    _fields_ = [('ExceptionCode', w.DWORD), ('ExceptionFlags', w.DWORD), ('ExceptionRecord', ctypes.c_void_p),
                ('ExceptionAddress', ctypes.c_void_p), ('NumberParameters', w.DWORD),
                ('ExceptionInformation', ctypes.c_size_t * 15)]


class EXCEPTION_DEBUG_INFO(ctypes.Structure):
    _fields_ = [('ExceptionRecord', EXCEPTION_RECORD), ('dwFirstChance', w.DWORD)]


class CREATE_PROCESS_DEBUG_INFO(ctypes.Structure):
    _fields_ = [('hFile', w.HANDLE), ('hProcess', w.HANDLE), ('hThread', w.HANDLE),
                ('lpBaseOfImage', ctypes.c_void_p), ('dwDebugInfoFileOffset', w.DWORD),
                ('nDebugInfoSize', w.DWORD), ('lpThreadLocalBase', ctypes.c_void_p),
                ('lpStartAddress', ctypes.c_void_p), ('lpImageName', ctypes.c_void_p), ('fUnicode', w.WORD)]


class DEBUG_EVENT_UNION(ctypes.Union):
    _fields_ = [('Exception', EXCEPTION_DEBUG_INFO), ('CreateProcessInfo', CREATE_PROCESS_DEBUG_INFO),
                ('pad', ctypes.c_byte * 160)]


class DEBUG_EVENT(ctypes.Structure):
    _fields_ = [('dwDebugEventCode', w.DWORD), ('dwProcessId', w.DWORD), ('dwThreadId', w.DWORD),
                ('u', DEBUG_EVENT_UNION)]


class WOW64_FLOATING_SAVE_AREA(ctypes.Structure):
    _fields_ = [('ControlWord', w.DWORD), ('StatusWord', w.DWORD), ('TagWord', w.DWORD),
                ('ErrorOffset', w.DWORD), ('ErrorSelector', w.DWORD), ('DataOffset', w.DWORD),
                ('DataSelector', w.DWORD), ('RegisterArea', ctypes.c_byte * 80), ('Cr0NpxState', w.DWORD)]


class WOW64_CONTEXT(ctypes.Structure):
    _fields_ = [('ContextFlags', w.DWORD), ('Dr0', w.DWORD), ('Dr1', w.DWORD), ('Dr2', w.DWORD),
                ('Dr3', w.DWORD), ('Dr6', w.DWORD), ('Dr7', w.DWORD), ('FloatSave', WOW64_FLOATING_SAVE_AREA),
                ('SegGs', w.DWORD), ('SegFs', w.DWORD), ('SegEs', w.DWORD), ('SegDs', w.DWORD),
                ('Edi', w.DWORD), ('Esi', w.DWORD), ('Ebx', w.DWORD), ('Edx', w.DWORD), ('Ecx', w.DWORD),
                ('Eax', w.DWORD), ('Ebp', w.DWORD), ('Eip', w.DWORD), ('SegCs', w.DWORD), ('EFlags', w.DWORD),
                ('Esp', w.DWORD), ('SegSs', w.DWORD), ('ExtendedRegisters', ctypes.c_byte * 512)]


k32.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                  ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_size_t)]
k32.OpenThread.restype = w.HANDLE
k32.Wow64GetThreadContext.argtypes = [w.HANDLE, ctypes.POINTER(WOW64_CONTEXT)]
k32.Wow64SetThreadContext.argtypes = [w.HANDLE, ctypes.POINTER(WOW64_CONTEXT)]
k32.FlushInstructionCache.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t]


def rpm(h, addr, n):
    buf = ctypes.create_string_buffer(n)
    got = ctypes.c_size_t()
    k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got))
    return buf.raw[:got.value]


def wpm(h, addr, data):
    got = ctypes.c_size_t()
    k32.WriteProcessMemory(h, ctypes.c_void_p(addr), data, len(data), ctypes.byref(got))
    k32.FlushInstructionCache(h, ctypes.c_void_p(addr), len(data))


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 20
    out = open(sys.argv[2] if len(sys.argv) > 2 else 'keys.txt', 'w', encoding='utf-8')
    si = STARTUPINFO()
    si.cb = ctypes.sizeof(si)
    pi = PROCESS_INFORMATION()
    ok = k32.CreateProcessW(EXE, None, None, None, False, DEBUG_ONLY_THIS_PROCESS, None,
                            os.path.dirname(EXE), ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        print('CreateProcess failed', ctypes.get_last_error())
        return
    hp = pi.hProcess
    bp = None
    orig = None
    rearm = False
    seen = set()
    t0 = time.time()
    ev = DEBUG_EVENT()
    while True:
        if time.time() - t0 > secs:
            k32.TerminateProcess(hp, 0)
        if not k32.WaitForDebugEvent(ctypes.byref(ev), 500):
            continue
        cont = DBG_CONTINUE
        code = ev.dwDebugEventCode
        if code == CREATE_PROCESS_DEBUG_EVENT:
            base = ev.u.CreateProcessInfo.lpBaseOfImage
            bp = base + BP_RVA
            orig = rpm(hp, bp, 1)
            wpm(hp, bp, b'\xcc')
            print('image base %#x, breakpoint at %#x (orig %s)' % (base, bp, orig.hex()))
        elif code == EXCEPTION_DEBUG_EVENT:
            rec = ev.u.Exception.ExceptionRecord
            exc = rec.ExceptionCode
            addr = rec.ExceptionAddress or 0
            if exc in (STATUS_BREAKPOINT, STATUS_WX86_BREAKPOINT) and bp is not None and addr == bp:
                ht = k32.OpenThread(0x1FFFFF, False, ev.dwThreadId)
                ctx = WOW64_CONTEXT()
                ctx.ContextFlags = WOW64_CONTEXT_CONTROL | WOW64_CONTEXT_INTEGER
                k32.Wow64GetThreadContext(ht, ctypes.byref(ctx))
                raw = rpm(hp, ctx.Ecx, 256)
                key = raw.split(b'\0')[0]
                mode = int.from_bytes(rpm(hp, ctx.Esp + 4, 4), 'little')
                rec_s = '%s mode=%d len=%d' % (key.hex(), mode, len(key))
                if rec_s not in seen:
                    seen.add(rec_s)
                    out.write(rec_s + '  ' + repr(key)[:120] + '\n')
                    out.flush()
                    print('KEY', rec_s, repr(key)[:80])
                # restore and single step
                wpm(hp, bp, orig)
                ctx.Eip = bp
                ctx.EFlags |= 0x100
                k32.Wow64SetThreadContext(ht, ctypes.byref(ctx))
                k32.CloseHandle(ht)
                rearm = True
            elif exc in (STATUS_SINGLE_STEP, STATUS_WX86_SINGLE_STEP) and rearm:
                wpm(hp, bp, b'\xcc')
                rearm = False
            elif exc in (STATUS_BREAKPOINT, STATUS_WX86_BREAKPOINT):
                cont = DBG_CONTINUE  # initial loader breakpoint
            else:
                cont = DBG_EXCEPTION_NOT_HANDLED
        elif code == EXIT_PROCESS_DEBUG_EVENT:
            break
        k32.ContinueDebugEvent(ev.dwProcessId, ev.dwThreadId, cont)
    out.close()


if __name__ == '__main__':
    main()
