"""Intermediate representation for the AngelScript decompiler.

Expressions are immutable-ish trees. Variable slots are referenced by Slot objects; after
web analysis each Slot is given a name. Rendering produces AngelScript source text.
"""
import struct

PREC_ASSIGN, PREC_TERNARY, PREC_OR, PREC_XOR, PREC_AND, PREC_BOR, PREC_BXOR, PREC_BAND, \
    PREC_EQ, PREC_REL, PREC_SHIFT, PREC_ADD, PREC_MUL, PREC_POW, PREC_UNARY, PREC_POSTFIX, PREC_ATOM = range(17)

BINOPS = {
    '||': PREC_OR, '^^': PREC_XOR, '&&': PREC_AND, '|': PREC_BOR, '^': PREC_BXOR, '&': PREC_BAND,
    '==': PREC_EQ, '!=': PREC_EQ, 'is': PREC_EQ, '!is': PREC_EQ,
    '<': PREC_REL, '<=': PREC_REL, '>': PREC_REL, '>=': PREC_REL,
    '<<': PREC_SHIFT, '>>': PREC_SHIFT, '>>>': PREC_SHIFT,
    '+': PREC_ADD, '-': PREC_ADD, '*': PREC_MUL, '/': PREC_MUL, '%': PREC_MUL, '**': PREC_POW,
}


class Expr:
    prec = PREC_ATOM
    impure = False  # contains a call or other side effect

    def children(self):
        return []

    def replace_children(self, fn):
        """Return a copy with children mapped through fn (or self if unchanged)."""
        return self

    def walk(self):
        yield self
        for c in self.children():
            yield from c.walk()

    def is_impure(self):
        return any(getattr(e, 'impure', False) for e in self.walk())

    def r(self, prec=0):
        s = self.render()
        if self.prec < prec:
            return '(' + s + ')'
        return s

    def __repr__(self):
        return self.render()


class Lit(Expr):
    def __init__(self, text, typ=None):
        self.text, self.typ = text, typ

    def render(self):
        return self.text


class RawConst(Expr):
    """Constant whose rendering depends on the inferred type of its destination."""

    def __init__(self, value, width, typ=None):
        self.value, self.width, self.typ = value, width, typ

    def render(self):
        return render_const(self.value, self.width, self.typ)


ENUM_VALUES = {}
RENAME = {}          # script-defined symbol -> new name (conflicts with NVGT built-ins)
API_METHODS = {}     # 'type.method' -> ('m', newname) | ('p', property) | ('x', replacement)
API_FUNCS = {}       # BGT global function -> replacement name


def rn(name):
    return RENAME.get(name, name)


def render_const(v, width, typ):
    t = typ or ''
    if t in ENUM_VALUES:
        vv = v & 0xFFFFFFFF
        if vv >= 1 << 31:
            vv -= 1 << 32
        nm = ENUM_VALUES[t].get(vv)
        if nm is not None:
            return nm
        return '%s(%d)' % (t, vv)
    if width == 8:
        v &= (1 << 64) - 1
        if t == 'double':
            return fmt_float(struct.unpack('<d', struct.pack('<Q', v))[0], True)
        if t == 'uint64':
            return str(v)
        if v >= 1 << 63:
            v -= 1 << 64
        return str(v)
    if width == 4:
        v &= 0xFFFFFFFF
        if t == 'float':
            return fmt_float(struct.unpack('<f', struct.pack('<I', v))[0], False)
        if t in ('uint', 'uint32'):
            return str(v)
        if t == 'bool':
            return 'true' if v else 'false'
        if v >= 1 << 31:
            v -= 1 << 32
        return str(v)
    if width == 2:
        v &= 0xFFFF
        if t in ('int16',) and v >= 0x8000:
            v -= 0x10000
        if t == 'bool':
            return 'true' if v else 'false'
        return str(v)
    if width == 1:
        v &= 0xFF
        if t in ('int8',) and v >= 0x80:
            v -= 0x100
        if t == 'bool' or t == '':
            if v in (0, 1) and t != 'int8' and t != 'uint8':
                return 'true' if v else 'false'
        return str(v)
    return str(v)


def fmt_float(f, dbl):
    if f != f:
        return '0.0/0.0'
    if f in (float('inf'), float('-inf')):
        return ('-' if f < 0 else '') + '1.0/0.0'
    s = repr(f) if dbl else ('%.9g' % f)
    if not dbl:
        # use the shortest representation that round-trips as float32
        for p in range(1, 10):
            t = '%.*g' % (p, f)
            if struct.unpack('<f', struct.pack('<f', float(t)))[0] == struct.unpack('<f', struct.pack('<f', f))[0]:
                s = t
                break
    if 'e' in s or 'E' in s:
        mant, ex = s.lower().split('e')
        if '.' not in mant:
            mant += '.0'
        s = mant + 'e' + ex
    elif '.' not in s and 'inf' not in s and 'nan' not in s:
        s += '.0'
    return s + ('' if dbl else 'f')


class StrConst(Expr):
    def __init__(self, s):
        self.s = s

    def render(self):
        out = ['"']
        for ch in self.s:
            o = ord(ch)
            if ch == '"':
                out.append('\\"')
            elif ch == '\\':
                out.append('\\\\')
            elif ch == '\n':
                out.append('\\n')
            elif ch == '\r':
                out.append('\\r')
            elif ch == '\t':
                out.append('\\t')
            elif o < 32 or o >= 127:
                out.append('\\x%02x' % o)
            else:
                out.append(ch)
        out.append('"')
        return ''.join(out)


class Null(Expr):
    def render(self):
        return 'null'


class This(Expr):
    def render(self):
        return 'this'


class Slot(Expr):
    """A local variable slot. `name` is filled in after web analysis."""

    def __init__(self, n):
        self.n = n
        self.name = None
        self.web = None

    def render(self):
        return self.name or ('v%d' % self.n if self.n >= 0 else 'p%d' % (-self.n))


class Glob(Expr):
    def __init__(self, name, ns='', typ=None):
        self.name, self.ns, self.typ = name, ns, typ

    def render(self):
        return (self.ns + '::' if self.ns else '') + rn(self.name)


class Addr(Expr):
    """Address of an lvalue (a reference). Renders as the lvalue itself."""

    def __init__(self, lv):
        self.lv = lv
        self.prec = lv.prec

    def children(self):
        return [self.lv]

    def replace_children(self, fn):
        n = fn(self.lv)
        return self if n is self.lv else Addr(n)

    def render(self):
        return self.lv.render()

    def r(self, prec=0):
        return self.lv.r(prec)


class Deref(Expr):
    """Dereference of a pointer value that is not a known address."""

    def __init__(self, e):
        self.e = e

    def children(self):
        return [self.e]

    def replace_children(self, fn):
        n = fn(self.e)
        return self if n is self.e else Deref(n)

    def render(self):
        return self.e.render()

    @property
    def prec(self):
        return self.e.prec


class Field(Expr):
    prec = PREC_POSTFIX

    def __init__(self, obj, name, typ=None):
        self.obj, self.name, self.typ = obj, name, typ

    def children(self):
        return [self.obj]

    def replace_children(self, fn):
        n = fn(self.obj)
        return self if n is self.obj else Field(n, self.name, self.typ)

    def render(self):
        return self.obj.r(PREC_POSTFIX) + '.' + self.name


class Call(Expr):
    prec = PREC_POSTFIX
    impure = True

    def __init__(self, name, args, obj=None, func=None, ns=''):
        self.name, self.args, self.obj, self.func, self.ns = name, list(args), obj, func, ns

    def api_key(self):
        f = self.func
        if f is None or getattr(f, 'module', True) or f.objtype is None:
            return None
        return '%s.%s' % (f.objtype.name, self.name)

    def children(self):
        return ([self.obj] if self.obj is not None else []) + list(self.args)

    def replace_children(self, fn):
        obj = fn(self.obj) if self.obj is not None else None
        args = [fn(a) for a in self.args]
        if obj is self.obj and all(a is b for a, b in zip(args, self.args)):
            return self
        n = Call(self.name, args, obj, self.func, self.ns)
        for k, v in self.__dict__.items():
            if k not in ('name', 'args', 'obj', 'func', 'ns'):
                setattr(n, k, v)
        return n

    def render(self):
        a = ', '.join(x.r(PREC_ASSIGN + 1) for x in self.args)
        if self.obj is not None:
            mp = API_METHODS.get(self.api_key()) if self.func is not None else None
            if mp is not None:
                if mp[0] == 'x':
                    return mp[1]
                if mp[0] == 'f':
                    return '%s(%s)' % (mp[1], ', '.join([self.obj.r(PREC_ASSIGN + 1)] + [x.r(PREC_ASSIGN + 1) for x in self.args]))
                if mp[0] == 'p':
                    return '%s.%s' % (self.obj.r(PREC_POSTFIX), mp[1])
                return '%s.%s(%s)' % (self.obj.r(PREC_POSTFIX), mp[1], a)
            if getattr(self, 'scope', None):
                return '%s::%s(%s)' % (self.scope, self.name, a)
            return '%s.%s(%s)' % (self.obj.r(PREC_POSTFIX), self.name, a)
        nm = self.name
        if self.func is not None and getattr(self.func, 'module', True):
            nm = rn(nm)
        elif self.func is not None:
            nm = API_FUNCS.get(nm, nm)
        pre = (self.ns + '::') if self.ns else ('::' if getattr(self, 'global_prefix', False) else '')
        return '%s%s(%s)' % (pre, nm, a)


class Index(Expr):
    prec = PREC_POSTFIX
    impure = True

    def __init__(self, obj, idx, func=None):
        self.obj, self.idx, self.func = obj, idx, func

    def children(self):
        return [self.obj, self.idx]

    def replace_children(self, fn):
        o, i = fn(self.obj), fn(self.idx)
        return self if (o is self.obj and i is self.idx) else Index(o, i, self.func)

    def render(self):
        return '%s[%s]' % (self.obj.r(PREC_POSTFIX), self.idx.r(0))


class Construct(Expr):
    """Construction of a new object/value: T(args)."""
    prec = PREC_POSTFIX
    impure = True

    def __init__(self, typ, args):
        self.typ, self.args = typ, list(args)

    def children(self):
        return list(self.args)

    def replace_children(self, fn):
        args = [fn(a) for a in self.args]
        if all(a is b for a, b in zip(args, self.args)):
            return self
        return Construct(self.typ, args)

    def render(self):
        return '%s(%s)' % (rn(self.typ), ', '.join(x.r(PREC_ASSIGN + 1) for x in self.args))


class FuncRef(Expr):
    prec = PREC_UNARY

    def __init__(self, name, ns=''):
        self.name, self.ns = name, ns

    def render(self):
        return '@' + (self.ns + '::' if self.ns else '') + rn(self.name)


class Bin(Expr):
    def __init__(self, op, a, b):
        self.op, self.a, self.b = op, a, b
        self.prec = BINOPS[op]

    def children(self):
        return [self.a, self.b]

    def replace_children(self, fn):
        a, b = fn(self.a), fn(self.b)
        if a is self.a and b is self.b:
            return self
        n = Bin(self.op, a, b)
        for k in ('typ', 'cmpkind', 'impure'):
            if k in self.__dict__:
                setattr(n, k, self.__dict__[k])
        return n

    def render(self):
        # Parenthesise all nested binary operators except identical associative chains
        def side(e, right):
            if isinstance(e, Bin):
                if e.op == self.op and self.op in ('&&', '||', '+', '*') and not right:
                    return e.render()
                return '(' + e.render() + ')'
            if isinstance(e, Cond3) or isinstance(e, AssignExpr):
                return '(' + e.render() + ')'
            return e.r(self.prec + 1)
        return '%s %s %s' % (side(self.a, False), self.op, side(self.b, True))


class Un(Expr):
    prec = PREC_UNARY

    def __init__(self, op, a, post=False):
        self.op, self.a, self.post = op, a, post
        if post:
            self.prec = PREC_POSTFIX
            self.impure = True
        elif op in ('++', '--'):
            self.impure = True

    def children(self):
        return [self.a]

    def replace_children(self, fn):
        a = fn(self.a)
        return self if a is self.a else Un(self.op, a, self.post)

    def render(self):
        if self.post:
            return self.a.r(PREC_POSTFIX) + self.op
        inner = self.a.r(PREC_UNARY)
        if self.op == '-' and inner.startswith('-'):
            inner = '(' + inner + ')'
        return self.op + inner


class Conv(Expr):
    """Primitive conversion: type(expr)."""
    prec = PREC_POSTFIX

    def __init__(self, typ, a):
        self.typ, self.a = typ, a

    def children(self):
        return [self.a]

    def replace_children(self, fn):
        a = fn(self.a)
        if a is self.a:
            return self
        n = Conv(self.typ, a)
        # keep the source type (from_typ): it is the signedness evidence for small integers
        for k, v in self.__dict__.items():
            if k not in ('typ', 'a'):
                setattr(n, k, v)
        return n

    def render(self):
        return '%s(%s)' % (self.typ, self.a.r(0))


class HandleCast(Expr):
    prec = PREC_POSTFIX

    def __init__(self, typ, a):
        self.typ, self.a = typ, a

    def children(self):
        return [self.a]

    def replace_children(self, fn):
        a = fn(self.a)
        return self if a is self.a else HandleCast(self.typ, a)

    def render(self):
        return 'cast<%s>(%s)' % (self.typ, self.a.r(0))


class Cmp(Expr):
    """Three-way comparison result held in the value register (-1/0/1)."""

    def __init__(self, a, b, kind):
        self.a, self.b, self.kind = a, b, kind  # kind: 'i','u','f','d','i64','ptr'

    def children(self):
        return [self.a, self.b]

    def replace_children(self, fn):
        a, b = fn(self.a), fn(self.b)
        return self if (a is self.a and b is self.b) else Cmp(a, b, self.kind)

    def rel(self, op):
        if self.kind == 'ptr':
            op = {'==': 'is', '!=': '!is'}.get(op, op)
        b = Bin(op, self.a, self.b)
        b.cmpkind = self.kind
        return b

    def render(self):
        return 'CMP(%s, %s)' % (self.a.render(), self.b.render())


class Cond3(Expr):
    prec = PREC_TERNARY

    def __init__(self, c, a, b):
        self.c, self.a, self.b = c, a, b

    def children(self):
        return [self.c, self.a, self.b]

    def replace_children(self, fn):
        c, a, b = fn(self.c), fn(self.a), fn(self.b)
        return self if (c is self.c and a is self.a and b is self.b) else Cond3(c, a, b)

    def render(self):
        return '%s ? %s : %s' % (self.c.r(PREC_TERNARY + 1), self.a.r(PREC_TERNARY + 1), self.b.r(PREC_TERNARY))


class AssignExpr(Expr):
    prec = PREC_ASSIGN
    impure = True

    def __init__(self, lhs, rhs, handle=False, op='='):
        self.lhs, self.rhs, self.handle, self.op = lhs, rhs, handle, op

    def children(self):
        return [self.lhs, self.rhs]

    def replace_children(self, fn):
        l, r = fn(self.lhs), fn(self.rhs)
        return self if (l is self.lhs and r is self.rhs) else AssignExpr(l, r, self.handle, self.op)

    def render(self):
        return '%s%s %s %s' % ('@' if self.handle else '', self.lhs.r(PREC_UNARY), self.op, self.rhs.r(PREC_ASSIGN))


class TypeIdArg(Expr):
    """Type id pushed alongside a ?& argument."""

    def __init__(self, typ):
        self.typ = typ

    def render(self):
        return '/*typeid %s*/' % self.typ


class Placeholder(Expr):
    """VAR instruction: a slot index on the stack awaiting GETOBJ/GETREF."""

    def __init__(self, slot):
        self.slot = slot

    def render(self):
        return '/*VAR %d*/' % self.slot.n


class Unknown(Expr):
    def __init__(self, text):
        self.text = text

    def render(self):
        return '/*?%s*/' % self.text


# ---------------- statements ----------------

class Stmt:
    def exprs(self):
        return []

    def map_exprs(self, fn):
        pass


class Assign(Stmt):
    def __init__(self, lhs, rhs, handle=False, op='='):
        self.lhs, self.rhs, self.handle, self.op = lhs, rhs, handle, op

    def exprs(self):
        return [self.lhs, self.rhs]

    def map_exprs(self, fn):
        self.lhs = fn(self.lhs)
        self.rhs = fn(self.rhs)

    def render(self):
        return '%s%s %s %s;' % ('@' if self.handle else '', self.lhs.r(PREC_UNARY), self.op, self.rhs.r(PREC_ASSIGN))


class ExprStmt(Stmt):
    def __init__(self, e):
        self.e = e

    def exprs(self):
        return [self.e]

    def map_exprs(self, fn):
        self.e = fn(self.e)

    def render(self):
        return self.e.render() + ';'


class Comment(Stmt):
    def __init__(self, text):
        self.text = text

    def render(self):
        return '// ' + self.text


class Return(Stmt):
    def __init__(self, e=None, handle=False):
        self.e, self.handle = e, handle

    def exprs(self):
        return [self.e] if self.e is not None else []

    def map_exprs(self, fn):
        if self.e is not None:
            self.e = fn(self.e)

    def render(self):
        return 'return %s;' % self.e.render() if self.e is not None else 'return;'


# Terminators
class Goto:
    def __init__(self, t):
        self.t = t

    def exprs(self):
        return []

    def map_exprs(self, fn):
        pass


class CondJump:
    """Jump to `t` if `c` is true, else to `f`."""

    def __init__(self, c, t, f):
        self.c, self.t, self.f = c, t, f

    def exprs(self):
        return [self.c]

    def map_exprs(self, fn):
        self.c = fn(self.c)


class SwitchJump:
    def __init__(self, e, cases, default):
        self.e, self.cases, self.default = e, cases, default  # cases: list of (value, target)

    def exprs(self):
        return [self.e]

    def map_exprs(self, fn):
        self.e = fn(self.e)


class RetTerm:
    def __init__(self, e=None, handle=False):
        self.e, self.handle = e, handle

    def exprs(self):
        return [self.e] if self.e is not None else []

    def map_exprs(self, fn):
        if self.e is not None:
            self.e = fn(self.e)


def negate(c):
    if isinstance(c, Un) and c.op == '!':
        return c.a
    if isinstance(c, Bin):
        inv = {'==': '!=', '!=': '==', '<': '>=', '>=': '<', '>': '<=', '<=': '>', 'is': '!is', '!is': 'is'}
        if c.op in inv and not (getattr(c, 'float_cmp', False) and c.op in ('<', '>', '<=', '>=')):
            return Bin(inv[c.op], c.a, c.b)
        if c.op == '&&':
            return Bin('||', negate(c.a), negate(c.b))
        if c.op == '||':
            return Bin('&&', negate(c.a), negate(c.b))
    if isinstance(c, Lit) and c.text in ('true', 'false'):
        return Lit('false' if c.text == 'true' else 'true', 'bool')
    if isinstance(c, RawConst):
        return Lit('false' if c.value else 'true', 'bool')
    return Un('!', c)


def map_expr(e, fn):
    """Bottom-up map: fn is applied to every node after its children are mapped."""
    e2 = e.replace_children(lambda c: map_expr(c, fn))
    return fn(e2)


REL_INV = {'==': '!=', '!=': '==', '<': '>=', '>=': '<', '>': '<=', '<=': '>', 'is': '!is', '!is': 'is'}


def bool_lit(e):
    """Return True/False if e is a boolean literal, else None."""
    if isinstance(e, Lit) and e.text in ('true', 'false'):
        return e.text == 'true'
    if isinstance(e, RawConst) and (e.typ == 'bool' or (e.typ is None and e.width == 1)) and e.value in (0, 1):
        return bool(e.value)
    return None


def simplify_expr(e):
    def fn(x):
        if isinstance(x, Un) and x.op == '!':
            a = x.a
            if isinstance(a, Un) and a.op == '!':
                return a.a
            if isinstance(a, Bin) and a.op in REL_INV and getattr(a, 'cmpkind', None) not in ('float', 'double'):
                b = Bin(REL_INV[a.op], a.a, a.b)
                b.cmpkind = getattr(a, 'cmpkind', None)
                return b
            bl = bool_lit(a)
            if bl is not None:
                return Lit('false' if bl else 'true', 'bool')
        if isinstance(x, Bin) and x.op in ('==', '!='):
            a, b = x.a, x.b
            if isinstance(a, Un) and a.op == '!' and isinstance(b, Un) and b.op == '!':
                n = Bin(x.op, a.a, b.a)
                return fn(n)
            if isinstance(a, Un) and a.op == '!' and bool_lit(b) is not None:
                n = Bin(x.op, a.a, Lit('false' if bool_lit(b) else 'true', 'bool'))
                return fn(n)
            bl = bool_lit(b)
            if bl is not None and not isinstance(a, (RawConst, Lit)):
                if (x.op == '==') == bl:
                    return a
                return fn(Un('!', a))
        return x
    return map_expr(e, fn)


def clone(e):
    """Deep copy of an expression tree (shares non-Expr attributes such as Function objects)."""
    import copy as _copy
    if e is None:
        return None

    def fn(n):
        c = _copy.copy(n)
        if isinstance(c, Slot):
            c.web = None
            c.name = None
        return c
    return map_expr(e, fn)


def is_pure_read(e):
    """True for expressions with no side effects (reads of variables, fields, indexes, constants)."""
    for n in e.walk():
        if isinstance(n, (Call, Construct, AssignExpr)) or type(n).__name__ == 'FPtrCall':
            return False
        if isinstance(n, Un) and n.op in ('++', '--'):
            return False
        if isinstance(n, Bin) and getattr(n, 'impure', False):
            return False
        if isinstance(n, Index) and n.func is not None and n.func.objtype is not None and n.func.objtype.name == 'dictionary':
            return False
    return True


class AtExpr(Expr):
    """Explicit handle-of: @expr (used for ?& arguments that are handles)."""
    prec = PREC_UNARY

    def __init__(self, e):
        self.e = e

    def children(self):
        return [self.e]

    def replace_children(self, fn):
        n = fn(self.e)
        return self if n is self.e else AtExpr(n)

    def render(self):
        return '@' + self.e.r(PREC_UNARY)
