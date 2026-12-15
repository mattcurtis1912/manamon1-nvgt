import sys, os, traceback, collections, time
sys.path.insert(0, os.path.dirname(__file__))
from modinfo import ModInfo
from decompile import FunctionDecompiler

mod = ModInfo(sys.argv[1])
out = open(sys.argv[2], 'w', encoding='utf-8')
probs = collections.Counter()
nfail = 0
nprob = 0
t0 = time.time()
for f in mod.r.functions:
    if f.bytecode is None:
        continue
    try:
        D = FunctionDecompiler(mod, f).run()
        txt = D.text()
        if D.problems:
            nprob += 1
            for p in D.problems:
                key = p.split(':')[-1].strip()
                key = ''.join(c if not c.isdigit() else '#' for c in key)[:60]
                probs[key] += 1
        out.write('// %s\n%s\n\n' % (f.decl(), txt))
    except Exception as e:
        nfail += 1
        probs['EXC ' + type(e).__name__ + ': ' + str(e)[:50]] += 1
        out.write('// %s\n// EXCEPTION %s\n\n' % (f.decl(), traceback.format_exc().replace('\n', '\n// ')))
print('time %.1fs  exceptions %d  functions with problems %d' % (time.time() - t0, nfail, nprob))
for k, v in probs.most_common(40):
    print('%6d  %s' % (v, k))
