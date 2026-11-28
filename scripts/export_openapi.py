# -*- coding: utf-8 -*-
"""Export the FastAPI OpenAPI contract to a checked-in JSON file.

Run from the repository root:

    .\\scripts\\python.ps1 scripts\\export_openapi.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.app import app  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default=os.path.join(ROOT, "frontend", "contracts", "openapi.json"),
    )
    args = parser.parse_args()

    spec = app.openapi()
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(spec, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    print(f"wrote {args.output}: {len(spec.get('paths', {}))} paths")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
