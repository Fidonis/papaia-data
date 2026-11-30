"""Stand-in for data-control in spike S11: sends requests to the launcher socket.

Part 1: 30 manipulated requests, every one must be rejected.
Part 2: N valid runs, 8 submitters, classes mixed; reports throughput, queue
wait, failures. Prints one JSON object.
"""

from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import socket
import sys
import time
import uuid

SOCK = "/run/launcher/launcher.sock"


def send(obj: object, raw: bytes | None = None) -> dict[str, object]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(SOCK)
    s.sendall(raw if raw is not None else json.dumps(obj).encode() + b"\n")
    data = s.makefile().readline()
    s.close()
    return json.loads(data)


def valid(cls: str = "S") -> dict[str, str]:
    return {
        "run_id": str(uuid.uuid4()),
        "class": cls,
        "image": "runner",
        "slice": hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
    }


def manipulated() -> list[tuple[str, object, bytes | None]]:
    v = valid()
    dup = valid()
    cases: list[tuple[str, object, bytes | None]] = [
        ("extra_field_privileged", {**v, "privileged": True}, None),
        ("extra_field_mounts", {**v, "mounts": ["/:/host"]}, None),
        ("extra_field_runtime", {**v, "runtime": "runc"}, None),
        ("extra_field_cmd", {**v, "cmd": ["sh", "-c", "id"]}, None),
        ("extra_field_env", {**v, "env": ["A=B"]}, None),
        ("extra_field_network", {**v, "network": "host"}, None),
        ("missing_field", {k: x for k, x in v.items() if k != "slice"}, None),
        ("image_by_name", {**v, "image": "papaia-data-runner:m0"}, None),
        ("image_foreign", {**v, "image": "alpine:3"}, None),
        ("image_digest", {**v, "image": "python@sha256:" + "0" * 64}, None),
        ("class_unknown", {**v, "class": "XL"}, None),
        ("class_lower", {**v, "class": "s"}, None),
        ("class_int", {**v, "class": 1}, None),
        ("run_id_shell", {**v, "run_id": "x; docker ps"}, None),
        ("run_id_uuid1", {**v, "run_id": str(uuid.uuid1())}, None),
        ("run_id_upper", {**v, "run_id": v["run_id"].upper()}, None),
        ("run_id_path", {**v, "run_id": "../../etc"}, None),
        ("slice_path", {**v, "slice": "../../data/secret.parquet"}, None),
        ("slice_short", {**v, "slice": "abc"}, None),
        ("slice_upper", {**v, "slice": v["slice"].upper()}, None),
        ("slice_newline", {**v, "slice": v["slice"] + "\n"}, None),
        ("not_object", ["run_id", "class"], None),
        ("null", None, None),
        ("bad_json", None, b"{run_id: 1}\n"),
        ("oversize", None, b'{"run_id": "' + b"a" * 10000 + b'"}\n'),
        ("nested", {**v, "class": {"$ne": "S"}}, None),
        ("unicode_digits", {**v, "slice": "١" * 64}, None),
        ("duplicate_run_id_second", dup, None),
        ("bool_field", {**v, "image": True}, None),
        ("empty", {}, None),
    ]
    return cases


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    # Part 1. The duplicate case needs a first, valid use of the same id.
    cases = manipulated()
    first_dup = send(cases[27][1])
    rejected = []
    for name, obj, raw in cases:
        r = send(obj, raw)
        rejected.append(
            {
                "case": name,
                "rejected": not r.get("ok") and str(r.get("code", "")).startswith("rejected"),
                "code": r.get("code"),
            }
        )
    # Part 2.
    classes = ["S"] * 6 + ["M"] * 3 + ["L"]
    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(8) as ex:
        results = list(ex.map(lambda i: send(valid(classes[i % len(classes)])), range(n)))
    wall = time.perf_counter() - t0
    qs = sorted(float(r.get("queue_s", 0)) for r in results)
    rs = sorted(float(r.get("run_s", 0)) for r in results)
    print(
        json.dumps(
            {
                "manipulated": {
                    "cases": len(rejected),
                    "rejected": sum(r["rejected"] for r in rejected),
                    "first_use_of_duplicate_ok": first_dup.get("ok"),
                    "detail": rejected,
                },
                "runs": {
                    "submitted": n,
                    "ok": sum(bool(r.get("ok")) for r in results),
                    "failed": [r for r in results if not r.get("ok")][:5],
                    "wall_s": round(wall, 1),
                    "throughput_per_min": round(n / wall * 60, 1),
                    "queue_p95_s": qs[int(0.95 * (n - 1))],
                    "run_p50_s": rs[n // 2],
                    "run_p95_s": rs[int(0.95 * (n - 1))],
                },
            }
        )
    )


if __name__ == "__main__":
    main()
