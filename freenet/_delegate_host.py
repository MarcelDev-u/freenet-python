"""Generate DelegateCtx calls and compile arguments with each backend."""

from __future__ import annotations

import ast
from typing import NoReturn

from . import _hooks


# Each entry specifies the result, argument count and Rust expression.
_CALLS = {
    "web_app": ("bytes", 0,
                "match &_origin {{ Some(MessageOrigin::WebApp(id)) => "
                "id.as_bytes().to_vec(), _ => Vec::new() }}"),
    "caller_delegate": ("bytes", 0,
                        "match &_origin {{ Some(MessageOrigin::Delegate(k)) "
                        "=> k.bytes().to_vec(), _ => Vec::new() }}"),
    "read": ("bytes", 0, "ctx.read()"),
    "len": ("int", 0, "ctx.len() as i64"),
    "is_empty": ("bool", 0, "ctx.is_empty()"),
    "write": ("bool", 1, "ctx.write({0})"),
    "clear": ("bool", 0, "ctx.write(&[])"),
    "has_secret": ("bool", 1, "ctx.has_secret({0})"),
    "get_secret_len": ("int", 1, "ctx.get_secret_len({0})? as i64"),
    "get_secret": ("bytes", 1, "ctx.get_secret({0})?"),
    "set_secret": ("bool", 2, "ctx.set_secret({0}, {1})"),
    "remove_secret": ("bool", 1, "ctx.remove_secret({0})"),
    "list_secrets": ("bytes", 1, "encode_secret_key_list("
                     "ctx.list_secrets({0}).iter().map(Vec::as_slice))"),
    "get_contract_state": ("bytes", 1, "ctx.get_contract_state("
                           "({0}).try_into().ok()?)?"),
    "create_delegate": ("bytes", 4,
                        "{{ let (id, hash) = ctx.create_delegate({0}, {1}, "
                        "({2}).try_into().ok()?, ({3}).try_into().ok()?"
                        ").ok()?; [id, hash].concat() }}"),
}
_TYPES = {"bytes": bytes, "int": int, "bool": bool}


def _fail(node: ast.AST, reason: str) -> NoReturn:
    raise ValueError(f"Line {getattr(node, 'lineno', 1)}: {reason}")


class _Program:
    """Emit host calls in source order. Keep byte buffers alive in locals."""

    def __init__(self, host: str, interpreted: bool):
        self.host = host
        self.interpreted = interpreted
        self.env: dict[str, tuple[str, str]] = {}

    def bind(self, node: ast.AST, name: str, kind: str, ref: str) -> None:
        if name in self.env or name in {self.host, "min", "max", "bytes",
                                        "len"}:
            _fail(node, "Duplicate or reserved name")
        self.env[name] = (kind, ref)

    def expression(self, node: ast.expr) -> tuple[str, str]:
        from . import embedded, static

        if not self.interpreted:
            compiler = static._Function()
            compiler.env = self.env
            return compiler._expr(node)

        used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
        names = {}
        values = []
        for name, (kind, ref) in self.env.items():
            if name in used:
                names[name] = _TYPES[kind]
                values.append({"bytes": f"Data(Cow::Borrowed({ref}))",
                               "int": f"Number({ref})",
                               "bool": f"Bool({ref})"}[kind])
        typ, code = embedded._expr(node, names)
        data = ",".join(map(str, embedded._VERSION + code))
        run = f"run(&[{data}], &[{', '.join(values)}])?"
        if typ is bytes:
            return "bytes", f"{run}.bytes()?.as_slice()"
        if typ is bool:
            return "bool", f"{run}.boolean()?"
        return "int", (f"match {run} {{ Number(n) => n, "
                       "_ => return None }")

    def value(self, node: ast.expr) -> tuple[str, str]:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func
            if (not isinstance(attr.value, ast.Name)
                    or attr.value.id != self.host or attr.attr not in _CALLS):
                _fail(node, "Unknown delegate method")
            kind, count, template = _CALLS[attr.attr]
            if node.keywords or len(node.args) != count:
                _fail(node, f"Use {count} positional arguments")
            args = []
            for arg in node.args:
                actual, code = self.expression(arg)
                if actual != "bytes":
                    _fail(arg, "Expected bytes")
                args.append(code)
            return kind, template.format(*args)
        kind, code = self.expression(node)
        if kind == "bytes":
            code = f"({code}).to_vec()"
        return kind, code

    def block(self, body: list[ast.stmt]) -> str:
        lines = []
        for stmt in body[:-1]:
            if isinstance(stmt, ast.If) and not stmt.orelse:
                kind, code = self.value(stmt.test)
                if kind != "bool":
                    _fail(stmt, "Use a Boolean condition")
                saved = self.env.copy()
                branch = self.block(stmt.body)
                self.env = saved
                lines.append(f"if {code} {{ {branch} }}")
            elif (isinstance(stmt, ast.Expr)
                  and isinstance(stmt.value, ast.Call)
                  and isinstance(stmt.value.func, ast.Attribute)
                  and stmt.value.func.attr in {"write", "clear", "set_secret",
                                               "remove_secret"}):
                _, code = self.value(stmt.value)
                lines.append(f"if !{code} {{ return None; }}")
            elif (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                  and isinstance(stmt.targets[0], ast.Name)):
                kind, code = self.value(stmt.value)
                local = f"_v{len(self.env)}"
                ref = local + ".as_slice()" if kind == "bytes" else local
                self.bind(stmt, stmt.targets[0].id, kind, ref)
                lines.append(f"let {local} = {code};")
            else:
                _fail(stmt, "Use an assignment, a write or an early return")
        end = body[-1]
        if not isinstance(end, ast.Return) or end.value is None:
            _fail(end, "End each block with a return value")
        kind, code = self.value(end.value)
        if kind != "bytes":
            _fail(end, "Return bytes")
        lines.append(f"return Some({code});")
        return "\n".join(lines)


def translate(tree: ast.Module, *, interpreted: bool) -> str | None:
    """Select the host interface only for a three-argument process hook."""
    from . import embedded, static

    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return None
    fn = tree.body[0]
    args = fn.args
    actual = args.posonlyargs + args.args
    if fn.name != "process" or len(actual) != 3:
        return None
    if (fn.decorator_list or args.defaults or args.kwonlyargs or args.vararg
            or args.kwarg or getattr(fn, "type_params", None)):
        _fail(fn, "Use a plain function with positional arguments")
    message, params, ctx = actual
    if ctx.arg in {"min", "max", "bytes", "len"}:
        _fail(ctx, "Reserved context name")
    static._annotation(fn.returns, "bytes")
    static._annotation(ctx.annotation, "DelegateCtx")
    program = _Program(ctx.arg, interpreted)
    for arg, ref in [(message, "_message"), (params, "_params")]:
        static._annotation(arg.annotation, "bytes")
        program.bind(arg, arg.arg, "bytes", ref)
    runtime = embedded._VM if interpreted else static._HELPERS
    entry = """fn process_message(_message: &[u8], _params: &[u8],
        ctx: &mut DelegateCtx, _origin: Option<MessageOrigin>,
    ) -> Option<Vec<u8>> {
"""
    return ("#![allow(unused_parens)]\n" + _hooks.delegate(True) + runtime
            + entry + program.block(fn.body) + "\n}\n")
