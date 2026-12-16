"""Lift AngelScript 2.31 bytecode of one function into basic blocks of IR statements."""
from ir import *  # noqa: F401,F403
from modinfo import VALUE_TYPES

JUMPS = {'JMP', 'JZ', 'JNZ', 'JLowZ', 'JLowNZ', 'JS', 'JNS', 'JP', 'JNP'}

ARITH3 = {  # wW_rW_rW
    'ADDi': ('+', 'int'), 'SUBi': ('-', 'int'), 'MULi': ('*', 'int'), 'DIVi': ('/', 'int'), 'MODi': ('%', 'int'),
    'ADDf': ('+', 'float'), 'SUBf': ('-', 'float'), 'MULf': ('*', 'float'), 'DIVf': ('/', 'float'), 'MODf': ('%', 'float'),
    'ADDd': ('+', 'double'), 'SUBd': ('-', 'double'), 'MULd': ('*', 'double'), 'DIVd': ('/', 'double'), 'MODd': ('%', 'double'),
    'ADDi64': ('+', 'int64'), 'SUBi64': ('-', 'int64'), 'MULi64': ('*', 'int64'), 'DIVi64': ('/', 'int64'), 'MODi64': ('%', 'int64'),
    'DIVu': ('/', 'uint'), 'MODu': ('%', 'uint'), 'DIVu64': ('/', 'uint64'), 'MODu64': ('%', 'uint64'),
    'BAND': ('&', 'uint'), 'BOR': ('|', 'uint'), 'BXOR': ('^', 'uint'),
    'BSLL': ('<<', 'uint'), 'BSRL': ('>>', 'uint'), 'BSRA': ('>>>', 'int'),
    'BAND64': ('&', 'uint64'), 'BOR64': ('|', 'uint64'), 'BXOR64': ('^', 'uint64'),
    'BSLL64': ('<<', 'uint64'), 'BSRL64': ('>>', 'uint64'), 'BSRA64': ('>>>', 'int64'),
    'POWi': ('**', 'int'), 'POWu': ('**', 'uint'), 'POWf': ('**', 'float'), 'POWd': ('**', 'double'),
    'POWdi': ('**', 'double'), 'POWi64': ('**', 'int64'), 'POWu64': ('**', 'uint64'),
}
ARITHI = {  # wW_rW_DW (immediate)
    'ADDIi': ('+', 'int'), 'SUBIi': ('-', 'int'), 'MULIi': ('*', 'int'),
    'ADDIf': ('+', 'float'), 'SUBIf': ('-', 'float'), 'MULIf': ('*', 'float'),
}
CONV_INPLACE = {  # rW: v = conv(v)
    'iTOf': ('float', 'int'), 'fTOi': ('int', 'float'), 'uTOf': ('float', 'uint'), 'fTOu': ('uint', 'float'),
    'sbTOi': ('int', 'int8'), 'swTOi': ('int', 'int16'), 'ubTOi': ('int', 'uint8'), 'uwTOi': ('int', 'uint16'),
    'iTOb': ('uint8', 'int'), 'iTOw': ('uint16', 'int'),
}
CONV2 = {  # wW_rW: v0 = conv(v1)
    'dTOi': ('int', 'double'), 'dTOu': ('uint', 'double'), 'dTOf': ('float', 'double'), 'fTOd': ('double', 'float'),
    'iTOd': ('double', 'int'), 'uTOd': ('double', 'uint'), 'i64TOi': ('int', 'int64'), 'iTOi64': ('int64', 'int'),
    'uTOi64': ('int64', 'uint'), 'fTOi64': ('int64', 'float'), 'dTOi64': ('int64', 'double'),
    'fTOu64': ('uint64', 'float'), 'dTOu64': ('uint64', 'double'), 'i64TOf': ('float', 'int64'),
    'u64TOf': ('float', 'uint64'), 'i64TOd': ('double', 'int64'), 'u64TOd': ('double', 'uint64'),
}
CMP2 = {'CMPi': 'int', 'CMPu': 'uint', 'CMPf': 'float', 'CMPd': 'double', 'CMPi64': 'int64', 'CMPu64': 'uint64'}
CMPI = {'CMPIi': 'int', 'CMPIu': 'uint', 'CMPIf': 'float'}
OPMETHODS = {'opAdd': '+', 'opSub': '-', 'opMul': '*', 'opDiv': '/', 'opMod': '%', 'opPow': '**',
             'opAnd': '&', 'opOr': '|', 'opXor': '^', 'opShl': '<<', 'opShr': '>>', 'opUShr': '>>>'}
OPASSIGN = {'opAssign': '=', 'opAddAssign': '+=', 'opSubAssign': '-=', 'opMulAssign': '*=', 'opDivAssign': '/=',
            'opModAssign': '%=', 'opPowAssign': '**=', 'opAndAssign': '&=', 'opOrAssign': '|=', 'opXorAssign': '^=',
            'opShlAssign': '<<=', 'opShrAssign': '>>=', 'opUShrAssign': '>>>='}


class Block:
    def __init__(self, start, end):
        self.start, self.end = start, end
        self.stmts = []
        self.term = None
        self.succs = []
        self.preds = []
        self.warn = []

    def __repr__(self):
        return 'B%d' % self.start


class ListBuf(Expr):
    def __init__(self, slot):
        self.slot = slot
        self.elems = {}   # entry index -> expr
        self.sizes = {}   # entry index -> count
        self.typ = None

    def children(self):
        return list(self.elems.values())

    def body(self):
        pos = [0]

        def parse():
            p = pos[0]
            if p in self.sizes:
                n = self.sizes[p]
                pos[0] += 1
                return '{' + ', '.join(parse() for _ in range(n)) + '}'
            pos[0] += 1
            e = self.elems.get(p)
            return e.render() if e is not None else '/*?*/'
        return parse()

    def render(self):
        return ('%s = ' % self.typ if self.typ else '') + self.body()


class ListElem(Expr):
    def __init__(self, buf, off):
        self.buf, self.off = buf, off

    def render(self):
        return '/*listelem %d*/' % self.off


class FuncLifter:
    def __init__(self, mod, func):
        self.mod = mod
        self.f = func
        self.bc = func.bytecode
        self.is_method = func.objtype is not None
        self.ret_on_stack = mod.returns_on_stack(func)
        self.tempn = 0
        self.temps = {}       # temp id -> type name
        self.slots = {}       # slot number -> Slot template info
        self.slot_objtype = {}
        self.heap_slots = set()
        for i, (ot, pos) in enumerate(func.objvars):
            self.slot_objtype[pos] = ot
            if i < func.objvars_on_heap:
                self.heap_slots.add(pos)
        self.params = []      # (slot, DataType)
        off = 0
        if self.is_method:
            off = -1
        if self.ret_on_stack:
            self.hidden_slot = off
            off -= 1
        else:
            self.hidden_slot = None
        for dt in func.params:
            self.params.append((off, dt))
            off -= mod.stack_size(dt)
        self.param_slots = {s for s, _ in self.params}
        self.warnings = []
        self.listbufs = {}
        self.slot_funcdef = {}   # slot -> funcdef name of the handle last stored there

    # ---------------- CFG ----------------
    def build_cfg(self):
        bc = self.bc
        n = len(bc)
        leaders = {0}
        self.switch_tables = {}
        for i, (op, a) in enumerate(bc):
            if op in JUMPS:
                leaders.add(i + 1 + a[0])
                leaders.add(i + 1)
            elif op == 'RET':
                leaders.add(i + 1)
            elif op == 'JMPP':
                k = self.jump_table_size(i)
                self.switch_tables[i] = k
                for j in range(i + 1, i + 1 + k):
                    leaders.add(j)
                    if bc[j][0] == 'JMP':
                        leaders.add(j + 1 + bc[j][1][0])
                leaders.add(i + 1 + k)
                leaders.add(i + 1)
        leaders = sorted(x for x in leaders if 0 <= x < n)
        self.blocks = {}
        for idx, s in enumerate(leaders):
            e = leaders[idx + 1] if idx + 1 < len(leaders) else n
            self.blocks[s] = Block(s, e)
        self.order = leaders
        # find RET block
        self.ret_block = None
        for b in self.blocks.values():
            if bc[b.end - 1][0] == 'RET':
                self.ret_block = b.start
        self.epilogue = None
        if self.ret_block is not None:
            rb = self.blocks[self.ret_block]
            if all(bc[i][0] in ('FREE', 'RET', 'PSF', 'CALLSYS', 'ChkNullV') and
                   (bc[i][0] != 'CALLSYS' or str(self.mod.ufuncs[bc[i][1][0]].name).startswith('$beh2'))
                   for i in range(rb.start, rb.end)) and rb.start != 0:
                self.epilogue = rb.start

    def jump_table_size(self, i):
        """Number of entries in the JMPP table at i, from the range checks on the switch value."""
        bc = self.bc
        var = bc[i][1][0]
        lo = None
        src = var
        # SUBIi var, x, lo directly before JMPP (value - lowest case)
        for j in range(i - 1, max(-1, i - 4), -1):
            op, a = bc[j]
            if op == 'SUBIi' and a[0] == var:
                src, lo = a[1], a[2]
                break
        if lo is None:
            lo = 0
        hi = None
        for j in range(i - 1, max(-1, i - 60), -1):
            op, a = bc[j]
            if op == 'CMPIi' and a[0] == src and j + 1 < len(bc) and bc[j + 1][0] == 'JP' and a[1] >= lo:
                hi = a[1]
                break
        if hi is not None and hi >= lo:
            return hi - lo + 1
        k = 0
        while i + 1 + k < len(bc) and bc[i + 1 + k][0] == 'JMP':
            k += 1
        self.warnings.append('switch table size guessed %d at %d' % (k, i))
        return k

    # ---------------- helpers ----------------
    def slot(self, n):
        if self.is_method and n == 0:
            return This()
        return Slot(n)

    def new_temp(self, typ):
        self.tempn += 1
        t = Slot(100000 + self.tempn)
        self.temps[t.n] = typ
        return t

    def push(self, e, size=1):
        self.stack.append((e, size))

    def pop(self):
        if not self.stack:
            self.cur.warn.append('stack underflow')
            return Unknown('underflow'), 1
        return self.stack.pop()

    def pop_dwords(self, n):
        """Pop entries totalling n dwords; returns list of exprs (top first)."""
        out = []
        tot = 0
        while tot < n:
            e, s = self.pop()
            out.append(e)
            tot += s
        return out

    def stack_entry_at(self, off):
        tot = 0
        for k in range(len(self.stack) - 1, -1, -1):
            if tot == off:
                return k
            tot += self.stack[k][1]
        self.cur.warn.append('GET offset %d not found' % off)
        return None

    def protect_getobj(self, n):
        """Before variable n is overwritten, values GETOBJ already took from it (still waiting on
        the stack as call arguments) are saved in a temporary."""
        for k, (e, sz) in enumerate(self.stack):
            if isinstance(e, Slot) and e.n == n and getattr(e, 'getobj', False):
                ot = self.slot_objtype.get(n)
                t = self.new_temp(self.mod.objvar_type(ot) if ot is not None else None)
                self.cur.stmts.append(Assign(t, Slot(n), handle=ot is not None))
                self.stack[k] = (t, sz)

    def emit(self, st):
        if isinstance(st, Assign) and isinstance(st.lhs, Slot) and self.stack:
            self.protect_getobj(st.lhs.n)
        if isinstance(st, Assign) and isinstance(st.lhs, ListElem):
            if st.lhs.buf is not None:
                v = st.rhs
                if isinstance(v, Slot):
                    for prev in reversed(self.cur.stmts):
                        if isinstance(prev, Assign) and isinstance(prev.lhs, Slot) and prev.lhs.n == v.n:
                            if prev.op == '=' and not getattr(prev, 'objassign', False):
                                v = clone(prev.rhs)
                            break
                st.lhs.buf.elems[st.lhs.off] = v
            return
        self.cur.stmts.append(st)

    def deref(self, e):
        if isinstance(e, Addr):
            return e.lv
        if isinstance(e, Slot) and e.n == self.hidden_slot:
            return RetSlot()
        return Deref(e)

    def objexpr(self, e):
        """Object referenced by a pointer value on the stack."""
        if isinstance(e, Addr):
            return e.lv
        return e

    def resolve_ph(self, e):
        if isinstance(e, Placeholder):
            self.cur.warn.append('unresolved VAR')
            return e.slot
        return e

    def fname(self, fi):
        return self.mod.ufuncs[fi]

    def prop(self, pi):
        ot, nm = self.mod.uprops[pi]
        dt = self.mod.prop_types.get((ot.name, nm)) if ot is not None else None
        return nm, dt

    def glob(self, gi):
        nm, ns, dt, modprop = self.mod.uglobals[gi]
        return Glob(nm, ns, dt)

    # ---------------- calls ----------------
    def do_call(self, f, kind):
        mod = self.mod
        if f is None:
            self.cur.warn.append('null function call')
            return
        name = str(f.name)
        if name == '$str':
            e = self.pop()[0]
            self.vreg = e if isinstance(e, StrConst) else Unknown('$str')
            return
        obj = None
        if f.objtype is not None and not name.startswith('$beh3') and not name.startswith('$beh4') \
                and name != '$fact' and name != '$list':
            obj = self.resolve_ph(self.pop()[0])
        retptr = None
        if mod.returns_on_stack(f):
            retptr = self.resolve_ph(self.pop()[0])
        args = []
        for dt in f.params:
            sz = mod.stack_size(dt)
            es = [self.resolve_ph(x) for x in self.pop_dwords(sz)]
            tids = [x for x in es if isinstance(x, TypeIdArg)]
            es = [x for x in es if not isinstance(x, TypeIdArg)] or es
            a0 = es[0]
            if tids:
                base = a0.lv if isinstance(a0, Addr) else a0
                base.qtype = tids[0].typ
            if tids and getattr(tids[0].typ, 'handle', False) and not isinstance(a0, (Null, AtExpr)):
                a0 = AtExpr(a0.lv if isinstance(a0, Addr) else a0)
            args.append(a0)
        self.call_kind = kind
        self.finish_call(f, name, obj, retptr, args)

    def finish_call(self, f, name, obj, retptr, args):
        mod = self.mod
        tname = mod.objtype_name(f.objtype) if f.objtype is not None else None
        # string constant factory
        if name == '$str':
            sc = [a for a in args if isinstance(a, StrConst)]
            self.vreg = sc[0] if sc else Unknown('$str')
            return
        if name.startswith('$beh2'):  # destructor
            return
        if name.startswith('$beh0') or name.startswith('$beh1'):  # constructor on memory
            target = self.deref(obj)
            if len(args) == 1 and f.params and f.params[0].token == 'ttIdentifier' and \
                    f.params[0].obj is not None and f.params[0].obj.name == (f.objtype.name if f.objtype else None):
                val = args[0]
                if isinstance(val, Addr):
                    val = val.lv
            else:
                val = Construct(tname, args)
            self.emit(Assign(self.lvalue(target), val))
            return
        if name.startswith('$beh3') or name.startswith('$beh4') or name == '$fact' or name == '$list':
            typ = mod.objtype_name(f.ret.obj) if f.ret is not None and f.ret.obj is not None else tname
            if (name.startswith('$beh4') or name == '$list') and args and isinstance(args[0], Slot) and args[0].n in self.listbufs:
                val = self.listbufs[args[0].n]
                val.typ = typ
            else:
                val = Construct(typ, args)
            t = self.new_temp(typ + '@')
            self.emit(Assign(t, val, handle=True))
            self.oreg = t
            return
        if name == '$dlgte':
            self.oreg = Construct('/*delegate*/', args)
            return
        # build expression
        call = None
        ob = self.objexpr(obj) if obj is not None else None
        if ob is not None and isinstance(ob, This) and f.objtype is not None and name == f.objtype.name                 and self.f.objtype is not None and self.f.objtype.name != f.objtype.name:
            self.emit(ExprStmt(Call('super', args, None, None)))
            return
        if ob is not None and name in OPASSIGN and len(args) == 1:
            a0 = args[0].lv if isinstance(args[0], Addr) else args[0]
            st = Assign(ob, a0, op=OPASSIGN[name])
            st.objassign = True
            self.emit(st)
            self.vreg = Addr(clone(ob))
            return
        if ob is not None and name == 'opIndex' and len(args) == 1:
            call = Index(ob, args[0], f)
        elif ob is not None and name in OPMETHODS and len(args) == 1:
            call = Bin(OPMETHODS[name], ob, args[0])
            call.impure = True
            call.typ = mod.base_type(f.ret)
        elif ob is not None and name.endswith('_r') and name[:-2] in OPMETHODS and len(args) == 1:
            call = Bin(OPMETHODS[name[:-2]], args[0], ob)
            call.impure = True
            call.typ = mod.base_type(f.ret)
        elif ob is not None and name == 'opEquals' and len(args) == 1:
            call = Bin('==', ob, args[0])
            call.impure = True
        elif ob is not None and name == 'opNeg' and not args:
            call = Un('-', ob)
        else:
            if ob is not None:
                call = Call(name, args, ob, f)
                # A direct (non-virtual) CALL of a base-class method on 'this' is Base::method()
                if getattr(self, 'call_kind', None) == 'CALL' and isinstance(ob, This) and f.objtype is not None                         and self.f.objtype is not None and f.objtype.name != self.f.objtype.name:
                    call.scope = mod.objtype_name(f.objtype)
            else:
                call = Call(name, args, None, f, f.ns)
        # deliver the result
        rt = f.ret
        if retptr is not None:
            tgt = self.deref(retptr)
            self.emit(Assign(self.lvalue(tgt), call))
            return
        if rt is None or rt.token == 'ttVoid':
            self.emit(ExprStmt(call))
            return
        if rt.ref:
            self.vreg = Addr(call)
            return
        if mod.is_obj(rt):
            t = self.new_temp(mod.base_type(rt))
            self.emit(Assign(t, call, handle=True))
            self.oreg = t
            return
        t = self.new_temp(mod.base_type(rt))
        self.emit(Assign(t, call))
        self.vreg = t

    def lvalue(self, e):
        if isinstance(e, Addr):
            return e.lv
        return e

    def funcdef_of(self, e):
        """Name of the funcdef type of a handle expression, if it can be determined."""
        if isinstance(e, Addr):
            e = e.lv
        dt = None
        if isinstance(e, Index) and e.func is not None:
            dt = e.func.ret
        elif isinstance(e, Call) and e.func is not None:
            dt = e.func.ret
        elif isinstance(e, (Field, Glob)):
            dt = e.typ
        elif isinstance(e, Slot):
            if e.n in self.slot_funcdef:
                return self.slot_funcdef[e.n]
            for s, pdt in self.params:
                if s == e.n:
                    dt = pdt
            if dt is None:
                ot = self.slot_objtype.get(e.n)
                if ot is not None and ot.name in self.mod.funcdefs:
                    return ot.name
        elif isinstance(e, FuncRef):
            return None
        if dt is not None and getattr(dt, 'obj', None) is not None:
            if dt.obj.name in self.mod.funcdefs:
                return dt.obj.name
            if dt.obj.kind == 'c':
                return dt.obj.name
        return None

    def call_ptr(self, slot):
        ot = self.slot_objtype.get(slot)
        fd = None
        if slot in self.slot_funcdef:
            fd = self.mod.funcdefs.get(self.slot_funcdef[slot])
        if fd is None and ot is not None:
            fd = self.mod.funcdefs.get(ot.name)
        if fd is None:
            # parameters may also be funcdef handles
            for s, dt in self.params:
                if s == slot and dt.obj is not None:
                    fd = self.mod.funcdefs.get(dt.obj.name)
        if fd is None:
            self.cur.warn.append('CallPtr with unknown funcdef')
            self.emit(ExprStmt(Call(Slot(slot).render(), [])))
            return
        args = []
        for dt in fd.params:
            es = [self.resolve_ph(x) for x in self.pop_dwords(self.mod.stack_size(dt))]
            args.append(es[0])
        call = Call('', args, None, fd)
        call.fptr = self.slot(slot)
        call.name = None
        expr = FPtrCall(self.slot(slot), args)
        rt = fd.ret
        if rt is None or rt.token == 'ttVoid':
            self.emit(ExprStmt(expr))
        elif self.mod.is_obj(rt):
            t = self.new_temp(self.mod.base_type(rt))
            self.emit(Assign(t, expr, handle=True))
            self.oreg = t
        else:
            t = self.new_temp(self.mod.base_type(rt))
            self.emit(Assign(t, expr))
            self.vreg = t

    def alloc(self, ti, fi):
        mod = self.mod
        ot = mod.utypes[ti]
        tname = mod.objtype_name(ot)
        args = []
        if fi:
            f = mod.ufuncs[fi - 1]
            for dt in f.params:
                es = [self.resolve_ph(x) for x in self.pop_dwords(mod.stack_size(dt))]
                es = [x for x in es if not isinstance(x, TypeIdArg)] or es
                args.append(es[0])
        dest = self.pop()[0]
        if ot is not None and ot.name in VALUE_TYPES and len(args) == 1:
            val = args[0].lv if isinstance(args[0], Addr) else args[0]
            handle = False
        else:
            val = Construct(tname, args)
            handle = not (ot is not None and ot.name in VALUE_TYPES)
        if isinstance(dest, Addr):
            self.emit(Assign(dest.lv, val, handle=handle))
        elif isinstance(dest, Lit) and dest.text == '0':
            self.emit(ExprStmt(val))
        else:
            self.emit(Assign(self.deref(dest), val, handle=handle))

    # ---------------- main lift ----------------
    def lift(self):
        self.build_cfg()
        bc = self.bc
        for s in self.order:
            b = self.blocks[s]
            self.cur = b
            self.stack = []
            self.vreg = None
            self.oreg = None
            self.moved = set()
            i = b.start
            while i < b.end:
                op, a = bc[i]
                self.step(i, op, a)
                i += 1
            if b.term is None:
                # falls through
                nxt = b.end
                b.term = Goto(nxt)
            if self.stack:
                b.warn.append('stack not empty at block end: %r' % [e for e, _ in self.stack])
            b.end_vreg = self.vreg
            b.end_oreg = self.oreg
        self.fix_returns()
        for b in self.blocks.values():
            b.succs = term_targets(b.term)
        for b in self.blocks.values():
            for t in b.succs:
                if t in self.blocks:
                    self.blocks[t].preds.append(b.start)
        return self

    def return_term(self, b):
        """Terminator for a block that leaves through the epilogue."""
        f = self.f
        # scope cleanup (FREE) after the return value is computed is irrelevant
        while b.stmts and getattr(b.stmts[-1], 'is_free', False):
            b.stmts.pop()
        if self.ret_on_stack:
            b.stmts = [s for s in b.stmts if not getattr(s, 'is_free', False) or
                       not any(isinstance(t, Assign) and isinstance(t.lhs, RetSlot) for t in b.stmts[:b.stmts.index(s)])]
        rt = f.ret
        if rt is None or rt.token == 'ttVoid':
            return RetTerm(None)
        if self.ret_on_stack:
            # last statement should be an assignment to the hidden return slot
            for k in range(len(b.stmts) - 1, -1, -1):
                st = b.stmts[k]
                if isinstance(st, Assign) and isinstance(st.lhs, RetSlot):
                    del b.stmts[k]
                    return RetTerm(st.rhs)
            return RetTerm(Unknown('retval'))
        if rt.ref:
            v = b.end_vreg
            v = clone(v)
            return RetTerm(v.lv if isinstance(v, Addr) else (v or Unknown('retref')))
        if self.mod.is_obj(rt):
            return RetTerm(clone(b.end_oreg) if b.end_oreg is not None else Unknown('retobj'), handle=True)
        return RetTerm(clone(b.end_vreg) if b.end_vreg is not None else Unknown('retval'))

    def fix_returns(self):
        ep = self.epilogue
        for b in list(self.blocks.values()):
            t = b.term
            if ep is not None and b.start == ep:
                continue
            if isinstance(t, RetTerm) and t.e is None and t.__dict__.get('pending'):
                b.term = self.return_term(b)
            if ep is None:
                continue
            if isinstance(t, Goto) and t.t == ep:
                b.term = self.return_term(b)
            elif isinstance(t, CondJump) and (t.t == ep or t.f == ep):
                # create synthetic return block
                rb = Block(-(len(self.blocks) + 1000), -1)
                rb.term = self.return_term(b)
                rb.end_vreg = b.end_vreg
                rb.end_oreg = b.end_oreg
                self.blocks[rb.start] = rb
                self.order.append(rb.start)
                if t.t == ep:
                    t.t = rb.start
                if t.f == ep:
                    t.f = rb.start
        if ep is not None:
            del self.blocks[ep]
            self.order.remove(ep)

    def step(self, i, op, a):
        mod = self.mod
        S = self.slot
        b = self.cur
        if op in ('SUSPEND', 'CHKREF', 'ChkRefS', 'ChkNullV', 'JitEntry'):
            return
        if op == 'RET':
            t = RetTerm(None)
            t.pending = True
            b.term = t
            return
        if op in JUMPS:
            tgt = i + 1 + a[0]
            if op == 'JMP':
                b.term = Goto(tgt)
                return
            c = self.cond_for(op)
            b.term = CondJump(c, tgt, i + 1)
            return
        if op == 'JMPP':
            k = self.switch_tables[i]
            cases = []
            for j in range(k):
                ins = self.bc[i + 1 + j]
                cases.append((j, i + 1 + j + 1 + ins[1][0] if ins[0] == 'JMP' else i + 1 + j))
            b.term = SwitchJump(S(a[0]), cases, None)
            return
        # ---- stack pushes ----
        if op == 'PshC4':
            self.push(RawConst(a[0], 4))
        elif op == 'PshC8':
            self.push(RawConst(a[0], 8), 2)
        elif op == 'PshV4':
            self.push(S(a[0]))
        elif op == 'PshV8':
            self.push(S(a[0]), 2)
        elif op == 'PshVPtr':
            self.push(S(a[0]))
        elif op == 'PSF':
            self.push(Addr(S(a[0])))
        elif op == 'PshNull':
            self.push(Null())
        elif op == 'PshGPtr':
            self.push(self.glob(a[0]))
        elif op == 'PGA':
            self.push(Addr(self.glob(a[0])))
        elif op == 'PshG4':
            self.push(self.glob(a[0]))
        elif op == 'PshRPtr':
            self.push(clone(self.vreg) if self.vreg is not None else Unknown('vreg'))
        elif op == 'STR':
            self.push(StrConst(mod.ustrings[a[0]]), 2)
        elif op == 'FuncPtr':
            f = mod.ufuncs[a[0]]
            self.push(FuncRef(str(f.name), f.ns or ''))
        elif op == 'TYPEID':
            self.push(TypeIdArg(mod.utypeids[a[0]]))
        elif op == 'VAR':
            self.push(Placeholder(S(a[0])))
        elif op in ('GETOBJ', 'GETREF', 'GETOBJREF'):
            k = self.stack_entry_at(a[0])
            if k is not None:
                e, sz = self.stack[k]
                if isinstance(e, Placeholder):
                    if op == 'GETREF':
                        e = Addr(e.slot)
                    else:
                        e = e.slot
                        if isinstance(e, Slot):
                            # GETOBJ takes the variable's value now; remember that, so a later
                            # write to the same variable before the call does not change the argument.
                            e = Slot(e.n)
                            e.getobj = True
                self.stack[k] = (e, sz)
        elif op == 'PopPtr':
            self.pop()
        elif op == 'PopRPtr':
            self.vreg = self.pop()[0]
        elif op == 'RDSPtr':
            e, sz = self.pop()
            self.push(self.deref(e))
        elif op == 'ADDSi':
            e, sz = self.pop()
            nm, dt = self.prop(a[0])
            self.push(Addr(Field(self.objexpr(e), nm, dt)))
        elif op == 'PshListElmnt':
            buf = self.listbufs.get(a[0])
            self.push(Addr(ListElem(buf, a[1])))
        elif op == 'AllocMem':
            self.listbufs[a[0]] = ListBuf(a[0])
        elif op == 'SetListSize':
            lb = self.listbufs.get(a[0])
            if lb is not None:
                lb.sizes[a[1]] = a[2]
        # ---- registers ----
        elif op == 'CpyVtoR4' or op == 'CpyVtoR8':
            self.vreg = S(a[0])
        elif op == 'CpyRtoV4' or op == 'CpyRtoV8':
            self.emit(Assign(S(a[0]), clone(self.vreg) if self.vreg is not None else Unknown('vreg')))
        elif op == 'LDG':
            self.vreg = Addr(self.glob(a[0]))
        elif op == 'LDV':
            self.vreg = Addr(S(a[0]))
        elif op == 'LoadThisR':
            nm, dt = self.prop(a[0])
            self.vreg = Addr(Field(This() if self.is_method else Slot(0), nm, dt))
        elif op in ('LoadRObjR', 'LoadVObjR'):
            nm, dt = self.prop(a[1])
            self.vreg = Addr(Field(S(a[0]), nm, dt))
        elif op in ('RDR1', 'RDR2', 'RDR4', 'RDR8'):
            self.emit(Assign(S(a[0]), self.deref(clone(self.vreg) if self.vreg is not None else Unknown('vreg'))))
        elif op in ('WRTV1', 'WRTV2', 'WRTV4', 'WRTV8'):
            self.emit(Assign(self.deref(clone(self.vreg) if self.vreg is not None else Unknown('vreg')), S(a[0])))
        elif op == 'STOREOBJ':
            self.emit(Assign(S(a[0]), self.oreg if self.oreg is not None else Unknown('oreg'), handle=True))
            self.oreg = None
        elif op == 'LOADOBJ':
            self.oreg = S(a[0])
            self.moved.add(a[0])
        elif op == 'ClrVPtr':
            self.emit(Assign(S(a[0]), Null(), handle=True))
        elif op == 'FREE':
            if a[0] not in self.moved:
                st = Assign(S(a[0]), Null(), handle=True)
                st.is_free = True
                self.emit(st)
        elif op == 'RefCpyV':
            e = self.stack[-1][0] if self.stack else Unknown('underflow')
            e = clone(e)
            fdn = self.funcdef_of(e)
            if fdn is not None:
                self.slot_funcdef[a[0]] = fdn
            self.emit(Assign(S(a[0]), self.objexpr(e) if isinstance(e, Addr) and not isinstance(e.lv, (Slot, Glob, Field)) else e, handle=True))
        elif op == 'REFCPY':
            d = self.pop()[0]
            src = self.stack[-1][0] if self.stack else Unknown('underflow')
            self.emit(Assign(self.deref(d), clone(src), handle=True))
        elif op == 'Cast':
            e = self.pop()[0]
            self.oreg = HandleCast(mod.objtype_name(mod.utypeids[a[0]].obj) if mod.utypeids[a[0]].obj else '?',
                                   self.deref(e))
        elif op == 'CmpPtr':
            self.vreg = Cmp(S(a[0]), S(a[1]), 'ptr')
        # ---- set / copy ----
        elif op in ('SetV1', 'SetV2', 'SetV4', 'SetV8'):
            w = {'SetV1': 1, 'SetV2': 2, 'SetV4': 4, 'SetV8': 8}[op]
            self.emit(Assign(S(a[0]), RawConst(a[1], w)))
        elif op in ('CpyVtoV4', 'CpyVtoV8'):
            self.emit(Assign(S(a[0]), S(a[1])))
        elif op == 'CpyGtoV4':
            self.emit(Assign(S(a[0]), self.glob(a[1])))
        elif op == 'CpyVtoG4':
            self.emit(Assign(self.glob(a[1]), S(a[0])))
        elif op == 'SetG4':
            g = self.glob(a[0])
            self.emit(Assign(g, RawConst(a[1], 4)))
        elif op == 'LdGRdR4':
            self.vreg = Addr(self.glob(a[1]))
            self.emit(Assign(S(a[0]), self.glob(a[1])))
        # ---- arithmetic ----
        elif op in ARITH3:
            o, t = ARITH3[op]
            e = Bin(o, S(a[1]), S(a[2]))
            e.typ = t
            self.emit(Assign(S(a[0]), e))
        elif op in ARITHI:
            o, t = ARITHI[op]
            e = Bin(o, S(a[1]), RawConst(a[2], 4, 'float' if t == 'float' else 'int'))
            e.typ = t
            self.emit(Assign(S(a[0]), e))
        elif op == 'NOT':
            self.emit(Assign(S(a[0]), negate(S(a[0]))))
        elif op in ('NEGi', 'NEGf', 'NEGd', 'NEGi64'):
            self.emit(Assign(S(a[0]), Un('-', S(a[0]))))
        elif op in ('BNOT', 'BNOT64'):
            self.emit(Assign(S(a[0]), Un('~', S(a[0]))))
        elif op in ('IncVi', 'IncVi64', 'IncVf', 'IncVd'):
            self.emit(ExprStmt(Un('++', S(a[0]), post=True)))
        elif op in ('DecVi', 'DecVi64', 'DecVf', 'DecVd'):
            self.emit(ExprStmt(Un('--', S(a[0]), post=True)))
        elif op in ('INCi', 'INCi16', 'INCi8', 'INCi64', 'INCf', 'INCd'):
            self.emit(ExprStmt(Un('++', self.deref(clone(self.vreg)), post=True)))
        elif op in ('DECi', 'DECi16', 'DECi8', 'DECi64', 'DECf', 'DECd'):
            self.emit(ExprStmt(Un('--', self.deref(clone(self.vreg)), post=True)))
        elif op in CONV_INPLACE:
            to, fr = CONV_INPLACE[op]
            c = Conv(to, S(a[0]))
            c.from_typ = fr
            self.emit(Assign(S(a[0]), c))
        elif op in CONV2:
            to, fr = CONV2[op]
            c = Conv(to, S(a[1]))
            c.from_typ = fr
            self.emit(Assign(S(a[0]), c))
        # ---- compare ----
        elif op in CMP2:
            self.vreg = Cmp(S(a[0]), S(a[1]), CMP2[op])
        elif op in CMPI:
            t = CMPI[op]
            self.vreg = Cmp(S(a[0]), RawConst(a[1], 4, t if t != 'int' else None), t)
        elif op in ('TZ', 'TNZ', 'TS', 'TNS', 'TP', 'TNP'):
            rel = {'TZ': '==', 'TNZ': '!=', 'TS': '<', 'TNS': '>=', 'TP': '>', 'TNP': '<='}[op]
            self.vreg = self.relation(clone(self.vreg), rel)
        # ---- calls ----
        elif op in ('CALL', 'CALLSYS', 'CALLINTF', 'Thiscall1'):
            self.do_call(mod.ufuncs[a[0]], op)
        elif op == 'CallPtr':
            self.call_ptr(a[0])
        elif op == 'ALLOC':
            self.alloc(a[0], a[1])
        elif op == 'CALLBND':
            self.cur.warn.append('CALLBND unsupported')
        else:
            self.cur.warn.append('unhandled op %s' % op)

    def relation(self, v, rel):
        if v is None:
            return Unknown('vreg')
        if isinstance(v, Cmp):
            return v.rel(rel)
        zero = Lit('0')
        if rel == '==':
            return negate(v)
        if rel == '!=':
            return v
        return Bin(rel, v, zero)

    def cond_for(self, op):
        v = clone(self.vreg)
        if v is None:
            v = Unknown('vreg')
        if op == 'JLowZ':
            return negate(v)
        if op == 'JLowNZ':
            return v
        rel = {'JZ': '==', 'JNZ': '!=', 'JS': '<', 'JNS': '>=', 'JP': '>', 'JNP': '<='}[op]
        return self.relation(v, rel)


class RetSlot(Expr):
    def render(self):
        return '/*retval*/'


class FPtrCall(Expr):
    prec = PREC_POSTFIX
    impure = True

    def __init__(self, fp, args):
        self.fp, self.args = fp, list(args)

    def children(self):
        return [self.fp] + list(self.args)

    def replace_children(self, fn):
        fp = fn(self.fp)
        args = [fn(a) for a in self.args]
        if fp is self.fp and all(x is y for x, y in zip(args, self.args)):
            return self
        return FPtrCall(fp, args)

    def render(self):
        return '%s(%s)' % (self.fp.r(PREC_POSTFIX), ', '.join(x.r(PREC_ASSIGN + 1) for x in self.args))


def term_targets(t):
    if isinstance(t, Goto):
        return [t.t]
    if isinstance(t, CondJump):
        return [t.t, t.f]
    if isinstance(t, SwitchJump):
        out = [x for _, x in t.cases]
        if t.default is not None:
            out.append(t.default)
        return out
    return []
