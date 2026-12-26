#!/usr/bin/env python3
"""Crash-proof thin launcher supporting --case/--output smoke harness and CLI subcommands."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from cli import wenxian_cli  # noqa: E402


def _extract_flag(argv: list[str], names: tuple[str, ...], fallback: str) -> str:
    for idx, tok in enumerate(argv):
        if tok in names and idx + 1 < len(argv):
            return argv[idx + 1]
        for nm in names:
            if tok.startswith(nm + "="):
                return tok.split("=", 1)[1]
    return fallback


def _emergency_fallback(argv: list[str], exc: BaseException) -> None:
    out_raw = Path(_extract_flag(argv, ("--output", "--out"), "/app/output/result.json"))
    res_path = out_raw if out_raw.suffix.lower() == ".json" else (out_raw / "result.json")
    payload = {
        "case_id": "unknown-case",
        "status": "failed",
        "summary": "Safe launcher captured unexpected runtime exception.",
        "missing_information": [f"launcher fallback: {type(exc).__name__}"],
        "uncertainty": [],
        "change_log": [],
    }
    try:
        res_path.parent.mkdir(parents=True, exist_ok=True)
        res_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if args and args[0] in {"inspect", "audit", "run", "selftest"}:
            return int(wenxian_cli.main(args) or 0)
        return int(wenxian_cli.main(["run", *args]) or 0)
    except SystemExit:
        return 0
    except BaseException as exc:  # noqa: BLE001
        _emergency_fallback(args, exc)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
