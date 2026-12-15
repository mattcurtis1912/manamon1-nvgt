"""Disassembler for AngelScript 2.31 bytecode loaded with asreader."""
import sys
import asreader
from as231_tables import OPS

OPINFO = {n: (t, s) for n, t, s in OPS}

GLOBAL_OPS = {'PGA', 'PshGPtr', 'LDG', 'PshG4', 'LdGRdR4', 'CpyGtoV4', 'CpyVtoG4', 'SetG4'}
CALL_OPS = {'CALL', 'CALLINTF', 'CALLSYS', 'Thiscall1', 'FuncPtr'}
TYPE_OPS = {'REFCPY', 'RefCpyV', 'OBJTYPE', 'FREE'}
TYPEID_OPS = {'TYPEID', 'Cast', 'COPY'}
JUMP_OPS = {'JMP', 'JZ', 'JNZ', 'JLowZ', 'JLowNZ', 'JS', 'JNS', 'JP', 'JNP'}
# opcodes whose first word arg is a variable
VAR_TYPES0 = {'wW_ARG', 'rW_DW_ARG', 'wW_QW_ARG', 'rW_ARG', 'wW_DW_ARG', 'wW_W_ARG', 'rW_QW_ARG',
              'rW_W_DW_ARG', 'rW_DW_DW_ARG', 'wW_rW_ARG', 'wW_rW_DW_ARG', 'rW_rW_ARG', 'wW_rW_rW_ARG'}
VAR_TYPES1 = {'wW_rW_ARG', 'wW_rW_DW_ARG', 'rW_rW_ARG', 'wW_rW_rW_ARG'}
VAR_TYPES2 = {'wW_rW_rW_ARG'}


class Module:
    def __init__(self, path):
        self.m = asreader.load(path)
        self.r = self.m['reader']
        self.ufuncs = self.m['used_functions']
        self.ustrings = self.m['used_strings']
        self.uglobals = self.m['used_globals']
        self.utypes = self.m['used_types']
        self.utypeids = self.m['used_typeids']
        self.uprops = self.m['used_objprops']

    def fname(self, i):
        f = self.ufuncs[i]
        if f is None:
            return 'null'
        owner = (repr(f.objtype) + '::') if f.objtype is not None else ((f.ns + '::') if f.ns else '')
        return owner + str(f.name)

    def operand_text(self, op, args, idx):
        t = OPINFO[op][0]
        a = list(args)
        notes = []
        parts = []
        for k, v in enumerate(a):
            isvar = (k == 0 and t in VAR_TYPES0) or (k == 1 and t in VAR_TYPES1) or (k == 2 and t in VAR_TYPES2)
            parts.append(('v%d' % v) if isvar else str(v))
        if op in CALL_OPS:
            notes.append(self.fname(a[0]))
        elif op == 'ALLOC':
            notes.append(repr(self.utypes[a[0]]))
            if a[1]:
                notes.append(self.fname(a[1] - 1))
        elif op in TYPE_OPS:
            ti = a[1] if op in ('RefCpyV', 'FREE') else a[0]
            if 0 <= ti < len(self.utypes):
                notes.append(repr(self.utypes[ti]))
        elif op in TYPEID_OPS:
            ti = a[1] if op == 'COPY' else a[0]
            if 0 <= ti < len(self.utypeids):
                notes.append(repr(self.utypeids[ti]))
        elif op in GLOBAL_OPS:
            gi = a[1] if t in ('wW_DW_ARG', 'rW_DW_ARG') else a[0]
            g = self.uglobals[gi]
            notes.append('global ' + ((g[1] + '::') if g[1] else '') + g[0])
        elif op == 'STR':
            notes.append(repr(self.ustrings[a[0]]))
        elif op in ('ADDSi', 'LoadThisR'):
            pr = self.uprops[a[0]]
            notes.append('%r.%s' % (pr[0], pr[1]))
        elif op in ('LoadRObjR', 'LoadVObjR'):
            if 0 <= a[1] < len(self.uprops):
                pr = self.uprops[a[1]]
                notes.append('%r.%s' % (pr[0], pr[1]))
        elif op in JUMP_OPS:
            notes.append('-> %d' % (idx + 1 + a[0]))
        elif op in ('PshC8', 'SetV8') and False:
            pass
        s = '%-10s %s' % (op, ', '.join(parts))
        if notes:
            s += '    ; ' + ' | '.join(notes)
        return s

    def disasm(self, f):
        out = ['// %s  [varspace %d]' % (f.decl(), f.varspace)]
        if f.objvars:
            out.append('//   objvars: ' + ', '.join('v%d:%r' % (p, t) for t, p in f.objvars))
        for i, (op, args) in enumerate(f.bytecode):
            out.append('%5d  %s' % (i, self.operand_text(op, args, i)))
        return '\n'.join(out)


if __name__ == '__main__':
    mod = Module(sys.argv[1])
    out = open(sys.argv[2], 'w', encoding='utf-8')
    for f in mod.r.functions:
        if f.bytecode is not None:
            out.write(mod.disasm(f) + '\n\n')
    out.close()
