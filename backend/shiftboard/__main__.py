"""Launch an isolated, seeded loopback demo. No model or external service."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from workbench.config import Settings
from .api import create_app


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8755)
    parser.add_argument("--db", type=Path, help="Optional persistent CaseDesk demo database")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="casedesk-shift-") as tmp:
        path = args.db or Path(tmp) / "demo.sqlite3"
        settings = Settings(database_path=str(path), provider="demo", demo_seed=True)
        uvicorn.run(create_app(settings, temporary_demo=args.db is None), host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
