"""Single-run CLI entrypoint for GitHub Actions or Task Scheduler."""

from __future__ import annotations

import json

from app.engine import run_cycle


def main() -> None:
    result = run_cycle()
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
