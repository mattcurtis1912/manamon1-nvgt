"""Split variable slots into webs (def-use connected components) and infer their types."""
from ir import *  # noqa: F401,F403
from lift import FPtrCall, RetSlot, ListBuf
from passes import block_items, slot_nodes
from modinfo import VALUE_TYPES

CMPKIND_TYPE = {'int': 'int', 'uint': 'uint', 'float': 'float', 'double': 'double', 'int64': 'int64',
                'uint64': 'uint64'}
WIDTH_FALLBACK = {1: 'bool', 2: 'int16', 4: 'int', 8: 'int64'}


class UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        p = self.p
        p.setdefault(x, x)
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def out_arg_slots(st):
    """Slot nodes passed to &out parameters in this statement (they are written, not read)."""
    res = []
    for e in st.exprs():
        if e is None:
            continue
        for n in e.walk():
            if isinstance(n, Call) and n.func is not None:
                f = n.func
                for i, a in enumerate(n.args):
                    if i >= len(f.params):
                        break
                    fl = f.inout[i] if i < len(f.inout) else 0
                    if f.params[i].ref and (fl & 3) == 2:
                        b = a
                        if isinstance(b, (Addr, AtExpr)):
                            b = b.lv if isinstance(b, Addr) else b.e
                        if isinstance(b, Slot):
                            res.append(b)
    return res


def pure_def(st):
    return isinstance(st, Assign) and st.op == '=' and isinstance(st.lhs, Slot) and not getattr(st, 'objassign', False)


def compute_webs(L):
    """Annotate every Slot node with .web = (slot, root def id)."""
    blocks = L.blocks
    defs = {}      # def id -> (slot n)
    gen = {}
    kill_slots = {}
    did = 0
    for s in L.order:
        b = blocks[s]
        g = {}
        for st in block_items(b):
            for o in out_arg_slots(st):
                did += 1
                o._defid = did
                defs[did] = o.n
                g[o.n] = {did}
            if pure_def(st):
                did += 1
                st._defid = did
                defs[did] = st.lhs.n
                g[st.lhs.n] = {did}
        gen[s] = g
        kill_slots[s] = set(g)
    # reaching definitions: map slot -> set(def ids)
    rin = {s: {} for s in blocks}
    rout = {s: {} for s in blocks}
    preds = {s: [] for s in blocks}
    for s, b in blocks.items():
        for t in b.succs:
            if t in preds:
                preds[t].append(s)
    changed = True
    while changed:
        changed = False
        for s in L.order:
            inn = {}
            for p in preds[s]:
                for k, v in rout[p].items():
                    inn.setdefault(k, set()).update(v)
            out = {k: set(v) for k, v in inn.items() if k not in kill_slots[s]}
            for k, v in gen[s].items():
                out[k] = set(v)
            if inn != rin[s] or out != rout[s]:
                rin[s], rout[s] = inn, out
                changed = True
    uf = UF()
    for s in L.order:
        b = blocks[s]
        cur = {k: set(v) for k, v in rin[s].items()}
        for st in block_items(b):
            # uses first
            uses = []
            if isinstance(st, Assign):
                if isinstance(st.lhs, Slot):
                    if st.op != '=' or getattr(st, 'objassign', False):
                        uses.append(st.lhs)
                else:
                    uses.extend(slot_nodes(st.lhs))
                uses.extend(slot_nodes(st.rhs))
            else:
                for e in st.exprs():
                    if e is not None:
                        uses.extend(slot_nodes(e))
            outs = out_arg_slots(st)
            outids = {id(o) for o in outs}
            uses = [u for u in uses if id(u) not in outids]
            for u in uses:
                rd = cur.get(u.n)
                if not rd:
                    key = ('undef', u.n)
                    u.web = key
                    uf.find(key)
                else:
                    rd = sorted(rd)
                    for d in rd[1:]:
                        uf.union(rd[0], d)
                    u.web = rd[0]
            for o in outs:
                cur[o.n] = {o._defid}
                o.web = o._defid
            if pure_def(st):
                cur[st.lhs.n] = {st._defid}
                st.lhs.web = st._defid
    # finalize to roots
    L.web_uf = uf
    for s in L.order:
        for st in block_items(blocks[s]):
            for e in st.exprs():
                if e is None:
                    continue
                for n in slot_nodes(e):
                    w = getattr(n, 'web', None)
                    if w is None:
                        n.web = ('undef', n.n)
                    n.web = (n.n, uf.find(n.web))


class Typer:
    def __init__(self, L):
        self.L = L
        self.mod = L.mod
        self.webtype = {}
        self.cands = {}   # web -> list of (prio, type)
        self.copies = []  # (web, web)

    def add(self, web, typ, prio):
        if typ is None or web is None:
            return
        if typ.endswith('&'):
            typ = typ[:-1]
        if typ.startswith('const '):
            typ = typ[6:]
        self.cands.setdefault(web, []).append((prio, typ))

    def dt_type(self, dt):
        if dt is None:
            return None
        return self.mod.base_type(dt)

    def typeof(self, e):
        m = self.mod
        if isinstance(e, Addr):
            return self.typeof(e.lv)
        if isinstance(e, Slot):
            return self.webtype.get(e.web) or self.fixed_type(e.n)
        if isinstance(e, Lit):
            return e.typ
        if isinstance(e, StrConst):
            return 'string'
        if isinstance(e, Glob):
            return self.dt_type(e.typ)
        if isinstance(e, Field):
            return self.dt_type(e.typ)
        if isinstance(e, Call):
            if e.func is not None and e.func.ret is not None:
                return self.dt_type(e.func.ret)
            return None
        if isinstance(e, Index):
            if e.func is not None and e.func.ret is not None:
                return self.dt_type(e.func.ret)
            return None
        if isinstance(e, Bin):
            if e.op in ('==', '!=', '<', '>', '<=', '>=', '&&', '||', '^^', 'is', '!is'):
                return 'bool'
            return getattr(e, 'typ', None)
        if isinstance(e, Un):
            if e.op == '!':
                return 'bool'
            return self.typeof(e.a)
        if isinstance(e, Conv):
            return e.typ
        if isinstance(e, HandleCast):
            return e.typ + '@'
        if isinstance(e, Construct):
            if e.typ in VALUE_TYPES:
                return e.typ
            return e.typ + '@' if not e.typ.endswith('@') else e.typ
        if isinstance(e, RawConst):
            return e.typ
        return None

    def fixed_type(self, n):
        L = self.L
        if n in L.temps:
            return L.temps[n]
        ot = L.slot_objtype.get(n)
        if ot is not None:
            return self.mod.objvar_type(ot)
        for s, dt in L.params:
            if s == n:
                return self.mod.base_type(dt)
        return None

    def collect(self):
        L = self.L
        m = self.mod
        for s in L.order:
            b = L.blocks[s]
            for st in block_items(b):
                if isinstance(st, Assign):
                    if isinstance(st.lhs, Slot):
                        w = st.lhs.web
                        t = self.typeof(st.rhs)
                        if t is not None and not isinstance(st.rhs, RawConst):
                            self.add(w, t, 3)
                        if isinstance(st.rhs, Slot):
                            self.copies.append((w, st.rhs.web))
                        if isinstance(st.rhs, RawConst):
                            self.add(w, WIDTH_FALLBACK.get(st.rhs.width), 0)
                    else:
                        if isinstance(st.rhs, Slot):
                            self.add(st.rhs.web, self.typeof(st.lhs), 2)
                if isinstance(st, CondJump):
                    c = st.c
                    while isinstance(c, Un) and c.op == '!':
                        c = c.a
                    if isinstance(c, Slot):
                        self.add(c.web, 'bool', 1)
                if isinstance(st, RetTerm) and isinstance(st.e, Slot):
                    self.add(st.e.web, self.dt_type(L.f.ret), 2)
                for e in st.exprs():
                    if e is not None:
                        self.visit_uses(e)

    def visit_uses(self, e):
        m = self.mod
        for n in e.walk():
            if isinstance(n, (Call, Index)) and n.func is not None:
                f = n.func
                args = n.args if isinstance(n, Call) else [n.idx]
                for i, a in enumerate(args):
                    if i < len(f.params):
                        pt = self.dt_type(f.params[i])
                        if pt in ('?', None) or (len(pt) == 1 and pt.isupper()):
                            continue
                        a2 = a.lv if isinstance(a, Addr) else a
                        if isinstance(a2, Slot):
                            self.add(a2.web, pt, 2)
                        elif isinstance(a2, RawConst):
                            a2.typ = a2.typ or pt
            elif isinstance(n, Bin):
                kt = getattr(n, 'cmpkind', None) or getattr(n, 'typ', None)
                if kt in CMPKIND_TYPE:
                    # the opcode's own signedness/width is the strongest evidence for integers
                    prio = 4 if CMPKIND_TYPE[kt] in ('int', 'uint', 'int64', 'uint64') else 2
                    for x in (n.a, n.b):
                        if isinstance(x, Slot):
                            self.add(x.web, CMPKIND_TYPE[kt], prio)
                        elif isinstance(x, RawConst) and x.typ is None:
                            x.typ = CMPKIND_TYPE[kt]
            elif isinstance(n, Conv):
                fr = getattr(n, 'from_typ', None)
                if fr and isinstance(n.a, Slot):
                    self.add(n.a.web, fr, 4)
                elif fr and isinstance(n.a, RawConst):
                    # e.g. dTOi of a raw 64-bit constant: the bits are a double
                    n.a.typ = fr
            elif isinstance(n, Slot) and getattr(n, 'qtype', None) is not None:
                self.add(n.web, self.mod.base_type(n.qtype), 2)
            elif isinstance(n, Un) and n.op in ('++', '--') and isinstance(n.a, Slot):
                self.add(n.a.web, 'int', 1)

    def resolve(self):
        L = self.L
        allwebs = set(self.cands)
        for a, b in self.copies:
            allwebs.add(a)
            allwebs.add(b)
        for w in allwebs:
            t = self.fixed_type(w[0])
            if t is not None:
                self.webtype[w] = t
        # Small-integer signedness comes from the read side (swTOi/uwTOi, sbTOi/ubTOi), which often
        # applies to a temporary copy of the variable; the write side (iTOw/iTOb) cannot tell
        # signed from unsigned. Share that evidence across plain copies so e.g. an int16 counter
        # is not declared uint16 (which wraps to 65535 instead of -1).
        small = ('int16', 'uint16', 'int8', 'uint8')
        for _ in range(4):
            changed = False
            for a, b in self.copies:
                for x, y in ((a, b), (b, a)):
                    for p, t in list(self.cands.get(y, [])):
                        if p == 4 and t in small and (4, t) not in self.cands.get(x, []):
                            self.cands.setdefault(x, []).append((4, t))
                            changed = True
            if not changed:
                break
        for _ in range(6):
            for w in allwebs:
                if w in self.webtype and self.fixed_type(w[0]) is not None:
                    continue
                cs = self.cands.get(w, [])
                best = None
                if cs:
                    mp = max(p for p, _ in cs)
                    for p, t in cs:
                        if p == mp:
                            best = t
                            break
                    # Integer-opcode evidence (prio 4) only decides between integer types:
                    # bools are compared with CMPi too, so a bool definition still wins.
                    if mp == 4 and any(p >= 1 and t == 'bool' for p, t in cs):
                        best = 'bool'
                    if mp >= 2:
                        self.webtype[w] = best
                        continue
                # copy propagation
                for a, b in self.copies:
                    o = b if a == w else (a if b == w else None)
                    if o is not None and o in self.webtype and self.cands_prio(w) < 2:
                        best = self.webtype[o]
                        break
                if best is not None:
                    self.webtype[w] = best

    def cands_prio(self, w):
        cs = self.cands.get(w)
        return max(p for p, _ in cs) if cs else -1

    def apply_consts(self):
        L = self.L
        for s in L.order:
            for st in block_items(L.blocks[s]):
                if isinstance(st, Assign):
                    if isinstance(st.rhs, RawConst):
                        # The destination's (final) type decides how the raw bits read; an
                        # earlier pass may have guessed from the width alone (e.g. int64 for
                        # what is really a double).
                        t = self.typeof(st.lhs)
                        if t is not None or st.rhs.typ is None:
                            st.rhs.typ = t
                    elif isinstance(st.rhs, Slot) is False and isinstance(st.rhs, RawConst):
                        pass
                if isinstance(st, RetTerm) and isinstance(st.e, RawConst):
                    st.e.typ = self.dt_type(L.f.ret)


def run_typing(L):
    compute_webs(L)
    T = Typer(L)
    T.collect()
    T.resolve()
    T.apply_consts()
    L.typer = T
    return T
