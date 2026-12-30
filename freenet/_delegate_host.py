"""Generate DelegateCtx calls and compile arguments with each backend."""

from __future__ import annotations

import ast
from typing import NoReturn

from . import _delegate_events as events, _hooks


_CREATE = ("ctx.create_delegate({0}, {1}, ({2}).try_into().ok()?, "
           "({3}).try_into().ok()?)")


# Each entry specifies the result, argument count and Rust expression.
_CALLS = {
    "log": ("bool", 1, "{{ freenet_stdlib::log::info("
            "std::str::from_utf8({0}).ok()?); true }}"),
    "now_ns": ("int", 0, "freenet_stdlib::time::now().timestamp_nanos_opt()?"),
    "now_ms": ("int", 0, "freenet_stdlib::time::now().timestamp_millis()"),
    "random_bytes": ("bytes", 1, """{{
        let n = usize::try_from({0}).ok()?;
        let mut bytes = Vec::new();
        bytes.try_reserve_exact(n).ok()?;
        // Bound the scratch space that the standard library retains.
        while bytes.len() < n {{
            let chunk = (n - bytes.len()).min(65536);
            bytes.extend_from_slice(
                &freenet_stdlib::rand::rand_bytes(chunk as u32));
        }}
        bytes
    }}"""),
    "web_app": ("bytes", 0,
                "match &_origin {{ Some(MessageOrigin::WebApp(id)) => "
                "id.as_bytes().to_vec(), _ => Vec::new() }}"),
    "caller_delegate": ("bytes", 0,
                        "match &_origin {{ Some(MessageOrigin::Delegate(k)) "
                        "=> k.bytes().to_vec(), _ => Vec::new() }}"),
    "read": ("bytes", 0, "ctx.read()"),
    "read_prefix": ("bytes", 1, "{{ let n = u64::try_from({0}).ok()?;"
                    " let cap = n.min(DelegateContext::MAX_SIZE as u64);"
                    " let mut buf = vec![0u8; cap as usize];"
                    " let count = ctx.read_into(&mut buf);"
                    " buf.truncate(count); buf }}"),
    "len": ("int", 0, "ctx.len() as i64"),
    "is_empty": ("bool", 0, "ctx.is_empty()"),
    "write": ("bool", 1, "ctx.write({0})"),
    "clear": ("bool", 0, "ctx.write(&[])"),
    "has_secret": ("bool", 1, "ctx.has_secret({0})"),
    "get_secret_len": ("int", 1, "ctx.get_secret_len({0}).map(|n| n as i64)"),
    "get_secret": ("bytes", 1, "ctx.get_secret({0})"),
    "set_secret": ("bool", 2, "ctx.set_secret({0}, {1})"),
    "remove_secret": ("bool", 1, "ctx.remove_secret({0})"),
    "list_secrets": ("bytes", 1, "encode_secret_key_list("
                     "ctx.list_secrets({0}).iter().map(Vec::as_slice))"),
    "get_contract_state": ("bytes", 1, "ctx.get_contract_state("
                           "({0}).try_into().ok()?)"),
    "create_delegate": ("bytes", 4, "match " + _CREATE + " {{ "
                        "Ok((id, hash)) => [id, hash].concat(), "
                        "Err(code) => return delegate_reject("
                        "DelegateError::Other(format!("
                        '"create_delegate failed ({{code}})"))), }}'),
    "try_create_delegate": ("creation", 4, "match " + _CREATE + " {{ "
                            "Ok((id, hash)) => (0i64, [id, hash].concat()), "
                            "Err(code) => (i64::from(code), Vec::new()), }}"),
}
_OPTIONAL = {"get_contract_state", "get_secret", "get_secret_len"}
_TYPES = {"bytes": bytes, "int": int, "bool": bool}


def _fail(node: ast.AST, reason: str) -> NoReturn:
    raise ValueError(f"Line {getattr(node, 'lineno', 1)}: {reason}")


class _Program:
    """Emit host calls in source order. Keep byte buffers alive in locals."""

    def __init__(self, host: str, interpreted: bool, callbacks: bool):
        self.callbacks = callbacks
        self.calls = _CALLS | events.ACCESSORS if callbacks else _CALLS
        self.host = host
        self.interpreted = interpreted
        self.env: dict[str, tuple[str, str]] = {}
        self.options: dict[str, str] = {}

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

    @staticmethod
    def optional(node: ast.expr) -> bool:
        return (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _OPTIONAL)

    def value(self, node: ast.expr, *, keep=False) -> tuple[str, str]:
        if (isinstance(node, ast.Compare) and len(node.ops) == 1
                and isinstance(node.ops[0], (ast.Is, ast.IsNot))
                and isinstance(node.comparators[0], ast.Constant)
                and node.comparators[0].value is None):
            left = node.left
            if isinstance(left, ast.Name) and left.id in self.options:
                code = self.options[left.id]
            elif self.optional(left):
                _, code = self.value(left, keep=True)
            else:
                _fail(node, "Compare an optional host result with None")
            present = isinstance(node.ops[0], ast.IsNot)
            test = "is_some" if present else "is_none"
            return "bool", f"{code}.{test}()"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func
            if (not isinstance(attr.value, ast.Name)
                    or attr.value.id != self.host
                    or attr.attr not in self.calls):
                _fail(node, "Unknown delegate method")
            kind, count, template = self.calls[attr.attr]
            if node.keywords or len(node.args) != count:
                _fail(node, f"Use {count} positional arguments")
            args = []
            for arg in node.args:
                actual, code = self.expression(arg)
                numeric = attr.attr in {"random_bytes", "read_prefix"}
                expected = "int" if numeric else "bytes"
                if actual != expected:
                    _fail(arg, f"Expected {expected}")
                args.append(code)
            result = template.format(*args)
            if attr.attr in _OPTIONAL and not keep:
                result += "?"
            return kind, result
        kind, code = self.expression(node)
        if kind == "bytes":
            code = f"({code}).to_vec()"
        return kind, code

    def related(self, node: ast.expr) -> str:
        if not isinstance(node, ast.Dict):
            _fail(node, "Use a dictionary of related states")
        pairs = []
        for key, value in zip(node.keys, node.values):
            if key is None:
                _fail(node, "Supply each related ID")
            typ, ident = self.expression(key)
            if typ != "bytes":
                _fail(key, "Use a raw contract ID")
            state = "None"
            if not (isinstance(value, ast.Constant) and value.value is None):
                typ, data = self.expression(value)
                if typ != "bytes":
                    _fail(value, "Supply a state as bytes or None")
                state = f"Some(({data}).to_vec().into())"
            pairs.append(f"(contract_id({ident})?, {state})")
        return "vec![" + ", ".join(pairs) + "]"

    def action(self, node: ast.Call, attr: ast.Attribute) -> str:
        if not isinstance(attr.value, ast.Name) or attr.value.id != self.host:
            _fail(node, "Use a delegate method")
        inputs = node.args
        options: dict[str, ast.expr] = {}
        if attr.attr == "reply" and len(inputs) == 2:
            options["context"] = inputs[1]
            inputs = inputs[:1]
        for kw in node.keywords:
            if (attr.attr not in events.MESSAGES
                    or kw.arg not in ("context", "processed")
                    or kw.arg in options):
                _fail(node, "Check the message options")
            options[kw.arg] = kw.value
        args = []
        for i, arg in enumerate(inputs):
            if attr.attr == "put_contract" and i == 3:
                args.append(self.related(arg))
                continue
            kind, code = self.expression(arg)
            is_id = attr.attr in events.PROMPTS and i == 0
            expected = "int" if is_id else "bytes"
            if kind != expected:
                _fail(arg, f"Expected {expected}")
            args.append(code)
        if attr.attr == "put_contract" and len(args) == 3:
            args.append("vec![]")
        if attr.attr in ("update_contract", "update_related"):
            related = attr.attr == "update_related"
            minimum = 3 if related else 2
            if len(args) not in (minimum, minimum + 1):
                _fail(node, "Supply IDs, state and an optional delta")
            message = events.update(related, args)
        elif attr.attr in events.PROMPTS:
            if len(args) < 2:
                _fail(node, "Supply the request ID and prompt")
            choices = ", ".join(f"ClientResponse::new(({x}).to_vec())"
                                for x in args[2:])
            message = f"{attr.attr}({args[0]}, {args[1]}, vec![{choices}])?"
        else:
            count, template = events.ACTIONS[attr.attr]
            if len(args) != count:
                _fail(node, f"Use {count} positional arguments")
            message = template.format(*args)
        if attr.attr in events.MESSAGES:
            metadata = {"context": 'b""', "processed":
                        "true" if attr.attr == "reply" else "false"}
            for name, value in options.items():
                kind, code = self.expression(value)
                if kind != ("bytes" if name == "context" else "bool"):
                    _fail(value, "Supply context bytes or a Boolean flag")
                metadata[name] = code
            return events.emit(message, **metadata)
        return f"output.push({message}.into());"

    def block(self, body: list[ast.stmt]) -> str:
        lines = []
        for stmt in body[:-1]:
            if isinstance(stmt, ast.If) and not stmt.orelse:
                kind, code = self.value(stmt.test)
                if kind != "bool":
                    _fail(stmt, "Use a Boolean condition")
                saved = self.env.copy()
                options = self.options.copy()
                branch = self.block(stmt.body)
                self.options = options
                self.env = saved
                lines.append(f"if {code} {{ {branch} }}")
            elif (self.callbacks and isinstance(stmt, ast.Expr)
                  and isinstance(stmt.value, ast.Call)
                  and isinstance(stmt.value.func, ast.Attribute)
                  and stmt.value.func.attr in events.METHODS):
                lines.append(self.action(stmt.value, stmt.value.func))
            elif (isinstance(stmt, ast.Expr)
                  and isinstance(stmt.value, ast.Call)
                  and isinstance(stmt.value.func, ast.Attribute)
                  and stmt.value.func.attr in {"write", "clear", "set_secret",
                                               "remove_secret", "log"}):
                _, code = self.value(stmt.value)
                lines.append(f"if !{code} {{ return None; }}")
            elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                target = stmt.targets[0]
                kind, code = self.value(stmt.value, keep=True)
                local = f"_v{len(self.env)}"
                if kind == "creation":
                    if (not isinstance(target, ast.Tuple)
                            or len(target.elts) != 2
                            or not isinstance(target.elts[0], ast.Name)
                            or not isinstance(target.elts[1], ast.Name)):
                        _fail(stmt, "Assign the status and the delegate key")
                    status, key = target.elts[0].id, target.elts[1].id
                    self.bind(stmt, status, "int", local)
                    self.bind(stmt, key, "bytes", local + "_key.as_slice()")
                    lines.append(f"let ({local}, {local}_key) = {code};")
                    continue
                if not isinstance(target, ast.Name):
                    _fail(stmt, "Assign one name")
                name = target.id
                if self.optional(stmt.value):
                    self.options[name] = local
                    ref = local + (".as_deref()?" if kind == "bytes" else "?")
                else:
                    ref = local + ".as_slice()" if kind == "bytes" else local
                self.bind(stmt, name, kind, ref)
                lines.append(f"let {local} = {code};")
            else:
                _fail(stmt, "Use an assignment, a write or an early return")
        end = body[-1]
        if isinstance(end, ast.Raise):
            call = end.exc
            variants = {"DelegateError": "Other", "DelegateDeser": "Deser"}
            if (not isinstance(call, ast.Call) or end.cause or call.keywords
                    or not isinstance(call.func, ast.Name)
                    or call.func.id not in variants or len(call.args) != 1):
                _fail(end, "Raise DelegateError or DelegateDeser with text")
            reason = call.args[0]
            if (isinstance(reason, ast.Constant)
                    and isinstance(reason.value, str)):
                text = f"&{list(reason.value.encode())}"
            else:
                kind, text = self.expression(reason)
                if kind != "bytes":
                    _fail(reason, "Supply text or UTF-8 bytes")
            variant = variants[call.func.id]
            lines.append(f"return delegate_reject(DelegateError::{variant}("
                         f"std::str::from_utf8({text}).ok()?.to_owned()));")
            return "\n".join(lines)
        if (self.callbacks and isinstance(end, ast.Return)
                and (end.value is None or isinstance(end.value, ast.Constant)
                     and end.value.value is None)):
            return "\n".join([*lines, "return Some(output);"])
        if not isinstance(end, ast.Return) or end.value is None:
            _fail(end, "End each block with a return value")
        kind, code = self.value(end.value)
        if kind != "bytes":
            _fail(end, "Return bytes")
        if self.callbacks:
            lines.append(f"output.push(ApplicationMessage::new({code})"
                         ".processed(true).into());")
            lines.append("return Some(output);")
        else:
            lines.append(f"return Some({code});")
        return "\n".join(lines)


def translate(tree: ast.Module, *, interpreted: bool) -> str | None:
    """Select the host interface for context and event hooks."""
    from . import embedded, static

    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return None
    fn = tree.body[0]
    args = fn.args
    actual = args.posonlyargs + args.args
    if (fn.name == "process" and len(actual) in (1, 2)
            and any(isinstance(n, ast.Raise) for n in ast.walk(fn))):
        actual.extend([ast.arg(arg="_sdk_params"), ast.arg(arg="_sdk_ctx")]
                      [len(actual) - 1:])
    if fn.name != "process" or len(actual) not in (3, 4):
        return None
    callbacks = len(actual) == 4
    if ((fn.decorator_list and not callbacks) or args.defaults
            or args.kwonlyargs or args.vararg
            or args.kwarg or getattr(fn, "type_params", None)):
        _fail(fn, "Use a plain function with positional arguments")
    message, params, ctx = actual[:3]
    if ctx.arg in {"min", "max", "bytes", "len"}:
        _fail(ctx, "Reserved context name")
    static._annotation(fn.returns, "bytes")
    static._annotation(ctx.annotation, "DelegateCtx")
    program = _Program(ctx.arg, interpreted, callbacks)
    values = [(message, "_input.data" if callbacks else "_message"),
              (params, "_params")]
    if callbacks:
        values.append((actual[3], "_input.kind"))
    for arg, ref in values:
        static._annotation(arg.annotation, "bytes")
        program.bind(arg, arg.arg, "bytes", ref)
    runtime = embedded._VM if interpreted else static._HELPERS
    if callbacks:
        attr = events.manifest(fn.decorator_list)
        return ("#![allow(unused_parens, dead_code, unused_variables)]\n"
                + events.ADAPTER + attr + events.ENTRY
                + program.block(fn.body) + "\n}\n" + runtime)
    entry = """#[allow(unused_variables)]
fn process_message(_message: &[u8], _params: &[u8],
        ctx: &mut DelegateCtx, _origin: Option<MessageOrigin>,
    ) -> Option<Vec<u8>> {
"""
    return ("#![allow(unused_parens)]\n" + _hooks.delegate(True) + runtime
            + entry + program.block(fn.body) + "\n}\n")
