"""Packages server/ into deploy/manamon1-server.tar.gz for setup_manamon_server.sh."""
import os
import tarfile
from pathlib import Path

here = Path(__file__).resolve().parent
src = here.parent / "server"
out = here / "manamon1-server.tar.gz"
skip_dirs = {".venv", "__pycache__"}
skip_files = {"config.toml", "run_server.bat"}

with tarfile.open(out, "w:gz") as t:
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for f in files:
            if f.endswith((".db", ".pyc")) or f in skip_files:
                continue
            p = Path(root) / f
            t.add(p, arcname=p.relative_to(src).as_posix())

with tarfile.open(out) as t:
    print("\n".join(t.getnames()))
print("written", out)
