#!/usr/bin/env python3
"""Playa Court Studio: import sign-ups, review and edit cards, place art, render and print.

    python tools/studio.py            use the Google Sheet (private/config.toml + private/secrets/)
    python tools/studio.py --local    use a local file, private/data/book.json (no Google needed)

Without --local, if the Google files aren't on this machine yet it says so and offers local mode.
On Windows, double-click tools/studio.bat instead: it sets Python up the first time.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from playacourt import store  # noqa: E402


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--local", action="store_true", help="work on private/data/book.json instead of the Google Sheet")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="don't open the browser")
    a = ap.parse_args()
    if not a.local:
        missing = [p for p in (store.CONFIG, store.SECRETS / "client_secret.json") if not p.exists()]
        if missing:
            print("The Google Sheet isn't set up on this machine. Missing:")
            for p in missing:
                print(f"  {p}")
            print("Copy them from the machine where the sheet already works (see tools/README.md, Setup),\n"
                  "or start with local data:  python tools/studio.py --local")
            return 2
    from playacourt.studio import server
    server.serve(local=a.local, port=a.port, open_browser=not a.no_browser)


if __name__ == "__main__":
    sys.exit(main() or 0)
