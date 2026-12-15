"""Decompile functions of the Manamon 1 bytecode to AngelScript source."""
import sys
import os
import re

sys.path.insert(0, os.path.dirname(__file__))
from modinfo import ModInfo, VALUE_TYPES  # noqa: E402
from lift import FuncLifter, RetSlot  # noqa: E402
from ir import *  # noqa: E402,F401,F403
from passes import inline_temps, block_items, merge_short_circuits  # noqa: E402
from typing_pass import run_typing  # noqa: E402
from structure import Structurer, simplify, render, SIf, SLoop, SSwitch  # noqa: E402

PARAM_FLAGS = {1: 'in', 2: 'out', 3: 'inout'}
# global functions that get m1_pump() at entry (loading work; keeps the window responsive)
PUMP_PREFIXES = ('initialize_', 'create_', 'load_', 'preload_', 'setup_', 'deserialize')


STORY_MARKERS = ('storyline_scroll(', 'battle_tamer(', 'play_scene(')
STORY_SCROLL_RE = re.compile(r'storyline_scroll\("((?:[^"\\]|\\.)*)"')
STORY_TAMER_RE = re.compile(r'battle_tamer\([^,]*,\s*"([^"]*)"')


def story_checkpoint_call(fname, body):
    """Story event functions (void f(interact@)) that show a scene or start a story battle get a
    checkpoint call first, so the moment can be replayed later (see src/m1_story.as)."""
    if not any(m in body for m in STORY_MARKERS):
        return None
    label = ''
    m = STORY_SCROLL_RE.search(body)
    if m:
        label = m.group(1).split('[/]')[0].strip()
        if len(label) > 100:
            label = label[:100].rsplit(' ', 1)[0] + '...'
    else:
        m = STORY_TAMER_RE.search(body)
        if m:
            label = 'Battle with ' + m.group(1)
    return 'm1_story_checkpoint(p0, "%s", "%s");' % (fname, label)


def walk_tree(nodes):
    for n in nodes:
        if isinstance(n, SIf):
            yield n.c
            yield from walk_tree(n.then)
            yield from walk_tree(n.els)
        elif isinstance(n, SLoop):
            if n.c is not None:
                yield n.c
            yield from walk_tree(n.body)
        elif isinstance(n, SSwitch):
            yield n.e
            for _, b in n.cases:
                yield from walk_tree(b)
        elif isinstance(n, Stmt):
            for e in n.exprs():
                if e is not None:
                    yield e


def simplify_tree_exprs(nodes):
    for n in nodes:
        if isinstance(n, SIf):
            n.c = simplify_expr(n.c)
            simplify_tree_exprs(n.then)
            simplify_tree_exprs(n.els)
        elif isinstance(n, SLoop):
            if n.c is not None:
                n.c = simplify_expr(n.c)
            simplify_tree_exprs(n.body)
        elif isinstance(n, SSwitch):
            n.e = simplify_expr(n.e)
            for _, b in n.cases:
                simplify_tree_exprs(b)
        elif isinstance(n, Stmt):
            n.map_exprs(lambda e: simplify_expr(e) if e is not None else e)
    nodes[:] = [n for n in nodes if not (isinstance(n, ExprStmt) and is_pure_read(n.e))]


def default_value(mod, dt):
    if mod.is_obj(dt):
        if mod.is_value_obj(dt) and dt.obj.name == 'string':
            return '""'
        if mod.is_value_obj(dt):
            return mod.objtype_name(dt.obj) + '()'
        return 'null'
    if dt.token == 'ttBool':
        return 'false'
    if mod.is_enum(dt):
        return mod.objtype_name(dt.obj) + '(0)'
    return '0'


def class_method_names(mod, cname):
    names = set()
    c = mod.classes.get(cname)
    while c is not None:
        for f in c.methods:
            if f is not None:
                names.add(str(f.name))
        c = mod.classes.get(c.derived.name) if c.derived is not None else None
    return names


def fix_semantics(mod, f, tree):
    meth = class_method_names(mod, f.objtype.name) if f.objtype is not None else set()

    def fix_expr(e):
        for n in e.walk():
            if isinstance(n, Call) and n.obj is None and n.func is not None and n.func.objtype is None                     and str(n.name) in meth and not n.ns:
                n.global_prefix = True
        return e

    def nonhandle_obj(lhs):
        dt = getattr(lhs, 'typ', None)
        if isinstance(lhs, (Field, Glob)) and dt is not None and hasattr(dt, 'handle'):
            return mod.is_obj(dt) and not dt.handle
        return False

    for st in iter_stmts(tree):
        for e in st.exprs():
            if e is not None:
                fix_expr(e)
        if isinstance(st, Assign) and st.handle and nonhandle_obj(st.lhs):
            st.handle = False
    for e in walk_tree(tree):
        fix_expr(e)


def iter_stmts(nodes):
    for n in nodes:
        if isinstance(n, SIf):
            yield from iter_stmts(n.then)
            yield from iter_stmts(n.els)
        elif isinstance(n, SLoop):
            yield from iter_stmts(n.body)
        elif isinstance(n, SSwitch):
            for _, b in n.cases:
                yield from iter_stmts(b)
        elif isinstance(n, Stmt):
            yield n


def param_decl(mod, f, i, name=None):
    dt = f.params[i]
    s = mod.type_name(dt)
    fl = f.inout[i] if i < len(f.inout) else 0
    if dt.ref:
        s += PARAM_FLAGS.get(fl & 3, '')
    if name:
        s += ' ' + name
    if i < len(f.defaults) and f.defaults[i] is not None:
        s += ' = ' + f.defaults[i]
    return s


def signature(mod, f, name=None, param_names=None, with_owner=False):
    rt = mod.type_name(f.ret) if f.ret is not None else 'void'
    ps = []
    for i in range(len(f.params)):
        ps.append(param_decl(mod, f, i, param_names[i] if param_names else None))
    import ir
    nm = name or (ir.rn(str(f.name)) if f.objtype is None else str(f.name))
    s = '%s %s(%s)' % (rt, nm, ', '.join(ps))
    if f.readonly:
        s += ' const'
    return s


class FunctionDecompiler:
    def __init__(self, mod, f):
        self.mod = mod
        self.f = f

    def run(self):
        mod, f = self.mod, self.f
        L = FuncLifter(mod, f).lift()
        self.L = L
        run_typing(L)
        inline_temps(L)
        merge_short_circuits(L)
        T = run_typing(L)
        S = Structurer(L)
        tree = S.run()
        tree = simplify(tree)
        simplify_tree_exprs(tree)
        if f.ret is None or f.ret.token == 'ttVoid':
            while tree and isinstance(tree[-1], Return) and tree[-1].e is None:
                tree.pop()
        elif not (tree and isinstance(tree[-1], Return)):
            tree.append(Return(Lit(default_value(mod, f.ret)), mod.is_obj(f.ret) and not mod.is_value_obj(f.ret)))
        fix_semantics(mod, f, tree)
        self.tree = tree
        self.problems = list(S.problems) + list(L.warnings)
        for s in L.order:
            for w in L.blocks[s].warn:
                self.problems.append('B%d: %s' % (s, w))
        # names
        self.param_names = ['p%d' % i for i in range(len(f.params))]
        pslot = {s: self.param_names[i] for i, (s, dt) in enumerate(L.params)}
        webs = {}
        for e in walk_tree(tree):
            for n in e.walk():
                if isinstance(n, Slot):
                    webs.setdefault(n.web, []).append(n)
        byslot = {}
        for w in webs:
            byslot.setdefault(w[0], []).append(w)
        decls = []
        tcount = 0
        for slot in sorted(byslot):
            ws = sorted(byslot[slot], key=lambda w: str(w[1]))
            for k, w in enumerate(ws):
                if slot in pslot:
                    nm = pslot[slot]
                elif slot >= 100000:
                    tcount += 1
                    nm = 't%d' % tcount
                else:
                    nm = 'v%d' % slot if len(ws) == 1 else 'v%d_%d' % (slot, k)
                for n in webs[w]:
                    n.name = nm
                if slot not in pslot:
                    typ = T.webtype.get(w) or T.fixed_type(slot)
                    if typ is None:
                        typ = 'int'
                        self.problems.append('untyped %s' % nm)
                    decls.append((typ, nm))
        self.decls = decls
        return self

    def text(self, name=None, indent=0):
        mod, f = self.mod, self.f
        pad = '\t' * indent
        lines = []
        for p in self.problems:
            lines.append(pad + '// DECOMP: ' + p)
        lines.append(pad + signature(mod, f, name, self.param_names))
        lines.append(pad + '{')
        import os as _os
        if _os.environ.get('M1_TRACE') and name is None or (_os.environ.get('M1_TRACE') and not str(name).startswith('~')):
            owner = (f.objtype.name + '::') if f.objtype is not None else ''
            lines.append(pad + '	m1_trace("%s%s");' % (owner, f.name))
        elif f.objtype is None and str(f.name).startswith(PUMP_PREFIXES):
            lines.append(pad + '	m1_pump();')
        for typ, nm in self.decls:
            init = ''
            lines.append(pad + '\t%s %s;' % (typ, nm))
        body = render(self.tree, indent + 1)
        sig = signature(mod, f, name, self.param_names)
        if f.objtype is None and sig.startswith('void ') and sig.endswith('(interact@ p0)'):
            cp = story_checkpoint_call(str(f.name), '\n'.join(body))
            if cp:
                lines.append(pad + '\t' + cp)
        lines.extend(body)
        lines.append(pad + '}')
        return '\n'.join(lines)


if __name__ == '__main__':
    mod = ModInfo(sys.argv[1])
    names = sys.argv[2:]
    for f in mod.r.functions:
        if f.bytecode is not None and (str(f.name) in names or f.decl() in names):
            print(FunctionDecompiler(mod, f).run().text())
            print()
