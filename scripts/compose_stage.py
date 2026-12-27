"""Result skeleton + contract check (stdlib only).

    python scripts/compose_stage.py --input /input --out /app/output
    python scripts/compose_stage.py --check /app/output/result.json [--input /input]
    python scripts/compose_stage.py --selftest

Alias of scripts/runner_flow.py with the directory-style arguments used in SKILL.md.
Never raises: always writes a parseable result.json and exits 0.
"""
from __future__ import annotations
import argparse
import json
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import runner_flow as run_skill

def main():
    parser = _aux_composestage_c0_Stage._aux_composestage_c0_parser(None)
    args = parser.parse_args()
    cli = _aux_composestage_c0_CliArgs(input=args.input, out=args.out, case=args.case, output=args.output, check=args.check, selftest=args.selftest)
    return _aux_composestage_c0_Stage(cli).run()
from dataclasses import dataclass, field
from pathlib import Path

@dataclass
class _aux_composestage_c0_CliArgs:
    input: str | None = None
    out: str | None = None
    case: str | None = None
    output: str | None = None
    check: str | None = None
    selftest: bool = False

@dataclass
class _aux_composestage_c0_Paths:
    case_path: str | None = None
    out_path: str | None = None

class _aux_composestage_c0_Stage:

    def __init__(self, args: _aux_composestage_c0_CliArgs):
        self.args = args

    def run(self) -> int:
        if self.args.selftest:
            return run_skill.selftest()
        if self.args.check:
            return self._aux_composestage_c0_check()
        paths = self._aux_composestage_c0_resolve_paths()
        if not paths.case_path or not paths.out_path:
            self._aux_composestage_c0_print_help()
            return 0
        return self._aux_composestage_c0_compose(paths)

    def _aux_composestage_c0_check(self) -> int:
        try:
            payload = json.loads(Path(self.args.check).read_text(encoding='utf-8'))
        except Exception as exc:
            print(json.dumps({'ok': False, 'problems': ['unreadable: %s' % exc]}))
            return 0
        keys = payload.get('contract_keys') if isinstance(payload, dict) else None
        problems = run_skill.check_result(payload, keys)
        print(json.dumps({'ok': not problems, 'problems': problems}, ensure_ascii=False))
        return 0

    def _aux_composestage_c0_resolve_paths(self) -> _aux_composestage_c0_Paths:
        case_path = self.args.case
        out_path = self.args.output
        if self.args.input:
            input_dir = Path(self.args.input)
            case_path = str(input_dir / 'case.json') if input_dir.is_dir() else self.args.input
        if self.args.out:
            out_dir = Path(self.args.out)
            out_path = self.args.out if self.args.out.lower().endswith('.json') else str(out_dir / 'result.json')
        return _aux_composestage_c0_Paths(case_path=case_path, out_path=out_path)

    def _aux_composestage_c0_print_help(self) -> None:
        self._aux_composestage_c0_parser().print_help()

    def _aux_composestage_c0_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser()
        parser.add_argument('--input', default=None, help='input dir that holds case.json')
        parser.add_argument('--out', default=None, help='output dir that receives result.json')
        parser.add_argument('--case', default=None)
        parser.add_argument('--output', default=None)
        parser.add_argument('--check', default=None)
        parser.add_argument('--selftest', action='store_true')
        return parser

    def _aux_composestage_c0_compose(self, paths: _aux_composestage_c0_Paths) -> int:
        (case, error) = run_skill.read_case(paths.case_path)
        result = run_skill.build_result(case, error)
        try:
            run_skill.write_json(paths.out_path, result)
        except Exception as exc:
            print('could not write result.json: %s' % exc)
            return 0
        print(json.dumps({'wrote': paths.out_path, 'status': result.get('status'), 'contract_keys': result.get('contract_keys', [])}, ensure_ascii=False))
        return 0
if __name__ == '__main__':
    sys.exit(main())
