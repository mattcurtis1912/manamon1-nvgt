"""Reader for AngelScript 2.31.x saved bytecode (as written by asCWriter on a 32-bit host).

Mirrors asCWriter in as_restore.cpp of AngelScript 2.31.2. Produces plain Python objects
that the disassembler / decompiler work from.
"""
import sys
from as231_tables import OPS, TOKENS, TOKEN_WORDS

ASOBJ_ENUM = 1 << 26
ASOBJ_TYPEDEF = 1 << 28
ASOBJ_SCRIPT_OBJECT = 1 << 21
ASOBJ_TEMPLATE_SUBTYPE = 1 << 27  # verified below against header at runtime if needed
ASOBJ_LIST_PATTERN = 1 << 29

FUNC_SYSTEM, FUNC_SCRIPT, FUNC_INTERFACE, FUNC_VIRTUAL, FUNC_FUNCDEF, FUNC_IMPORTED, FUNC_DELEGATE = range(7)


class ObjType:
    def __init__(self, kind, name=None, ns='', subtypes=None, sub=None):
        self.kind = kind          # 'o' plain, 'a' template instance, 's' template subtype, 'l' list pattern
        self.name = name
        self.ns = ns
        self.subtypes = subtypes or []   # list of DataType or token names
        self.sub = sub                   # for 'l'

    def __repr__(self):
        if self.kind == 'a':
            return '%s<%s>' % (self.name, ','.join(map(repr, self.subtypes)))
        if self.kind == 'l':
            return '$list<%r>' % (self.sub,)
        if self.kind == 'c':
            return '%r::%s' % (self.sub, self.name)
        return (self.ns + '::' if self.ns else '') + str(self.name)


class DataType:
    __slots__ = ('token', 'obj', 'handle', 'handle_to_const', 'ref', 'readonly', 'funcsig')

    def __init__(self):
        self.token = None
        self.obj = None
        self.handle = self.handle_to_const = self.ref = self.readonly = False
        self.funcsig = None

    def base(self):
        if self.token == 'ttIdentifier':
            if self.obj is not None and self.obj.name == '$func' and self.funcsig:
                return self.funcsig.name
            return repr(self.obj)
        return TOKEN_WORDS.get(self.token, self.token)

    def __repr__(self):
        s = ''
        if self.readonly and not self.handle:
            s += 'const '
        b = self.base()
        if self.handle and self.handle_to_const:
            s += 'const '
        s += b
        if self.handle:
            s += '@'
            if self.readonly:
                s += ' const'
        if self.ref:
            s += '&'
        return s


class Function:
    def __init__(self):
        self.name = None
        self.ret = None
        self.params = []
        self.inout = []
        self.functype = None
        self.defaults = []       # in declaration order (None where no default)
        self.objtype = None
        self.ns = ''
        self.readonly = self.private = self.protected = False
        self.bytecode = None     # list of (opname, args)
        self.varspace = 0
        self.objvars = []
        self.objvars_on_heap = 0
        self.objvarinfo = []
        self.shared = False
        self.vftable_idx = None
        self.index = None

    def decl(self):
        ps = []
        for i, p in enumerate(self.params):
            s = repr(p)
            fl = self.inout[i] if i < len(self.inout) else 0
            if s.endswith('&'):
                s += {1: 'in', 2: 'out', 3: ''}.get(fl & 3, '')
            ps.append(s)
        owner = (repr(self.objtype) + '::') if self.objtype is not None else ''
        return '%s %s%s(%s)%s' % (self.ret, owner, self.name, ', '.join(ps), ' const' if self.readonly else '')

    def __repr__(self):
        return '<Function %s>' % self.decl()


class ClassDecl:
    def __init__(self, name, flags, size, ns):
        self.name, self.flags, self.size, self.ns = name, flags, size, ns
        self.enum_values = []
        self.typedef_token = None
        self.derived = None
        self.interfaces = []
        self.destructor = None
        self.constructors = []   # (constructor, factory)
        self.methods = []
        self.vftable = []
        self.properties = []     # (name, datatype, flags)

    @property
    def is_interface(self):
        return not (self.flags & ASOBJ_ENUM) and not (self.flags & ASOBJ_TYPEDEF) and self.size == 0


class Reader:
    def __init__(self, data, funcdef_bits=True):
        # funcdef_bits kept for 2.30.x experiments; 2.31 always writes it
        self.d = data
        self.p = 0
        self.strings = []
        self.datatypes = []
        self.functions = []
        self.funcdef_bits = funcdef_bits

    # ---- primitives ----
    def byte(self):
        b = self.d[self.p]
        self.p += 1
        return b

    def u32(self):
        v = int.from_bytes(self.d[self.p:self.p + 4], 'big')
        self.p += 4
        return v

    def enc(self):
        b = self.byte()
        neg = b & 0x80
        b &= 0x7F
        if (b & 0x7F) == 0x7F:
            n, i = 8, 0
        elif (b & 0x7E) == 0x7E:
            n, i = 6, (b & 0x01) << 48
        elif (b & 0x7C) == 0x7C:
            n, i = 5, (b & 0x03) << 40
        elif (b & 0x78) == 0x78:
            n, i = 4, (b & 0x07) << 32
        elif (b & 0x70) == 0x70:
            n, i = 3, (b & 0x0F) << 24
        elif (b & 0x60) == 0x60:
            n, i = 2, (b & 0x1F) << 16
        elif (b & 0x40) == 0x40:
            n, i = 1, (b & 0x3F) << 8
        else:
            n, i = 0, b
        for k in range(n):
            i |= self.byte() << (8 * (n - 1 - k))
        if neg:
            i = -i
        return i

    def string(self):
        n = self.enc()
        if n & 1:
            return self.strings[n >> 1]
        n >>= 1
        s = self.d[self.p:self.p + n].decode('latin-1')
        self.p += n
        if n > 0:
            self.strings.append(s)
        return s

    # ---- composite ----
    def objtype(self):
        c = chr(self.byte())
        if c == '\0':
            return None
        if c == 'l':
            return ObjType('l', sub=self.objtype())
        if c == 'a':
            name = self.string()
            ns = self.string()
            n = self.enc()
            subs = []
            for _ in range(n):
                k = chr(self.byte())
                if k == 's':
                    subs.append(self.datatype())
                elif k == 't':
                    subs.append(TOKEN_WORDS.get(TOKENS[self.enc()]))
                else:
                    raise ValueError('bad template subtype marker %r at %d' % (k, self.p))
            return ObjType('a', name, ns, subs)
        if c == 's':
            return ObjType('s', self.string())
        if c == 'o':
            name = self.string()
            ns = self.string()
            return ObjType('o', name, ns)
        if c == 'c':
            name = self.string()
            parent = self.objtype()
            return ObjType('c', name, sub=parent)
        raise ValueError('bad objtype marker %r at %d' % (c, self.p - 1))

    def datatype(self):
        n = self.enc()
        if n:
            return self.datatypes[n - 1]
        dt = DataType()
        self.datatypes.append(dt)
        t = self.enc()
        dt.token = TOKENS[t]
        if dt.token == 'ttIdentifier':
            dt.obj = self.objtype()
        bits = self.byte()
        dt.handle = bool(bits & 1)
        dt.handle_to_const = bool(bits & 2)
        dt.ref = bool(bits & 4)
        dt.readonly = bool(bits & 8)
        return dt

    def signature(self, f):
        f.name = self.string()
        if f.name == '$dlgte':
            return
        f.ret = self.datatype()
        n = self.enc()
        f.params = [self.datatype() for _ in range(n)]
        n = self.enc()
        f.inout = [self.enc() for _ in range(n)]
        f.functype = self.enc()
        n = self.enc()
        defs = [self.string() for _ in range(n)]  # last to first
        f.defaults = [None] * (len(f.params) - n) + list(reversed(defs))
        f.objtype = self.objtype()
        f.parent_class = None
        if f.objtype is not None:
            b = self.byte()
            f.readonly, f.private, f.protected = bool(b & 1), bool(b & 2), bool(b & 4)
        elif f.functype == FUNC_FUNCDEF:
            c = chr(self.byte())
            if c == 'n':
                f.ns = self.string()
            elif c == 'o':
                f.parent_class = self.objtype()
            else:
                raise ValueError('bad funcdef owner marker %r at %d' % (c, self.p - 1))
        else:
            f.ns = self.string()

    def function(self):
        c = chr(self.byte())
        if c == '\0':
            return None
        if c == 'r':
            return self.functions[self.enc()]
        if c != 'f':
            raise ValueError('bad function marker %r at %d' % (c, self.p - 1))
        f = Function()
        f.index = len(self.functions)
        self.functions.append(f)
        self.signature(f)
        if f.functype == FUNC_SCRIPT:
            f.bytecode = self.bytecode()
            f.varspace = self.enc()
            n = self.enc()
            for _ in range(n):
                ot = self.objtype()
                pos = self.enc()
                f.objvars.append((ot, pos))
            if n:
                f.objvars_on_heap = self.enc()
            n = self.enc()
            f.objvarinfo = [(self.enc(), self.enc(), self.enc()) for _ in range(n)]
            bits = self.byte()
            f.shared = bool(bits & 1)
        elif f.functype in (FUNC_VIRTUAL, FUNC_INTERFACE):
            f.vftable_idx = self.enc()
        elif f.functype == FUNC_FUNCDEF and self.funcdef_bits:
            f.shared = bool(self.byte() & 1)
        return f

    def bytecode(self):
        count = self.enc()
        out = []
        for _ in range(count):
            op = self.byte()
            name, t, _s = OPS[op]
            e = self.enc
            if t == 'NO_ARG':
                args = ()
            elif t in ('W_ARG', 'wW_ARG', 'rW_ARG', 'DW_ARG', 'QW_ARG'):
                args = (e(),)
            elif t in ('rW_DW_ARG', 'wW_DW_ARG', 'W_DW_ARG', 'DW_DW_ARG', 'wW_rW_ARG', 'rW_rW_ARG',
                       'wW_W_ARG', 'QW_DW_ARG', 'rW_QW_ARG', 'wW_QW_ARG'):
                args = (e(), e())
            elif t in ('wW_rW_rW_ARG', 'wW_rW_DW_ARG', 'rW_W_DW_ARG', 'rW_DW_DW_ARG'):
                args = (e(), e(), e())
            else:
                raise ValueError('opcode %d (%s/%s) at %d not storable' % (op, name, t, self.p - 1))
            out.append((name, args))
        return out

    def typedecl1(self):
        name = self.string()
        flags = self.u32()
        size = self.enc()
        ns = self.string()
        return ClassDecl(name, flags, size, ns)

    def typedecl2(self, ot):
        if ot.flags & ASOBJ_ENUM:
            n = self.enc()
            for _ in range(n):
                nm = self.string()
                v = self.u32()
                if v & 0x80000000:
                    v -= 1 << 32
                ot.enum_values.append((nm, v))
        elif ot.flags & ASOBJ_TYPEDEF:
            ot.typedef_token = TOKENS[self.enc()]
        else:
            ot.derived = self.objtype()
            n = self.enc()
            for _ in range(n):
                ot.interfaces.append((self.objtype(), self.enc()))
            if not ot.is_interface:
                ot.destructor = self.function()
                n = self.enc()
                for _ in range(n):
                    ot.constructors.append((self.function(), self.function()))
            n = self.enc()
            ot.methods = [self.function() for _ in range(n)]
            n = self.enc()
            ot.vftable = [self.function() for _ in range(n)]

    def typedecl3(self, ot):
        n = self.enc()
        for _ in range(n):
            nm = self.string()
            dt = self.datatype()
            fl = self.enc()
            ot.properties.append((nm, dt, fl))

    def read(self):
        m = {}
        m['strip'] = self.byte()
        n = self.enc()
        enums = []
        for _ in range(n):
            ot = self.typedecl1()
            self.typedecl2(ot)
            enums.append(ot)
        m['enums'] = enums
        n = self.enc()
        classes = [self.typedecl1() for _ in range(n)]
        m['classes'] = classes
        n = self.enc()
        m['funcdefs'] = [self.function() for _ in range(n)]
        for ot in classes:
            if ot.is_interface:
                self.typedecl2(ot)
        for ot in classes:
            if not ot.is_interface:
                self.typedecl2(ot)
        for ot in classes:
            if not ot.is_interface:
                self.typedecl3(ot)
        n = self.enc()
        typedefs = []
        for _ in range(n):
            ot = self.typedecl1()
            self.typedecl2(ot)
            typedefs.append(ot)
        m['typedefs'] = typedefs
        n = self.enc()
        globs = []
        for _ in range(n):
            nm = self.string()
            ns = self.string()
            dt = self.datatype()
            init = self.function()
            globs.append((nm, ns, dt, init))
        m['globals'] = globs
        n = self.enc()
        m['script_functions'] = [self.function() for _ in range(n)]
        n = self.enc()
        m['global_functions'] = [self.function() for _ in range(n)]
        n = self.enc()
        m['imports'] = [(self.function(), self.string()) for _ in range(n)]
        n = self.enc()
        m['used_types'] = [self.objtype() for _ in range(n)]
        n = self.enc()
        m['used_typeids'] = [self.datatype() for _ in range(n)]
        n = self.enc()
        used_funcs = []
        for _ in range(n):
            c = chr(self.byte())
            if c == 'n':
                used_funcs.append(None)
                continue
            f = Function()
            self.signature(f)
            f.module = (c == 'm')
            used_funcs.append(f)
        m['used_functions'] = used_funcs
        n = self.enc()
        ug = []
        for _ in range(n):
            nm = self.string()
            ns = self.string()
            dt = self.datatype()
            modprop = self.byte()
            ug.append((nm, ns, dt, modprop))
        m['used_globals'] = ug
        n = self.enc()
        m['used_strings'] = [self.string() for _ in range(n)]
        n = self.enc()
        m['used_objprops'] = [(self.objtype(), self.string()) for _ in range(n)]
        m['end'] = self.p
        return m


def load(path, funcdef_bits=True):
    data = open(path, 'rb').read()
    r = Reader(data, funcdef_bits)
    m = r.read()
    m['reader'] = r
    m['size'] = len(data)
    return m


if __name__ == '__main__':
    path = sys.argv[1]
    for fb in (True, False):
        try:
            m = load(path, fb)
            print('funcdef_bits=%s: consumed %d of %d bytes' % (fb, m['end'], m['size']))
            for k in ('enums', 'classes', 'funcdefs', 'typedefs', 'globals', 'script_functions',
                      'global_functions', 'imports', 'used_types', 'used_typeids', 'used_functions',
                      'used_globals', 'used_strings', 'used_objprops'):
                print('  %-17s %d' % (k, len(m[k])))
            break
        except Exception as ex:
            import traceback
            print('funcdef_bits=%s failed: %s' % (fb, ex))
