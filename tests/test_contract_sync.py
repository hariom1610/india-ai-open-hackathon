"""Fail fast if Python and TypeScript API/WebSocket contracts drift out of sync."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _parse_py_models(path: Path) -> dict[str, set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    models: dict[str, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            fields: set[str] = set()
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    if item.target.id != "model_config":
                        fields.add(item.target.id)
            if fields:
                models[node.name] = fields
    return models


def _parse_ts_interfaces(path: Path) -> dict[str, set[str]]:
    text = path.read_text(encoding="utf-8")
    interfaces: dict[str, set[str]] = {}
    for match in re.finditer(r"export interface (\w+)\s*\{([^}]*)\}", text, re.DOTALL):
        name = match.group(1)
        body = match.group(2)
        fields: set[str] = set()
        for line in body.splitlines():
            line = line.strip()
            if not line or line.startswith("//") or line.startswith("*"):
                continue
            m = re.match(r"([a-zA-Z_][a-zA-Z0-9_]*)\??\s*:", line)
            if m:
                fields.add(m.group(1))
        interfaces[name] = fields
    return interfaces


def test_python_and_typescript_contracts_stay_in_sync():
    py_models = _parse_py_models(ROOT / "shared" / "contracts.py")
    ts_shared = _parse_ts_interfaces(ROOT / "shared" / "contracts.ts")
    ts_frontend = _parse_ts_interfaces(ROOT / "frontend" / "src" / "lib" / "types.ts")

    # Every Python model must exist in both TS files with identical fields
    for name, py_fields in py_models.items():
        assert name in ts_shared, f"Missing interface {name} in shared/contracts.ts"
        assert py_fields == ts_shared[name], (
            f"Contract drift in shared/contracts.ts for {name}: "
            f"py={sorted(py_fields)} ts={sorted(ts_shared[name])}"
        )
        assert name in ts_frontend, f"Missing interface {name} in frontend/src/lib/types.ts"
        assert py_fields == ts_frontend[name], (
            f"Contract drift in frontend/src/lib/types.ts for {name}: "
            f"py={sorted(py_fields)} ts={sorted(ts_frontend[name])}"
        )

    # No orphaned interfaces in shared/contracts.ts
    extra_shared = set(ts_shared.keys()) - set(py_models.keys())
    assert not extra_shared, f"Extra TS interfaces not in shared/contracts.py: {sorted(extra_shared)}"
