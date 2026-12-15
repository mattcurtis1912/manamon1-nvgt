import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from modinfo import ModInfo
from lift import FuncLifter
from ir import *

def dump(mod, f):
    L = FuncLifter(mod, f).lift()
    print('//', f.decl())
    for s in L.order:
        b = L.blocks[s]
        print('B%d: preds=%s' % (b.start, b.preds))
        for st in b.stmts:
            print('    ', st.render())
        t = b.term
        if isinstance(t, Goto): print('     goto B%d' % t.t)
        elif isinstance(t, CondJump): print('     if (%s) goto B%d else B%d' % (t.c.render(), t.t, t.f))
        elif isinstance(t, SwitchJump): print('     switch (%s) %s' % (t.e.render(), t.cases))
        elif isinstance(t, RetTerm): print('     return %s' % (t.e.render() if t.e is not None else ''))
        for w in b.warn: print('     !!', w)
    for w in L.warnings: print('!!', w)

if __name__ == '__main__':
    mod = ModInfo(sys.argv[1])
    names = sys.argv[2:]
    for f in mod.r.functions:
        if f.bytecode is not None and (f.name in names or f.decl() in names):
            dump(mod, f)
