"""Render the dev realm with the secrets of deploy/compose/dev/.env into import/."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import realm  # noqa: E402


def read_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return values


def main() -> int:
    env = read_env(HERE.parent / ".env")
    out = HERE / "import"
    out.mkdir(exist_ok=True)
    data = realm.build(env["DATA_DEV_USER_PASSWORD"], env["DATA_DEV_CLIENT_SECRET"])
    target = out / f"{realm.REALM}-realm.json"
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    target.chmod(0o644)
    print(f"rendered {target.relative_to(HERE.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
