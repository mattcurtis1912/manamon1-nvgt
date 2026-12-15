"""Dataflow passes over lifted IR: liveness, temp inlining, webs and type inference."""
from ir import *  # noqa: F401,F403
from lift import FPtrCall, RetSlot, ListBuf

TEMP_BASE = 100000


def slot_nodes(e):
    for n in e.walk():
        if isinstance(n, Slot):
            yield n


def stmt_defs_uses(st):
    """Return (def_slot_node or None, list of used Slot nodes)."""
    uses = []
    d = None
    if isinstance(st, Assign):
        if isinstance(st.lhs, Slot) and getattr(st, 'objassign', False):
            uses.append(st.lhs)
        elif isinstance(st.lhs, Slot):
            d = st.lhs
            if st.op != '=':
                uses.append(st.lhs)
        else:
            uses.extend(slot_nodes(st.lhs))
        uses.extend(slot_nodes(st.rhs))
    else:
        for e in st.exprs():
            if e is not None:
                uses.extend(slot_nodes(e))
    return d, uses


def block_items(b):
    """Statements plus the terminator (as a pseudo statement)."""
    return list(b.stmts) + ([b.term] if b.term is not None else [])


def liveness(L):
    blocks = L.blocks
    use_b, def_b = {}, {}
    for s, b in blocks.items():
        u, d = set(), set()
        for st in block_items(b):
            dd, uu = stmt_defs_uses(st)
            for x in uu:
                if x.n not in d:
                    u.add(x.n)
            if dd is not None:
                d.add(dd.n)
        use_b[s], def_b[s] = u, d
    live_in = {s: set() for s in blocks}
    live_out = {s: set() for s in blocks}
    changed = True
    order = list(reversed(L.order))
    while changed:
        changed = False
        for s in order:
            b = blocks[s]
            out = set()
            for t in b.succs:
                if t in live_in:
                    out |= live_in[t]
            inn = use_b[s] | (out - def_b[s])
            if out != live_out[s] or inn != live_in[s]:
                live_out[s], live_in[s] = out, inn
                changed = True
    L.live_in, L.live_out = live_in, live_out


def count_uses(st, n):
    _, uu = stmt_defs_uses(st)
    return sum(1 for x in uu if x.n == n)


def live_after(items, j, n, live_out):
    """Is slot n read after item j (before being redefined)?"""
    for st in items[j + 1:]:
        d, uu = stmt_defs_uses(st)
        if any(x.n == n for x in uu):
            return True
        if d is not None and d.n == n:
            return False
    return n in live_out


def substitute(st, n, rhs):
    done = [False]

    def fn(e):
        if isinstance(e, Slot) and e.n == n and not done[0]:
            done[0] = True
            return rhs
        if isinstance(e, Addr) and isinstance(e.lv, Slot) and e.lv.n == n and not done[0]:
            done[0] = True
            return rhs
        return e

    def mapper(e):
        return map_expr(e, fn)

    if isinstance(st, Assign):
        if isinstance(st.lhs, Slot):
            if st.op != '=' and st.lhs.n == n:
                return False
            st.rhs = mapper(st.rhs)
        else:
            st.lhs = mapper(st.lhs)
            if not done[0]:
                st.rhs = mapper(st.rhs)
    else:
        st.map_exprs(mapper)
    return done[0]


def is_inlinable_def(st, L):
    if not isinstance(st, Assign) or st.op != '=' or not isinstance(st.lhs, Slot) or getattr(st, 'objassign', False):
        return False
    n = st.lhs.n
    if n <= 0 and n not in getattr(L, 'temps', {}):
        return False  # parameters/this
    if isinstance(st.rhs, (ListBuf, Unknown)):
        return False
    return True


def inline_temps(L):
    liveness(L)
    changed_any = True
    while changed_any:
        changed_any = False
        for s, b in L.blocks.items():
            items = block_items(b)
            j = len(items) - 1
            while j >= 1:
                prev = items[j - 1]
                cur = items[j]
                if is_inlinable_def(prev, L):
                    n = prev.lhs.n
                    if count_uses(cur, n) == 1 and not live_after(items, j, n, L.live_out[s]) \
                            and not uses_in_lhs_target(cur, n) and type_ok_inline(prev, cur, L):
                        if substitute(cur, n, prev.rhs):
                            del items[j - 1]
                            changed_any = True
                            j -= 1
                            continue
                j -= 1
            b.stmts = items[:-1] if b.term is not None else items
        # dead store elimination
        for s, b in L.blocks.items():
            items = block_items(b)
            keep = []
            for idx, st in enumerate(items):
                if isinstance(st, Assign) and isinstance(st.lhs, Slot) and st.op == '=' and                         not getattr(st, 'objassign', False) and \
                        not live_after(items, idx, st.lhs.n, L.live_out[s]):
                    if not is_pure_read(st.rhs):
                        keep.append(ExprStmt(st.rhs))
                    changed_any = True

                    continue
                keep.append(st)
            b.stmts = keep[:-1] if b.term is not None else keep
        if changed_any:
            liveness(L)


def uses_in_lhs_target(st, n):
    # don't substitute into the lvalue position "x = ..." where x itself is the slot (handled by stmt_defs_uses)
    return False


def type_ok_inline(prev, cur, L):
    """Avoid inlining a value-object construction into a position that needs an lvalue."""
    rhs = prev.rhs
    if isinstance(cur, Assign) and not isinstance(cur.lhs, Slot):
        # substituting into the target of a field/global assignment: only if the slot is used in rhs
        pass
    # Do not inline into positions passed as &out/&inout or as non-const method object
    return not used_as_mutable(cur, prev.lhs.n, L)


def slot_is_handle(L, n):
    from modinfo import VALUE_TYPES
    ot = L.slot_objtype.get(n)
    if ot is not None:
        return ot.name not in VALUE_TYPES
    t = L.temps.get(n)
    if t is not None:
        return t.endswith('@')
    return False


def used_as_mutable(st, n, L):
    """True if slot n appears in st as the object of a non-const method or a non-&in reference argument."""
    if slot_is_handle(L, n):
        return False
    found = [False]

    def visit(e):
        if isinstance(e, Call) and e.func is not None:
            f = e.func
            if e.obj is not None and is_slot(e.obj, n) and not f.readonly and not str(f.name).startswith('get_'):
                found[0] = True
            for i, a in enumerate(e.args):
                if is_slot(a, n) and isinstance(a, Addr) and i < len(f.params):
                    fl = f.inout[i] if i < len(f.inout) else 0
                    if f.params[i].ref and (fl & 3) in (2, 3) or (f.params[i].ref and fl == 0 and not f.params[i].readonly):
                        found[0] = True
        if isinstance(e, Index) and is_slot(e.obj, n):
            pass
        if isinstance(e, Un) and e.op in ('++', '--') and is_slot(e.a, n):
            found[0] = True
        for c in e.children():
            visit(c)

    for e in st.exprs():
        if e is not None:
            visit(e)
    if isinstance(st, Assign) and st.op != '=' and is_slot(st.lhs, n):
        found[0] = True
    if isinstance(st, Assign) and not isinstance(st.lhs, Slot):
        # e.g. v.field = x  -> v must stay a variable
        for x in slot_nodes(st.lhs):
            if x.n == n and isinstance(st.lhs, Field):
                found[0] = True
    return found[0]


def is_slot(e, n):
    if isinstance(e, Addr):
        e = e.lv
    return isinstance(e, Slot) and e.n == n


def merge_short_circuits(L):
    """Fold chains of conditional jumps produced by && and || into single conditions."""
    from lift import term_targets
    changed = True
    while changed:
        changed = False
        for s in list(L.order):
            if s not in L.blocks:
                continue
            a = L.blocks[s]
            t = a.term
            if not isinstance(t, CondJump):
                continue
            for which in ('f', 't'):
                bs = getattr(t, which)
                if bs == s or bs not in L.blocks:
                    continue
                b = L.blocks[bs]
                if b.stmts or not isinstance(b.term, CondJump) or len(b.preds) != 1 or b.preds[0] != s:
                    continue
                u = b.term
                other = t.t if which == 'f' else t.f
                c1 = t.c
                if which == 'f':
                    # A: if c1 goto X else B ; B: if c2 goto ? else ?
                    if u.t == other:      # c1 || c2 -> X else u.f
                        nc, nt, nf = Bin('||', c1, u.c), other, u.f
                    elif u.f == other:    # c1 || !c2 -> X else u.t
                        nc, nt, nf = Bin('||', c1, negate(u.c)), other, u.t
                    else:
                        continue
                else:
                    # A: if c1 goto B else Y
                    if u.f == other:      # c1 && c2 -> u.t else Y
                        nc, nt, nf = Bin('&&', c1, u.c), u.t, other
                    elif u.t == other:    # c1 && !c2 -> u.f else Y
                        nc, nt, nf = Bin('&&', c1, negate(u.c)), u.f, other
                    else:
                        continue
                a.term = CondJump(nc, nt, nf)
                del L.blocks[bs]
                L.order.remove(bs)
                changed = True
                break
        # rebuild edges
        for b in L.blocks.values():
            b.succs = term_targets(b.term)
            b.preds = []
        for b in L.blocks.values():
            for x in b.succs:
                if x in L.blocks:
                    L.blocks[x].preds.append(b.start)
