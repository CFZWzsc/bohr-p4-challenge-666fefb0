"""Skill runtime entry: contract-driven result.json skeleton + self check (stdlib only).

    python scripts/runner_flow.py --case /input/case.json --output /app/output/result.json
    python scripts/runner_flow.py --check /app/output/result.json
    python scripts/runner_flow.py --selftest

Behavior
- Reads the runtime case (`output_contract` may be a dict, a list of names/objects, or a JSON
  Schema with `properties` / `required`).
- Writes a result.json that already carries `case_id` and every `output_contract` key at the
  top level (values `null` until the agent fills them), plus honest status fields.
- Never raises: a missing or unreadable case still writes a structured `failed` result and
  exits 0, so the caller can keep going and report the failure.
"""
from __future__ import annotations
import argparse
import json
import os
import sys
OPTIONAL_KEYS = ('uncertainty', 'missing_information', 'change_log', 'verification')
META_KEYS = ('case_id', 'status', 'uncertainty', 'missing_information', 'change_log', 'verification')
STATUS_VALUES = {'complete', 'partial', 'failed', 'blocked', 'insufficient_input'}

def contract_keys(case):
    """Extract the required output keys from a runtime case (never raises)."""
    return _aux_runnerflow_c0_ContractExtractor(case).run()

def _uniq(keys):
    seen = set()
    return [k for k in keys if isinstance(k, str) and k and (not (k in seen or seen.add(k)))]

def read_case(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        if isinstance(data, dict):
            return (data, None)
        return ({}, 'case root is not a JSON object')
    except FileNotFoundError:
        return ({}, 'case file not found: %s' % path)
    except Exception as exc:
        return ({}, 'case unreadable: %s' % exc)

def build_result(case, error=None):
    return _aux_runnerflow_c0_ResultBuilder(case, error).run()

def check_result(result, keys=None):
    return _aux_runnerflow_c0_ResultChecker(result, keys).run()

def write_json(path, payload):
    _aux_runnerflow_c0_JsonWriter(path, payload).run()

def selftest():
    return _aux_runnerflow_c0_SelftestRunner().run()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', default=None)
    parser.add_argument('--output', default=None)
    parser.add_argument('--check', default=None)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    return _aux_runnerflow_c0_CliFlow(args).run()
from dataclasses import dataclass, field
from pathlib import Path

@dataclass
class _aux_runnerflow_c0_ContractSpec:
    case: object
    spec: object = None
    keys: list = field(default_factory=list)

@dataclass
class _aux_runnerflow_c0_ResultCtx:
    case: object
    error: object = None
    case_id: str = ''
    keys: list = field(default_factory=list)
    result: dict = field(default_factory=dict)

@dataclass
class _aux_runnerflow_c0_CheckCtx:
    result: object
    keys: object = None
    problems: list = field(default_factory=list)

class _aux_runnerflow_c0_ContractExtractor:
    _SPEC_NAMES = ('output_contract', 'outputContract', 'output_contract_schema')
    _ITEM_ALTS = ('name', 'key', 'field', 'id')
    _SKIP = {'$schema', 'title', 'description', 'type', 'required', 'definitions', '$defs'}

    def __init__(self, case):
        self.ctx = _aux_runnerflow_c0_ContractSpec(case=case)

    def run(self):
        if not isinstance(self.ctx.case, dict):
            return []
        self.ctx.spec = self._find_spec()
        if self.ctx.spec is None:
            return []
        return self._dispatch()

    def _find_spec(self):
        case = self.ctx.case
        return next((case[name] for name in self._SPEC_NAMES if name in case and case[name] is not None), None)

    def _dispatch(self):
        spec = self.ctx.spec
        if isinstance(spec, list):
            return self._from_list(spec)
        if isinstance(spec, dict):
            return self._from_dict(spec)
        return []

    def _from_list(self, spec):
        keys = []
        for item in spec:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                alt = next((item[a] for a in self._ITEM_ALTS if isinstance(item.get(a), str)), None)
                if alt is not None:
                    keys.append(alt)
        return _uniq(keys)

    def _from_dict(self, spec):
        props = spec.get('properties')
        if isinstance(props, dict):
            keys = list(props.keys())
            keys.extend((req for req in spec.get('required') or [] if isinstance(req, str)))
            return _uniq(keys)
        fields = spec.get('fields')
        if isinstance(fields, (dict, list)):
            return contract_keys({'output_contract': fields})
        return _uniq([k for k in spec.keys() if k.lower() not in self._SKIP])

class _aux_runnerflow_c0_ResultBuilder:

    def __init__(self, case, error=None):
        self.ctx = _aux_runnerflow_c0_ResultCtx(case=case, error=error)

    def run(self):
        self._resolve_case_id()
        self._resolve_keys()
        self._seed_result()
        self._apply_error()
        self.ctx.result['contract_keys'] = self.ctx.keys
        return self.ctx.result

    def _resolve_case_id(self):
        case = self.ctx.case
        if isinstance(case, dict):
            self.ctx.case_id = case.get('case_id') or case.get('id') or case.get('caseId') or ''

    def _resolve_keys(self):
        self.ctx.keys = contract_keys(self.ctx.case)

    def _seed_result(self):
        result = {'case_id': self.ctx.case_id, 'status': 'failed' if self.ctx.error else 'partial'}
        for key in self.ctx.keys:
            if key not in result:
                result[key] = None
        result.setdefault('uncertainty', [])
        result.setdefault('missing_information', [])
        result.setdefault('change_log', [])
        result.setdefault('verification', {})
        self.ctx.result = result

    def _apply_error(self):
        if self.ctx.error:
            self.ctx.result['error'] = self.ctx.error
            self.ctx.result['missing_information'] = [self.ctx.error]

class _aux_runnerflow_c0_ResultChecker:

    def __init__(self, result, keys=None):
        self.ctx = _aux_runnerflow_c0_CheckCtx(result=result, keys=keys)

    def run(self):
        if not isinstance(self.ctx.result, dict):
            return ['result is not a JSON object']
        self._check_case_id()
        self._check_status()
        self._check_contract_keys()
        self._check_optional_keys()
        return self.ctx.problems

    def _check_case_id(self):
        result = self.ctx.result
        if not result.get('case_id') and result.get('status') != 'failed':
            self.ctx.problems.append('case_id missing or empty')

    def _check_status(self):
        if self.ctx.result.get('status') not in STATUS_VALUES:
            self.ctx.problems.append('status must be one of %s' % sorted(STATUS_VALUES))

    def _check_contract_keys(self):
        result = self.ctx.result
        self.ctx.problems.extend(('contract key missing: %s' % key for key in self.ctx.keys or [] if key not in result))

    def _check_optional_keys(self):
        result = self.ctx.result
        self.ctx.problems.extend(('recommended key missing: %s' % key for key in OPTIONAL_KEYS if key not in result))

class _aux_runnerflow_c0_JsonWriter:

    def __init__(self, path, payload):
        self.path = Path(path)
        self.payload = payload

    def run(self):
        parent = self.path.resolve().parent
        if parent:
            parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('w', encoding='utf-8') as handle:
            json.dump(self.payload, handle, ensure_ascii=False, indent=2)
            handle.write('\n')

class _aux_runnerflow_c0_SelftestRunner:

    def __init__(self):
        self.ok = True

    def run(self):
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix='run-skill-selftest-'))
        cases = [({'case_id': 'T-1', 'output_contract': {'deliverable': 'd', 'change_log': 'c'}}, None), ({'case_id': 'T-2', 'output_contract': ['a', 'b']}, None), ({}, 'empty case')]
        for (idx, (case, err)) in enumerate(cases):
            self._run_case(tmp, idx, case, err)
        print('selftest ok' if self.ok else 'selftest failed')
        return 0 if self.ok else 1

    def _run_case(self, tmp, idx, case, err):
        res = build_result(case, err)
        write_json(tmp / ('r%d.json' % idx), res)
        problems = check_result(res, contract_keys(case))
        if problems:
            self.ok = False
            print('FAIL', idx, problems)

class _aux_runnerflow_c0_CliFlow:

    def __init__(self, args):
        self.args = args

    def run(self):
        if self.args.selftest:
            return selftest()
        if self.args.check:
            return self._run_check()
        if not self.args.case or not self.args.output:
            self._print_help()
            return 0
        return self._run_case()

    def _print_help(self):
        parser = argparse.ArgumentParser()
        parser.add_argument('--case', default=None)
        parser.add_argument('--output', default=None)
        parser.add_argument('--check', default=None)
        parser.add_argument('--selftest', action='store_true')
        parser.print_help()

    def _run_check(self):
        try:
            payload = json.loads(Path(self.args.check).read_text(encoding='utf-8'))
        except Exception as exc:
            print(json.dumps({'ok': False, 'problems': ['unreadable: %s' % exc]}, ensure_ascii=False))
            return 0
        keys = payload.get('contract_keys') if isinstance(payload, dict) else None
        problems = check_result(payload, keys)
        print(json.dumps({'ok': not problems, 'problems': problems}, ensure_ascii=False))
        return 0

    def _run_case(self):
        (case, error) = read_case(self.args.case)
        result = build_result(case, error)
        try:
            write_json(self.args.output, result)
        except Exception as exc:
            print('could not write result.json: %s' % exc)
            return 0
        print(json.dumps({'wrote': self.args.output, 'status': result.get('status'), 'contract_keys': result.get('contract_keys', [])}, ensure_ascii=False))
        return 0
if __name__ == '__main__':
    sys.exit(main())
