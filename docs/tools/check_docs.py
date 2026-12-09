#!/usr/bin/env python3
"""Fail when docs/CONFIGURATION.md or docs/PANEL_CALLS.md miss something the code has.

Checks, with no Odoo and no network (it only reads the source files with `ast`):

- every field of `sudoo.server` and `sudoo.preset` has a row in docs/CONFIGURATION.md, with its default;
- the system parameter, the scheduled actions and the three groups are named;
- every `_call(...)` of the code (method and path) is named in docs/PANEL_CALLS.md;
- every error kind of the panel client is named in docs/PANEL_CALLS.md.

Usage: python3 docs/tools/check_docs.py        (exit 0: all found; 1: lists what is missing)
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Fields that are not settings: computed, internal or the other side of a link.
SKIP = {
    "sudoo.server": {"company_id", "acting_for_unsupported", "instance_ids", "instance_count"},
    "sudoo.preset": {"company_id", "modules_display"},
}


def model_fields(path: Path, model: str) -> dict[str, str | None]:
    """The fields of one model in one file.

    Args:
        path: The Python file.
        model: The `_name` of the model.

    Returns:
        A dict of field name to the source text of its `default=` (None when it has none).
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        names = [
            n.value.value
            for n in cls.body
            if isinstance(n, ast.Assign)
            and getattr(n.targets[0], "id", "") == "_name"
            and isinstance(n.value, ast.Constant)
        ]
        if model not in names:
            continue
        out: dict[str, str | None] = {}
        for n in cls.body:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Attribute):
                owner = n.value.func.value
                if isinstance(owner, ast.Name) and owner.id == "fields":
                    default = next((ast.unparse(k.value) for k in n.value.keywords if k.arg == "default"), None)
                    compute = any(k.arg == "compute" for k in n.value.keywords)
                    if not compute:
                        out[n.targets[0].id] = default
        return out
    return {}


def main() -> int:
    """Run every check and print what is missing.

    Returns:
        0 when nothing is missing, else 1.
    """
    configuration = (ROOT / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
    calls = (ROOT / "docs" / "PANEL_CALLS.md").read_text(encoding="utf-8")
    problems: list[str] = []

    for model, file in (("sudoo.server", "sudoo_server.py"), ("sudoo.preset", "sudoo_preset.py")):
        fields = model_fields(ROOT / "sudoo_base" / "models" / file, model)
        for name, default in fields.items():
            if name in SKIP[model]:
                continue
            row = next((line for line in configuration.splitlines() if f"(`{name}`)" in line), None)
            if row is None:
                problems.append(f"CONFIGURATION.md has no row for {model} field {name}")
            elif default in ("True", "False"):
                if (default == "True") != (" on |" in row):
                    problems.append(f"CONFIGURATION.md: the default of {name} should be {default}")
            elif default and default.lstrip("-").isdigit() and f"| {default} |" not in row:
                problems.append(f"CONFIGURATION.md: the default of {name} should be {default}")
            elif (
                default
                and default.strip("'\"") not in row.replace("`", "")
                and default.strip("'\"")
                not in (
                    "any",
                    "community",
                    "plain",
                )
            ):
                problems.append(f"CONFIGURATION.md: the default of {name} ({default}) is not in its row")

    server = (ROOT / "sudoo_base" / "models" / "sudoo_server.py").read_text(encoding="utf-8")
    for param in re.findall(r'^[A-Z_]+PARAM = "(sudoo_base\.[a-z_]+)"', server, re.M):
        if param not in configuration:
            problems.append(f"CONFIGURATION.md does not name the system parameter {param}")
    cron = (ROOT / "sudoo_base" / "data" / "ir_cron.xml").read_text(encoding="utf-8")
    for name in re.findall(r'name="name">([^<]+)<', cron):
        if name not in configuration:
            problems.append(f"CONFIGURATION.md does not name the scheduled action {name!r}")
    security = (ROOT / "sudoo_base" / "security" / "sudoo_security.xml").read_text(encoding="utf-8")
    for group in re.findall(r'id="group_sudoo_[a-z_]+" model="res.groups">\s*<field name="name">([^<]+)<', security):
        if f"| {group} |" not in configuration:
            problems.append(f"CONFIGURATION.md has no row for the group {group}")

    for path in (ROOT / "sudoo_base").rglob("*.py"):
        if "tests" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for method, route in re.findall(r'_call\(\s*"([A-Z]+)",\s*(f?"[^"]+"|\w+\._path\(\))', text):
            if "/actions/" in route:
                continue  # the instance buttons: checked below by their action name
            elif "._path()" in route:
                route = "/instances/<name>"  # a path built by the instance: /instances/<name>
            else:
                route = route.strip('f"')
            if f"`{method} {route}`" not in calls:
                problems.append(f"PANEL_CALLS.md does not name `{method} {route}` ({path.name})")
    for action in re.findall(r'_run\(\s*"([a-z]+)"', (ROOT / "sudoo_base/models/sudoo_instance.py").read_text("utf-8")):
        if f"`POST /instances/<name>/actions/{action}`" not in calls:
            problems.append(f"PANEL_CALLS.md does not name the action {action}")
    client = (ROOT / "sudoo_base/services/panel_client.py").read_text(encoding="utf-8")
    for kind in set(re.findall(r'kind="([a-z_]+)"', client)):
        if f"| `{kind}` |" not in calls:
            problems.append(f"PANEL_CALLS.md does not name the error kind {kind}")

    for problem in problems:
        print(problem)
    print("docs check:", "FAILED" if problems else "ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
