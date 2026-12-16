"""Builds the release: a portable zip and a setup installer.

    python tools/make_release.py 1.0.0

Uses the compiled game (src/manamon1.zip from build_loop.py), the converted game data in game/
(sounds, rooms, data only), the Server Manager (manager/dist) and the server files. Nothing personal
is included: no saves, logs, settings, server lists with accounts, control keys or test files.
Output: release/<version>/Manamon1-NVGT-portable-v<version>.zip and
        release/<version>/Manamon1-NVGT-setup-v<version>.exe
"""
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAME = ROOT / "game"
ISCC = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe"
GAME_FOLDERS = ["sounds", "rooms", "data"]
GAME_FILES = ["m1sapi.dll"]
FORBIDDEN = (".log", ".db", "control_token", "servers.dat", "manager.json", "debug_tools.on", ".nvgt",
             ".pem", ".key", ".crt")


def main():
    version = sys.argv[1] if len(sys.argv) > 1 else "1.0.0"
    out = ROOT / "release" / version
    stage = out / "Manamon 1 NVGT"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    print("game program")
    with zipfile.ZipFile(ROOT / "src" / "manamon1.zip") as z:
        z.extractall(stage)
    print("game data")
    for name in GAME_FOLDERS:
        shutil.copytree(GAME / name, stage / name)
    for name in GAME_FILES:
        shutil.copy2(GAME / name, stage / name)
    shutil.copy2(ROOT / "release_files" / "README.txt", stage / "README.txt")
    shutil.copy2(ROOT / "release_files" / "default_servers.txt", stage / "default_servers.txt")

    print("server manager and VPS files")
    server = stage / "Server"
    (server / "VPS setup").mkdir(parents=True)
    shutil.copy2(ROOT / "manager" / "dist" / "Manamon Server Manager.exe", server / "Manamon Server Manager.exe")
    subprocess.run([sys.executable, str(ROOT / "deploy" / "make_server_package.py")], check=True, capture_output=True)
    shutil.copy2(ROOT / "deploy" / "manamon1-server.tar.gz", server / "VPS setup" / "manamon1-server.tar.gz")
    shutil.copy2(ROOT / "deploy" / "setup_manamon_server.sh", server / "VPS setup" / "setup_manamon_server.sh")
    shutil.copy2(ROOT / "deploy" / "setup_manamon_tls.sh", server / "VPS setup" / "setup_manamon_tls.sh")
    shutil.copy2(ROOT / "release_files" / "VPS_README.txt", server / "VPS setup" / "README.txt")

    print("checking for anything personal")
    problems = [p for p in stage.rglob("*") if p.is_file() and (p.name.endswith(FORBIDDEN) or p.name in FORBIDDEN)]
    with tarfile.open(server / "VPS setup" / "manamon1-server.tar.gz") as t:
        problems += [n for n in t.getnames() if n.endswith(FORBIDDEN) or n.endswith("config.toml")]
    if problems:
        raise SystemExit("Refusing to build, personal or test files found: " + ", ".join(map(str, problems)))

    print("portable zip")
    portable = out / f"Manamon1-NVGT-portable-v{version}.zip"
    (stage / "portable.txt").write_text("This copy is portable: saves are kept in the saves folder next to the game.\n")
    with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                z.write(p, Path("Manamon 1 NVGT") / p.relative_to(stage))
    (stage / "portable.txt").unlink()

    print("installer")
    subprocess.run([str(ISCC), "/Q", f"/DAppVersion={version}", f"/DSourceDir={stage}", f"/DOutputDir={out}",
                    str(ROOT / "release_files" / "installer.iss")], check=True)
    for f in sorted(out.iterdir()):
        if f.is_file():
            print(f"{f.name}: {f.stat().st_size / 1048576:.0f} MB")


if __name__ == "__main__":
    main()
