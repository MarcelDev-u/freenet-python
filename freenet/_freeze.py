"""Find source dependencies for the PocketPy compiler."""

from __future__ import annotations

import ast
from importlib.machinery import PathFinder
from importlib.util import resolve_name
from io import StringIO
from pathlib import Path
import sys
import tokenize
import unicodedata

from . import _hints, _serde_build


def check_names(source: str) -> None:
    # PocketPy accepts only Unicode category Lo outside ASCII in names.
    if source.isascii():
        return
    for token in tokenize.generate_tokens(StringIO(source).readline):
        if token.type != tokenize.NAME:
            continue
        if any(not c.isascii() and unicodedata.category(c) != "Lo"
               for c in token.string):
            raise ValueError(f"PocketPy cannot read {token.string!r} "
                             f"on line {token.start[0]}. Use an ASCII name.")


def _requests(tree: ast.Module, package: str):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                yield name.name, ()
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            if module == "__future__":
                raise ValueError("PocketPy cannot import __future__")
            if node.level:
                try:
                    module = resolve_name(module, package)
                except ImportError as exc:
                    raise ValueError(f"Invalid relative import {module}") \
                        from exc
            names = tuple(a.name for a in node.names if a.name != "*")
            if module == "freenet" and names:
                for child in names:
                    yield module, (child,)
            else:
                yield module, names


def sources(tree: ast.Module, root: Path) -> dict[str, tuple[str, bool]]:
    """Read each dependency once. Never run its package initializer."""
    found: dict[str, tuple[str, bool]] = {}
    modules = {"": (tree, False)}
    todo = list(_requests(tree, ""))
    remaining = 2 ** 20
    while todo:
        module, children = todo.pop()
        if module == "freenet.serde" or (
                module == "freenet" and children in (
                    ("BincodeEncoder",), ("JsonEncoder",), ("serde",))):
            guest = Path(__file__).with_name("_guest_serde.py")
            found["freenet.serde"] = guest.read_text(encoding="utf-8"), False
            init = "from freenet.serde import BincodeEncoder"
            found["freenet"] = init, True
            continue
        if module == "freenet.typed" or (
                module == "freenet" and children == ("typed",)):
            typed = Path(__file__).with_name("typed.py")
            found["freenet.typed"] = typed.read_text(encoding="utf-8"), False
            module = "freenet.guest"
        if module == "freenet.guest" or (
                module == "freenet" and children == ("guest",)):
            # Exclude the desktop package initializer and its dependencies.
            found.setdefault("freenet", ("", True))
            guest = Path(__file__).with_name("guest.py")
            found["freenet.guest"] = guest.read_text(encoding="utf-8"), False
            continue
        if module.partition(".")[0] in {"random", "time", "os", "stdc", "io"}:
            raise ValueError(f"{module} is unavailable in the guest")
        if module in {"math", "json", "base64", "enum", "sys", "typing",
                      "bisect",
                      "unicodedata", "collections", "functools", "operator",
                      "inspect", "heapq", "builtins", "cmath", "dataclasses"}:
            continue
        paths = [str(root), *sys.path]
        parts = module.split(".")
        for i in range(len(parts)):
            name = ".".join(parts[:i + 1])
            spec = PathFinder.find_spec(name, paths)
            if not spec or not spec.origin:
                raise ValueError(f"No Python source for {name}. Install it "
                                 "or supply the module beside the entry file.")
            paths = list(spec.submodule_search_locations or ())
            if not paths and i + 1 < len(parts):
                raise ValueError(f"{name} is not a package")
            if name in found:
                continue
            path = Path(spec.origin)
            if path.suffix != ".py" or not path.is_file():
                raise ValueError(f"{name} requires Python source. "
                                 "Native modules need a WASM build.")
            remaining -= path.stat().st_size
            if remaining < 0 or len(found) >= 64:
                raise ValueError(f"Dependency limit exceeded at {name}")
            with tokenize.open(path) as file:
                source = _hints.runtime(file.read())
            found[name] = source, bool(paths)
            package = name if paths else name.rpartition(".")[0]
            parsed = ast.parse(source, str(path))
            check_names(source)
            modules[name] = parsed, bool(paths)
            todo.extend(_requests(parsed, package))
        if paths:
            for child in children:
                key = f"{module}.{child}"
                if key not in found and PathFinder.find_spec(key, paths):
                    todo.append((key, ()))
    if "freenet.serde" in found:
        selected = _serde_build.records(modules)
        for name in modules:
            if name:
                source, package_flag = found[name]
                body = _serde_build.lower(source, selected.get(name, set()))
                found[name] = body, package_flag
        if ("JsonEncoder" in ast.unparse(tree)
                or any("JsonEncoder" in body for name, (body, _) in
                       found.items() if not name.startswith("freenet."))):
            for helper in ("_json_codec", "_guest_json"):
                path = Path(__file__).with_name(helper + ".py")
                found["freenet." + helper] = path.read_text("utf-8"), False
            found["freenet"] = found["freenet"][0] + ", JsonEncoder", True
    return found
