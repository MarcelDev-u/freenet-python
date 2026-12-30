"""Translate a typed subset of Python expressions into Rust for Freenet."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import NoReturn

from . import _batch, _batch_compile, _delegate_host, _hooks, _imports, wasm
from . import _rejection


_SIGNATURES = {
    name: tuple("bool" if arg == "delta" else "bytes" for arg in args)
    for hooks in _hooks.SIGNATURES.values() for name, args in hooks.items()
}
_TYPES = {"bytes": "&[u8]", "int": "i64", "bool": "bool"}
_COMPARE = {ast.Lt: "<", ast.Gt: ">", ast.LtE: "<=", ast.GtE: ">=",
            ast.Eq: "==", ast.NotEq: "!="}
_CHECKED = {ast.Add: "checked_add", ast.Sub: "checked_sub",
            ast.Mult: "checked_mul"}
_BITS = {ast.BitOr: "|", ast.BitAnd: "&", ast.BitXor: "^"}
_BUILTINS = {"min", "max", "bytes", "len"}


def _fail(node: ast.AST, reason: str) -> NoReturn:
    raise ValueError(f"Line {getattr(node, 'lineno', 1)}: {reason}")


def _annotation(node: ast.expr | None, kind: str) -> None:
    if node and (not isinstance(node, ast.Name) or node.id != kind):
        _fail(node, f"Expected a {kind} annotation")


class _Function:
    """Map Python names to compiler names. Never emit source identifiers."""

    def __init__(self) -> None:
        self.env: dict[str, tuple[str, str]] = {}

    def _bind(self, node: ast.AST, name: str, kind: str, code: str) -> None:
        if name in self.env or name in _BUILTINS:
            _fail(node, "Use a new name for each binding")
        self.env[name] = kind, code

    def _expect(self, node: ast.expr, kind: str) -> str:
        actual, value = self._expr(node)
        if actual != kind:
            _fail(node, f"Expected {kind}, got {actual}")
        return value

    def _expr(self, node: ast.expr) -> tuple[str, str]:
        if isinstance(node, ast.Name) and node.id in self.env:
            return self.env[node.id]
        if isinstance(node, ast.Constant):
            x = node.value
            if isinstance(x, bool):
                return "bool", "true" if x else "false"
            if isinstance(x, int) and 0 <= x < 2**63:
                return "int", f"{x}i64"
            if isinstance(x, bytes):
                body = ",".join(f"{n}u8" for n in x)
                return "bytes", f"(&[{body}] as &[u8])"
        if isinstance(node, ast.BoolOp):
            op = " && " if isinstance(node.op, ast.And) else " || "
            return "bool", "(" + op.join(
                self._expect(v, "bool") for v in node.values
            ) + ")"
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.Not):
                return "bool", f"(!{self._expect(node.operand, 'bool')})"
            if isinstance(node.op, ast.USub):
                x = self._expect(node.operand, "int")
                return "int", f"({x}).checked_neg()?"
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            comparison = _COMPARE.get(type(node.ops[0]))
            if comparison:
                kind, left = self._expr(node.left)
                right = self._expect(node.comparators[0], kind)
                return "bool", f"({left} {comparison} {right})"
        if isinstance(node, ast.IfExp):
            test = self._expect(node.test, "bool")
            kind, a = self._expr(node.body)
            b = self._expect(node.orelse, kind)
            if kind == "bytes":
                a, b = f"({a}).to_vec()", f"({b}).to_vec()"
            value = f"(if {test} {{ {a} }} else {{ {b} }})"
            if kind == "bytes":
                value += ".as_slice()"
            return kind, value
        if isinstance(node, ast.Subscript):
            data = self._expect(node.value, "bytes")
            index = self._expect(node.slice, "int")
            return "int", f"byte_at({data}, {index})?"
        if isinstance(node, ast.BinOp):
            kind, left = self._expr(node.left)
            right = self._expect(node.right, kind)
            if kind == "bytes" and isinstance(node.op, ast.Add):
                return "bytes", f"join_bytes({left}, {right})?.as_slice()"
            if kind == "int" and type(node.op) in _CHECKED:
                method = _CHECKED[type(node.op)]
                return "int", f"({left}).{method}({right})?"
            if kind == "int" and type(node.op) in _BITS:
                return "int", f"({left} {_BITS[type(node.op)]} {right})"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name, args = node.func.id, node.args
            if node.keywords:
                _fail(node, "Use positional arguments")
            if name == "len" and len(args) == 1:
                x = self._expect(args[0], "bytes")
                return "int", f"(({x}).len() as i64)"
            if name in ("max", "min") and len(args) == 2:
                kind, a = self._expr(args[0])
                b = self._expect(args[1], kind)
                return kind, f"std::cmp::{name}({a}, {b})"
            if (name == "bytes" and len(args) == 1
                    and isinstance(args[0], (ast.List, ast.Tuple))):
                items = [self._expect(x, "int") for x in args[0].elts]
                body = ",".join(f"u8::try_from({x}).ok()?" for x in items)
                return "bytes", f"(&[{body}] as &[u8])"
        _fail(node, f"Unsupported expression: {type(node).__name__}")

    def emit(self, fn: ast.FunctionDef) -> str:
        args = fn.args
        if (fn.decorator_list or args.defaults or args.kwonlyargs
                or args.kwarg or args.vararg
                or getattr(fn, "type_params", [])):
            _fail(fn, "Use plain functions with positional arguments")
        actual = args.posonlyargs + args.args
        types = _SIGNATURES[fn.name] + ("bytes",)
        if len(actual) not in (len(types), len(types) - 1):
            _fail(fn, f"Incorrect argument count for {fn.name}")
        signature = []
        for i, kind in enumerate(types):
            signature.append(f"_a{i}: {_TYPES[kind]}")
            if i < len(actual):
                arg = actual[i]
                _annotation(arg.annotation, kind)
                self._bind(arg, arg.arg, kind, f"_a{i}")
        output = "bool" if fn.name in _hooks.PREDICATES else "bytes"
        _annotation(fn.returns, output)
        if _hooks.rust_stub(fn):
            return _hooks.rust_hook(fn.name)
        rust = "bool" if output == "bool" else "Vec<u8>"
        name = "process_message" if fn.name == "process" else fn.name
        lines = [f"fn {name}({', '.join(signature)}) -> Option<{rust}> {{"]
        if fn.name != "process":
            for test, error in _rejection.guards(fn):
                if test is None:
                    lines.extend([f"    reject({error})", "}"])
                    return "\n".join(lines)
                check = self._expect(test, "bool")
                lines.append(f"    if {check} {{ return reject({error}); }}")
        for i, stmt in enumerate(fn.body[:-1]):
            if (not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1
                    or not isinstance(stmt.targets[0], ast.Name)):
                _fail(stmt, "Use a local assignment followed by one return")
            kind, code = self._expr(stmt.value)
            ref = f"_v{i}"
            if kind == "bytes":
                code = f"({code}).to_vec()"
                ref += ".as_slice()"
            self._bind(stmt, stmt.targets[0].id, kind, ref)
            lines.append(f"    let _v{i} = {code};")
        end = fn.body[-1]
        if not isinstance(end, ast.Return) or end.value is None:
            _fail(end, "End each function with a return value")
        result = self._expect(end.value, output)
        if output == "bytes":
            result = f"({result}).to_vec()"
        lines.extend([f"    Some({result})", "}"])
        return "\n".join(lines)


_HELPERS = """
#[allow(dead_code)]
fn byte_at(data: &[u8], index: i64) -> Option<i64> {
    let n = if index < 0 { index + data.len() as i64 } else { index };
    data.get(usize::try_from(n).ok()?).map(|&b| b as i64)
}

#[allow(dead_code)]
fn join_bytes(a: &[u8], b: &[u8]) -> Option<Vec<u8>> {
    let n = a.len().checked_add(b.len())?;
    if n > 52428800 { return None; }
    let mut out = Vec::new();
    out.try_reserve_exact(n).ok()?;
    out.extend_from_slice(a);
    out.extend_from_slice(b);
    Some(out)
}
"""


def translate(source: str, kind: str = "contract", *,
              root: Path = Path(".")) -> str:
    """Validate the Python syntax and generate a Rust library."""
    if kind not in ("contract", "delegate"):
        raise ValueError("Select contract or delegate")
    if len(source) > 65536:
        raise ValueError("Source exceeds 65536 characters")
    tree, marker = _batch_compile.parse(source, kind)
    tree = _imports.resolve(_rejection.imports(tree, kind), root)
    if sum(1 for _ in ast.walk(tree)) > 1024:
        raise ValueError("Source exceeds 1024 syntax nodes")
    if kind == "delegate":
        host = _delegate_host.translate(tree, interpreted=False)
        if host is not None:
            return host
    allowed = set(_batch.signatures(tree, kind))
    update = ""
    parts = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name not in allowed:
            _fail(node, "Unexpected or duplicate definition")
        allowed.remove(node.name)
        if node.name == "update_batch":
            update = _batch_compile.DISPATCH
            parts.append(_batch_compile.emit(node, interpreted=False))
        else:
            parts.append(_Function().emit(node))
    missing = allowed - _hooks.RELATED.keys()
    if missing:
        raise ValueError("Missing functions: " + ", ".join(sorted(missing)))
    wrapper = _hooks.DELEGATE
    if kind == "contract":
        wrapper = _hooks.contract(_hooks.RELATED.keys() - allowed,
                                  update=update, marker=marker)
    header = ["#![allow(unused_parens)]", wrapper, _HELPERS]
    return "\n".join(header + parts) + "\n"


def create(directory: str | Path, source: str, kind: str = "contract") -> Path:
    """Create an editable Python project in a new directory."""
    code = translate(source, kind)
    path = wasm.create(directory, kind)
    (path / f"{kind}.py").write_text(source, encoding="utf-8")
    (path / "src/lib.rs").write_text(code, encoding="utf-8")
    (path / ".freenet-backend").write_text("static\n", encoding="utf-8")
    return path


def prepare(directory: str | Path, *, root: Path | None = None):
    """Regenerate the library from exactly one Python source file."""
    path = Path(directory)
    files = [path / f"{name}.py" for name in ("contract", "delegate")]
    found = [file for file in files if file.is_file()]
    if len(found) != 1:
        raise ValueError("Supply exactly one contract.py or delegate.py")
    source = found[0]
    code = translate(source.read_text(encoding="utf-8"), source.stem,
                     root=root or path)
    target = path / "src/lib.rs"
    if not target.exists() or target.read_text(encoding="utf-8") != code:
        target.write_text(code, encoding="utf-8")
