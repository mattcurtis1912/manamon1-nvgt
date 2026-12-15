import subprocess, re, json, sys, os
here = os.path.dirname(os.path.abspath(__file__))
proj = os.path.abspath(os.path.join(here, '..', '..'))
rp = os.path.join(here, 'renames.json')
for it in range(int(sys.argv[1]) if len(sys.argv) > 1 else 10):
    subprocess.run([sys.executable, os.path.join(here, 'emit_module.py'), os.path.join(proj, 'recovered', 'manamon1_bytecode.bin'),
                    os.path.join(proj, 'src', 'manamon1_decompiled.as')], check=True)
    subprocess.run([sys.executable, os.path.join(here, 'gen_story_events.py')], check=True)
    p = subprocess.run(['C:/nvgt/nvgt.exe', '-c', 'manamon1.nvgt'], cwd=os.path.join(proj, 'src'), capture_output=True, text=True, errors='replace')
    out = p.stdout + p.stderr
    open(os.path.join(proj, 'work', 'compile_last.txt'), 'w', encoding='utf-8').write(out)
    if out.replace(chr(13), '').rstrip().endswith('saved to'):
        print('iteration', it, 'NVGT reported success without output (probable compiler crash)')
        break
    m = re.search(r"Name conflict\. '(\w+)' is", out)
    if not m:
        print('iteration', it, 'exit', p.returncode)
        print(out[:3000])
        break
    r = json.load(open(rp))
    r[m.group(1)] = m.group(1) + '_m1'
    json.dump(r, open(rp, 'w'), indent=1)
    print('renamed', m.group(1))
