"""Choose a compiler for one Python source file before running build tools."""

import ast
from pathlib import Path

from . import _batch, _hints, _hooks, static


def translate(source: str, kind: str, path: Path) -> str | None:
    """Return generated Rust or select PocketPy for valid Python."""
    if kind not in _hooks.SIGNATURES:
        raise ValueError("Select contract or delegate")
    if len(source.encode()) > 2 ** 20:
        raise ValueError("Supply at most 1 MiB of Python source")
    tree = ast.parse(source, filename=str(path))
    # Parsing alone permits duplicate arguments and misplaced statements.
    # Compile for syntax checks only. Never run the user's code here.
    compile(tree, str(path), "exec", dont_inherit=True)
    runtime = _hints.runtime(source)
    if runtime != source:
        tree = ast.parse(runtime, filename=str(path))
    _hooks.take_marker(tree, kind)
    signatures = _batch.signatures(tree, kind)
    found = set()
    for fn in tree.body:
        if isinstance(fn, (ast.Import, ast.ImportFrom, ast.Assign,
                           ast.AnnAssign, ast.ClassDef)):
            continue
        if (isinstance(fn, ast.Expr) and isinstance(fn.value, ast.Constant)
                and isinstance(fn.value.value, str)):
            continue
        if not isinstance(fn, ast.FunctionDef):
            raise ValueError(f"Unexpected statement on line {fn.lineno}")
        if fn.name not in signatures:
            continue
        if fn.name in found:
            raise ValueError(f"Duplicate hook {fn.name}")
        found.add(fn.name)
        if _hooks.rust_stub(fn):
            raise ValueError("Use a project for Rust or native hooks")
        args = fn.args
        count = len(args.args) + len(args.posonlyargs)
        if fn.name == "process" and count in (3, 4):
            from . import _pocket_host
            _pocket_host.validate(fn)
            continue
        size = len(signatures[fn.name])
        if fn.name == "validate" and count == 3:
            size = 2
        if (count not in (size, size + 1) or args.kwonlyargs or args.vararg
                or args.kwarg or args.defaults or fn.decorator_list):
            raise ValueError(f"Check arguments and decorators on {fn.name}")
    missing = signatures.keys() - found - _hooks.RELATED.keys()
    if missing:
        raise ValueError("Missing hooks: " + ", ".join(sorted(missing)))
    try:
        return static.translate(source, kind, root=path.parent)
    except ValueError:
        return None
