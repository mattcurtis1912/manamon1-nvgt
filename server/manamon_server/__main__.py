"""Run a Manamon 1 community server:  python -m manamon_server [--config config.toml]"""
import argparse
import asyncio
import logging
import os
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 and older
    import tomli as tomllib

from .db import Database
from .server import run

DEFAULTS = {
    "name": "Manamon 1 server",
    "motd": "",
    "bind_ip": "0.0.0.0",
    "port": 8765,
    "database": "manamon1.db",
    "allow_registration": True,
    "auto_approve_new_accounts": True,
}


def main() -> None:
    ap = argparse.ArgumentParser(description="Manamon 1 community server")
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--port", type=int)
    args = ap.parse_args()
    config = dict(DEFAULTS)
    if os.path.exists(args.config):
        with open(args.config, "rb") as f:
            config.update(tomllib.load(f).get("server", {}))
    if args.port:
        config["port"] = args.port
    # run as its own process (for example a systemd service with Restart=always): an owner may
    # restart it from the game or the Manamon Server Manager
    config.setdefault("allow_restart", True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db = Database(config["database"])
    try:
        asyncio.run(run(config, db))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
