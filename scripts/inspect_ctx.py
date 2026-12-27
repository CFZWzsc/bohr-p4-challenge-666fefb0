"""Deterministic <=22 KB result.json compaction guard (R0012-A5)."""
from __future__ import annotations
import json
import sys
from pathlib import Path
from typing import Any
MAX_BYTES = 22000

def compact_result_file(path: Path, max_bytes: int=MAX_BYTES) -> int:
    ctx = _aux_inspectctx_c0_CompactCtx(path=path, max_bytes=max_bytes)
    compactor = _aux_inspectctx_c0_Compactor(ctx)
    if not compactor.load():
        return len(ctx.raw)
    compactor.trim()
    return compactor.emit()
from dataclasses import dataclass, field

@dataclass
class _aux_inspectctx_c0_CompactCtx:
    path: Path
    max_bytes: int
    raw: bytes = b''
    obj: dict = field(default_factory=dict)
    trimmed: bool = False

class _aux_inspectctx_c0_Compactor:
    _LIST_LIMIT = 25
    _STR_LIMIT = 240
    _INDENT_STEPS = (2, 1, None)

    def __init__(self, ctx: _aux_inspectctx_c0_CompactCtx) -> None:
        self.ctx = ctx

    def load(self) -> bool:
        if not self.ctx.path.is_file():
            return False
        self.ctx.raw = self.ctx.path.read_bytes()
        if len(self.ctx.raw) <= self.ctx.max_bytes:
            return False
        parsed = json.loads(self.ctx.raw.decode('utf-8-sig'))
        if not isinstance(parsed, dict):
            return False
        self.ctx.obj = parsed
        return True

    def trim(self) -> None:
        obj = self.ctx.obj
        for (k, v) in list(obj.items()):
            if isinstance(v, list) and len(v) > self._LIST_LIMIT:
                obj[k] = v[:self._LIST_LIMIT]
            elif isinstance(v, list):
                self._trim_items(v)
        self.ctx.trimmed = True

    def _trim_items(self, items: list) -> None:
        for it in items:
            if not isinstance(it, dict):
                continue
            for (sk, sv) in list(it.items()):
                if isinstance(sv, str) and len(sv) > self._STR_LIMIT:
                    it[sk] = sv[:self._STR_LIMIT]

    def dump(self, ind: int | None) -> bytes:
        obj = self.ctx.obj
        if ind is None:
            s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'))
        else:
            s = json.dumps(obj, ensure_ascii=False, indent=ind)
        return (s + '\n').encode('utf-8')

    def emit(self) -> int:
        for ind in self._INDENT_STEPS:
            b = self.dump(ind)
            if len(b) <= self.ctx.max_bytes:
                self.ctx.path.write_bytes(b)
                return len(b)
        b = self.dump(None)
        self.ctx.path.write_bytes(b)
        return len(b)
if __name__ == '__main__':
    if len(sys.argv) >= 2:
        sz = compact_result_file(Path(sys.argv[1]))
        print(json.dumps({'path': sys.argv[1], 'bytes': sz, 'ok': sz <= 22528}))
