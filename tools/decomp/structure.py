"""Control-flow structuring: turn the CFG of a lifted function into nested if/while/switch."""
from ir import *  # noqa: F401,F403

EXIT = 'EXIT'


class SIf:
    def __init__(self, c, then, els):
        self.c, self.then, self.els = c, then, els


class SLoop:
    def __init__(self, c, body, kind='while'):
        self.c, self.body, self.kind = c, body, kind   # kind: while / dowhile


class SSwitch:
    def __init__(self, e, cases):
        self.e, self.cases = e, cases   # list of (list of values or None for default, body)


class SBreak:
    pass


class SContinue:
    pass


class SGoto:
    def __init__(self, t):
        self.t = t


def dominators(nodes, entry, succs):
    """Cooper-Harvey-Kennedy. Returns idom dict (entry -> entry)."""
    order = []
    seen = set()
    stack = [(entry, iter(succs(entry)))]
    seen.add(entry)
    while stack:
        n, it = stack[-1]
        adv = False
        for m in it:
            if m not in seen and m in nodes:
                seen.add(m)
                stack.append((m, iter(succs(m))))
                adv = True
                break
        if not adv:
            order.append(n)
            stack.pop()
    po = {n: i for i, n in enumerate(order)}
    preds = {n: [] for n in order}
    for n in order:
        for m in succs(n):
            if m in preds:
                preds[m].append(n)
    idom = {entry: entry}
    rpo = list(reversed(order))
    changed = True
    while changed:
        changed = False
        for n in rpo:
            if n == entry:
                continue
            new = None
            for p in preds[n]:
                if p in idom:
                    if new is None:
                        new = p
                    else:
                        a, b = p, new
                        while a != b:
                            while po[a] < po[b]:
                                a = idom[a]
                            while po[b] < po[a]:
                                b = idom[b]
                        new = a
            if new is not None and idom.get(n) != new:
                idom[n] = new
                changed = True
    return idom


def dominates(idom, a, b):
    while True:
        if a == b:
            return True
        nb = idom.get(b)
        if nb is None or nb == b:
            return False
        b = nb


def ipdoms(nodes, succ_fn, dead=None):
    """Immediate post dominators within `nodes`; edges leaving go to EXIT.
    Nodes for which dead(n) is true (returns inside loops) do not reach EXIT."""
    rev = {n: [] for n in nodes}
    rev[EXIT] = []
    for n in nodes:
        ss = succ_fn(n)
        if not ss:
            if dead is None or not dead(n):
                rev[EXIT].append(n)
        for m in ss:
            if m == EXIT:
                rev[EXIT].append(n)
            else:
                rev[m].append(n)
    allnodes = set(nodes) | {EXIT}
    idom = dominators(allnodes, EXIT, lambda n: rev.get(n, []))
    return idom


class Structurer:
    def __init__(self, L):
        self.L = L
        self.blocks = L.blocks
        self.entry = L.order[0]
        self.emitted = {}
        self.problems = []

    def succs(self, n):
        return self.blocks[n].succs if n in self.blocks else []

    def run(self):
        blocks = self.blocks
        reach = set()
        stack = [self.entry]
        while stack:
            n = stack.pop()
            if n in reach or n not in blocks:
                continue
            reach.add(n)
            stack.extend(blocks[n].succs)
        self.reach = reach
        self.idom = dominators(reach, self.entry, self.succs)
        # natural loops
        self.loops = {}
        for n in reach:
            for h in blocks[n].succs:
                if h in reach and dominates(self.idom, h, n):
                    body = self.loops.setdefault(h, {h})
                    st = [n]
                    while st:
                        x = st.pop()
                        if x in body:
                            continue
                        body.add(x)
                        for p in blocks[x].preds:
                            if p in reach:
                                st.append(p)
        self.term_cache = {}
        self.follow = {h: self.choose_follow(h) for h in self.loops}
        # reverse postorder index
        order, seen = [], set()
        st = [(self.entry, iter(self.succs(self.entry)))]
        seen.add(self.entry)
        while st:
            n, it = st[-1]
            for m in it:
                if m not in seen and m in reach:
                    seen.add(m)
                    st.append((m, iter(self.succs(m))))
                    break
            else:
                order.append(n)
                st.pop()
        self.rpo = {n: i for i, n in enumerate(reversed(order))}
        top_ip = ipdoms(reach, lambda n: [m for m in self.succs(n) if m in reach])
        self.top_ip = top_ip
        self.term_cache = {}
        ctx = {'header': None, 'follow': None, 'nodes': reach, 'ipdom': top_ip, 'sw': None}
        return self.region(self.entry, None, ctx)

    def reach_in(self, start, ctx):
        seen = set()
        st = [start]
        stopset = {ctx.get('header'), ctx.get('follow'), ctx.get('sw')}
        while st:
            n = st.pop()
            if n in seen or n in stopset or n not in ctx['nodes']:
                continue
            seen.add(n)
            st.extend(self.succs(n))
        return seen

    def switch_join(self, t, ctx):
        tg = [x for _, x in t.cases if not self.is_terminal(x)]
        if not tg:
            return None
        common = None
        for x in set(tg):
            r = self.reach_in(x, ctx)
            common = r if common is None else (common & r)
        if not common:
            return None
        return min(common, key=lambda n: self.rpo.get(n, 1 << 30))

    def find_join(self, t, f, ctx):
        a = self.reach_in(t, ctx)
        b = self.reach_in(f, ctx)
        common = a & b
        if not common:
            return None
        return min(common, key=lambda n: self.rpo.get(n, 1 << 30))

    def exit_region(self, b, ctx):
        """Code outside the loop that runs and then leaves the loop (break) - e.g. a menu choice
        that does some work before the code after the loop. Emitted inline followed by break."""
        follow = ctx.get('follow')
        if follow is None or ctx.get('sw') is not None:
            return None
        nodes = set()
        st = [b]
        while st:
            n = st.pop()
            if n in nodes or n == follow:
                continue
            if n in ctx['nodes'] or n not in self.reach:
                return None          # re-enters the loop: not a simple exit
            if n == ctx.get('header'):
                return None
            nodes.add(n)
            if len(nodes) > 400:
                return None
            st.extend(self.succs(n))
        if not nodes:
            return None
        # must not jump to enclosing loops' headers/follows (cannot express from here)
        parent = ctx.get('parent')
        while parent is not None:
            if parent.get('header') in nodes:
                return None
            parent = parent.get('parent')

        def sf(n):
            return [m if m in nodes else EXIT for m in self.succs(n)]
        ip = ipdoms(nodes, sf)
        sctx = {'header': None, 'follow': None, 'nodes': nodes, 'ipdom': ip, 'sw': None, 'parent': ctx}
        body = self.region(b, follow, sctx)
        if body and is_jump(body[-1]):
            return body
        return body + [SBreak()]

    def exit_chain(self, b, ctx):
        """Straight-line blocks outside the region that lead to the loop follow/header."""
        stmts = []
        cur = b
        for _ in range(6):
            if ctx.get('follow') is not None and cur == ctx['follow']:
                return stmts + [SBreak()]
            if ctx.get('header') is not None and cur == ctx['header']:
                return stmts + [SContinue()]
            if ctx.get('sw') is not None and cur == ctx['sw']:
                return stmts + [SBreak()]
            if cur not in self.blocks or cur in ctx['nodes'] or cur in self.loops:
                return None
            blk = self.blocks[cur]
            if not isinstance(blk.term, Goto):
                return None
            stmts.extend(blk.stmts)
            cur = blk.term.t
        return None

    def terminal_nodes(self, b):
        seen = set()
        st = [b]
        while st:
            n = st.pop()
            if n in seen:
                continue
            seen.add(n)
            st.extend(m for m in self.succs(n) if m in self.reach)
        return seen

    def is_terminal(self, b):
        """True if every path from b ends in a return without cycles (small region)."""
        if b in self.term_cache:
            return self.term_cache[b]
        res = True
        nodes = self.terminal_nodes(b)
        if len(nodes) > 40 or any(n in self.loops for n in nodes):
            res = False
        else:
            for n in nodes:
                if not self.succs(n) and not isinstance(self.blocks[n].term, RetTerm):
                    res = False
        self.term_cache[b] = res
        return res

    def choose_follow(self, h):
        body = self.loops[h]
        exits = []
        for n in body:
            for m in self.blocks[n].succs:
                if m not in body and m in self.reach:
                    exits.append(m)
        if not exits:
            return None
        t = self.blocks[h].term
        if isinstance(t, CondJump):
            for m in (t.t, t.f):
                if m not in body:
                    return m
        nonterm = [m for m in exits if not self.is_terminal(m)]
        if nonterm:
            exits = nonterm
        # prefer the exit with most incoming edges, then the earliest
        best = max(set(exits), key=lambda m: (exits.count(m), -m))
        return best

    def loop_ctx(self, h, parent):
        body = self.loops[h]
        follow = self.follow[h]

        def sf(n):
            out = []
            for m in self.succs(n):
                if m == h:
                    out.append(EXIT)
                elif m not in body:
                    if m != follow and self.is_terminal(m):
                        continue
                    out.append(EXIT)
                else:
                    out.append(m)
            return out

        def dead(n):
            if isinstance(self.blocks[n].term, RetTerm):
                return True
            ss = self.succs(n)
            return bool(ss) and all(m not in body and m != follow and m != h and self.is_terminal(m) for m in ss)
        ip = ipdoms(body, sf, dead)
        return {'header': h, 'follow': follow, 'nodes': body, 'ipdom': ip, 'sw': None, 'parent': parent}

    def region(self, b, stop, ctx, entering=False):
        out = []
        guard = 0
        while True:
            guard += 1
            if guard > 100000:
                self.problems.append('runaway region')
                break
            if b is None or b == EXIT:
                break
            if b == stop and not entering:
                break
            if ctx['sw'] is not None and b == ctx['sw'] and not entering:
                out.append(SBreak())
                break
            if ctx['header'] is not None and b == ctx['header'] and not entering:
                out.append(SContinue())
                break
            if ctx['follow'] is not None and b == ctx['follow'] and not entering:
                out.append(SBreak())
                break
            if b not in ctx['nodes']:
                chain = self.exit_chain(b, ctx)
                if chain is not None:
                    out.extend(chain)
                    break
                sub = self.exit_region(b, ctx)
                if sub is not None:
                    out.extend(sub)
                    break
                if self.is_terminal(b):
                    tctx = {'header': None, 'follow': None, 'nodes': self.terminal_nodes(b),
                            'ipdom': self.top_ip, 'sw': None}
                    out.extend(self.region(b, None, tctx))
                    break
                self.problems.append('goto B%s' % b)
                out.append(SGoto(b))
                break
            if b in self.loops and not (ctx['header'] == b and entering):
                loop, nxt = self.emit_loop(b, ctx)
                out.append(loop)
                b = nxt
                entering = False
                continue
            entering = False
            self.emitted[b] = self.emitted.get(b, 0) + 1
            if self.emitted[b] > 1 and not self.is_terminal(b):
                self.problems.append('duplicated B%s' % b)
                if self.emitted[b] > 20:
                    out.append(SGoto(b))
                    break
            blk = self.blocks[b]
            out.extend(blk.stmts)
            t = blk.term
            if isinstance(t, RetTerm):
                out.append(Return(t.e, t.handle))
                break
            if isinstance(t, Goto):
                b = t.t
                continue
            if isinstance(t, CondJump):
                j = ctx['ipdom'].get(b)
                if j is None or j == EXIT:
                    j = self.find_join(t.t, t.f, ctx) or j
                jj = stop if (j is None or j == EXIT) else j
                then = self.region(t.t, jj, ctx)
                els = self.region(t.f, jj, ctx)
                out.append(SIf(t.c, then, els))
                if j is None or j == EXIT:
                    break
                b = j
                continue
            if isinstance(t, SwitchJump):
                j = ctx['ipdom'].get(b)
                if j is None or j == EXIT:
                    j = self.switch_join(t, ctx) or j
                swctx = dict(ctx)
                swctx['sw'] = j if j != EXIT else None
                groups = {}
                for v, tg in t.cases:
                    groups.setdefault(tg, []).append(v)
                targets = sorted(groups)
                cases = []
                for k, tg in enumerate(targets):
                    if tg == j:
                        cases.append((groups[tg], [SBreak()]))
                        continue
                    nxt = None
                    for tg2 in targets[k + 1:]:
                        if tg2 != j:
                            nxt = tg2
                            break
                    body = self.region(tg, nxt, swctx)
                    cases.append((groups[tg], body))
                out.append(SSwitch(t.e, cases))
                if j is None or j == EXIT:
                    break
                b = j
                continue
            self.problems.append('unknown terminator at B%s' % b)
            break
        return out

    def emit_loop(self, h, ctx):
        lctx = self.loop_ctx(h, ctx)
        follow = lctx['follow']
        blk = self.blocks[h]
        t = blk.term
        body_nodes = lctx['nodes']
        if not blk.stmts and isinstance(t, CondJump) and ((t.t in body_nodes) != (t.f in body_nodes)):
            inside = t.t if t.t in body_nodes else t.f
            c = t.c if t.t in body_nodes else negate(t.c)
            self.emitted[h] = self.emitted.get(h, 0) + 1
            body = self.region(inside, h, lctx)
            return SLoop(c, body), follow
        body = self.region(h, None, lctx, entering=True)
        return SLoop(None, body), follow


# ---------------- cleanup of structured tree ----------------

def is_jump(n):
    return isinstance(n, (SBreak, SContinue, Return, SGoto))


def simplify(nodes, in_loop_tail=False):
    out = []
    for n in nodes:
        if isinstance(n, SIf):
            n.then = simplify(n.then)
            n.els = simplify(n.els)
            if not n.then and n.els:
                n.c, n.then, n.els = negate(n.c), n.els, []
            if not n.then and not n.els:
                if n.c.is_impure():
                    out.append(ExprStmt(n.c))
                continue
            # if (c) { ...; jump } else { rest }  ->  if (c) {...; jump} rest
            if n.then and n.els and is_jump(n.then[-1]):
                els = n.els
                n.els = []
                out.append(n)
                out.extend(els)
                continue
            out.append(n)
        elif isinstance(n, SLoop):
            n.body = simplify(n.body)
            while n.body and isinstance(n.body[-1], SContinue):
                n.body.pop()
            # while(true) { if (c) break; ... } -> while(!c) { ... }
            if n.c is None and n.body and isinstance(n.body[0], SIf) and not n.body[0].els and \
                    len(n.body[0].then) == 1 and isinstance(n.body[0].then[0], SBreak):
                n.c = negate(n.body[0].c)
                n.body = n.body[1:]
            # while(true) { ...; if (c) continue; break; } -> do { ... } while (c)
            if n.c is None and len(n.body) >= 2 and isinstance(n.body[-1], SBreak) and isinstance(n.body[-2], SIf) \
                    and not n.body[-2].els and len(n.body[-2].then) == 1 and isinstance(n.body[-2].then[0], SContinue) \
                    and not contains_continue(n.body[:-2]):
                n.kind = 'dowhile'
                n.c = n.body[-2].c
                n.body = n.body[:-2]
            out.append(n)
        elif isinstance(n, SSwitch):
            n.cases = [(v, simplify(b)) for v, b in n.cases]
            out.append(n)
        else:
            out.append(n)
    # drop code after an unconditional jump
    res = []
    for n in out:
        res.append(n)
        if is_jump(n):
            break
    return res


def contains_continue(nodes):
    for n in nodes:
        if isinstance(n, SContinue):
            return True
        if isinstance(n, SIf):
            if contains_continue(n.then) or contains_continue(n.els):
                return True
        if isinstance(n, SSwitch):
            for _, b in n.cases:
                if contains_continue(b):
                    return True
    return False


# ---------------- rendering ----------------

def render(nodes, ind=1, out=None, switch_fix=None):
    if out is None:
        out = []
    pad = '\t' * ind
    for n in nodes:
        if isinstance(n, SIf):
            render_if(n, ind, out, switch_fix)
        elif isinstance(n, SLoop):
            if n.kind == 'dowhile':
                out.append(pad + 'do')
                out.append(pad + '{')
                render(n.body, ind + 1, out, switch_fix)
                out.append(pad + '} while (%s);' % n.c.render())
            else:
                out.append(pad + 'while (%s)' % (n.c.render() if n.c is not None else 'true'))
                out.append(pad + '{')
                render(n.body, ind + 1, out, switch_fix)
                out.append(pad + '}')
        elif isinstance(n, SSwitch):
            e, base = switch_expr(n.e)
            out.append(pad + 'switch (%s)' % e)
            out.append(pad + '{')
            for vals, body in n.cases:
                for v in vals:
                    out.append(pad + '\tcase %d:' % (v + base))
                render(body, ind + 2, out, switch_fix)
            out.append(pad + '}')
        elif isinstance(n, SBreak):
            out.append(pad + 'break;')
        elif isinstance(n, SContinue):
            out.append(pad + 'continue;')
        elif isinstance(n, SGoto):
            out.append(pad + '/* goto B%s */' % n.t)
        elif isinstance(n, Stmt):
            out.append(pad + n.render())
        else:
            out.append(pad + '/* ?%r */' % n)
    return out


def switch_expr(e):
    if isinstance(e, Bin) and e.op == '-' and isinstance(e.b, RawConst):
        v = e.b.value
        if v >= 1 << 31:
            v -= 1 << 32
        return e.a.render(), v
    if isinstance(e, Bin) and e.op == '+' and isinstance(e.b, RawConst):
        v = e.b.value
        if v >= 1 << 31:
            v -= 1 << 32
        return e.a.render(), -v
    return e.render(), 0


def render_if(n, ind, out, switch_fix, prefix='if'):
    pad = '\t' * ind
    out.append(pad + '%s (%s)' % (prefix, n.c.render()))
    out.append(pad + '{')
    render(n.then, ind + 1, out, switch_fix)
    out.append(pad + '}')
    if n.els:
        if len(n.els) == 1 and isinstance(n.els[0], SIf):
            sub = []
            render_if(n.els[0], ind, sub, switch_fix, 'else if')
            out.extend(sub)
        else:
            out.append(pad + 'else')
            out.append(pad + '{')
            render(n.els, ind + 1, out, switch_fix)
            out.append(pad + '}')
