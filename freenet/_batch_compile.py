"""Compile batch control flow and pass expressions to the chosen backend."""

from __future__ import annotations

import ast
from copy import deepcopy
from typing import NoReturn

from . import _batch, _hooks, _rejection


DISPATCH = """
        let result = update_batch(&state, &updates, params)
            .ok_or(ContractError::InvalidUpdate)??;
        if let Some(next) = &result.new_state {
            if validate(next, params) != Some(true) {
                return Err(ContractError::InvalidUpdate);
            }
        }
        Ok(result)
"""


_RUNTIME = """
#[allow(dead_code)]
#[derive(Clone, Copy)]
struct Change<'a> {
    related_to: Option<&'a [u8]>,
    state: Option<&'a [u8]>,
    delta: Option<&'a [u8]>,
}

fn view<'a>(item: &'a UpdateData<'static>) -> Option<Change<'a>> {
    use UpdateData::*;
    let (related_to, state, delta) = match item {
        State(s) => (None, Some(s), None),
        Delta(d) => (None, None, Some(d)),
        StateAndDelta { state, delta } => (None, Some(state), Some(delta)),
        RelatedState { related_to, state } =>
            (Some(related_to), Some(state), None),
        RelatedDelta { related_to, delta } =>
            (Some(related_to), None, Some(delta)),
        RelatedStateAndDelta { related_to, state, delta } =>
            (Some(related_to), Some(state), Some(delta)),
        _ => return None,
    };
    Some(Change {
        related_to: related_to.map(|key| key.as_bytes()),
        state: state.map(|s| &s[..]),
        delta: delta.map(|d| &d[..]),
    })
}

#[allow(dead_code)]
fn request(keys: &[(&[u8], bool)]) -> Option<Vec<RelatedContract>> {
    let mut result = Vec::new();
    let mut indices = std::collections::BTreeMap::new();
    for &(key, subscribe) in keys {
        let id: [u8; 32] = key.try_into().ok()?;
        let i = *indices.entry(id).or_insert_with(|| {
            result.push(RelatedContract {
                contract_instance_id: ContractInstanceId::new(id),
                mode: RelatedMode::StateOnce,
            });
            result.len() - 1
        });
        if subscribe { result[i].mode = RelatedMode::StateThenSubscribe; }
    }
    Some(result)
}

#[allow(unused_parens, unused_mut, unused_variables,
        unused_assignments, unreachable_code)]
fn update_batch(
    state: &[u8], updates: &[UpdateData<'static>], params: &[u8],
) -> Option<Result<UpdateModification<'static>, ContractError>> {
"""


def parse(source: str, kind: str) -> tuple[ast.Module, bool]:
    tree = ast.parse(source)
    marker = _hooks.take_marker(tree, kind)
    if kind == "contract" and _batch.enabled(tree):
        reserved = _rejection.NAMES | {"requires"}
        for node in tree.body.copy():
            if (isinstance(node, ast.ImportFrom) and not node.level
                    and node.module == "freenet.guest"):
                if any(a.asname or a.name not in reserved for a in node.names):
                    raise ValueError("Use direct guest hook imports")
                tree.body.remove(node)
    return tree, marker


def _fail(node: ast.AST, reason: str) -> NoReturn:
    raise ValueError(f"Line {getattr(node, 'lineno', 1)}: {reason}")


def _name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


class _Fields(ast.NodeTransformer):
    """Replace update fields with typed inputs for one expression."""

    def __init__(self, batch: str, item: str):
        self.batch = batch
        self.item = item
        self.inputs: dict[str, tuple[str, str]] = {}

    def add(self, node: ast.expr, kind: str, code: str) -> ast.Name:
        name = f"@{len(self.inputs)}"
        self.inputs[name] = kind, code
        return ast.copy_location(ast.Name(id=name, ctx=ast.Load()), node)

    def change(self, value: ast.expr) -> str:
        if _name(value, self.item):
            return "change"
        elif (isinstance(value, ast.Subscript)
              and _name(value.value, self.batch)):
            try:
                index = ast.literal_eval(value.slice)
            except ValueError:
                _fail(value, "Use a constant batch index")
            if type(index) is not int or abs(index) > 2**31 - 1:
                _fail(value, "Invalid batch index")
            pos = (str(index) if index >= 0 else
                   f"updates.len().checked_sub({-index})?")
            return f"updates.get({pos})?"
        _fail(value, "Select a field from a batch item")

    def field(self, node: ast.Attribute) -> str:
        change = self.change(node.value)
        ref = "item" if change == "change" else f"view({change})?"
        if node.attr not in {"related_to", "state", "delta"}:
            _fail(node, "Unknown update field")
        return f"{ref}.{node.attr}"

    def visit_Attribute(self, node):
        return self.add(node, "optional", self.field(node))

    def visit_Call(self, node):
        if (_name(node.func, "len") and not node.keywords
                and len(node.args) == 1 and _name(node.args[0], self.batch)):
            return self.add(node, "int", "(updates.len() as i64)")
        if (isinstance(node.func, ast.Attribute)
                and not node.args and not node.keywords):
            ref = self.change(node.func.value)
            if node.func.attr == "size":
                return self.add(node, "int", f"({ref}.size() as i64)")
            if node.func.attr == "unwrap_delta":
                # Reject a wrong variant before Rust can panic.
                code = (f"(match {ref} {{ UpdateData::Delta(d) => "
                        "Some(&d[..]), _ => None })?")
                return self.add(node, "bytes", code)
        return self.generic_visit(node)

    def visit_Name(self, node):
        if node.id == self.batch:
            return self.add(node, "bool", "(!updates.is_empty())")
        return node

    def visit_Compare(self, node):
        if len(node.ops) != 1:
            return self.generic_visit(node)
        left, right = node.left, node.comparators[0]
        if isinstance(right, ast.Attribute):
            left, right = right, left
        if not isinstance(left, ast.Attribute):
            return self.generic_visit(node)
        op = node.ops[0]
        ref = self.field(left)
        if isinstance(right, ast.Constant) and right.value is None:
            method = "is_some" if isinstance(op, (ast.IsNot, ast.NotEq)) \
                else "is_none"
            if isinstance(op, (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)):
                return self.add(node, "bool", f"{ref}.{method}()")
        if isinstance(op, (ast.Eq, ast.NotEq)):
            if isinstance(right, ast.Attribute):
                cmp = "==" if isinstance(op, ast.Eq) else "!="
                code = f"({ref} {cmp} {self.field(right)})"
                return self.add(node, "bool", code)
            present = self.add(node, "bool", f"{ref}.is_some()")
            equal = ast.Compare(self.visit(left), [ast.Eq()],
                                [self.visit(right)])
            check = ast.BoolOp(ast.And(), [present, equal])
            if isinstance(op, ast.NotEq):
                return ast.UnaryOp(ast.Not(), check)
            return check
        return self.generic_visit(node)


_TYPES = {"bytes": bytes, "int": int, "bool": bool, "optional": bytes}


class _Program:
    def __init__(self, batch: str, interpreted: bool):
        self.batch = batch
        self.item = ""
        self.interpreted = interpreted
        self.env: dict[str, tuple[str, str]] = {}

    def expression(self, node: ast.expr) -> tuple[str, str]:
        from . import embedded, static

        fields = _Fields(self.batch, self.item)
        expr = ast.fix_missing_locations(fields.visit(deepcopy(node)))
        env = self.env | fields.inputs
        if not self.interpreted:
            compiler = static._Function()
            for name, (kind, ref) in env.items():
                compiler.env[name] = (("bytes", f"{ref}?")
                                      if kind == "optional" else (kind, ref))
            return compiler._expr(expr)

        used = {n.id for n in ast.walk(expr) if isinstance(n, ast.Name)}
        names = {}
        values = []
        for name, (kind, ref) in env.items():
            if name in used:
                names[name] = _TYPES[kind]
                value = {
                    "bytes": f"Data(Cow::Borrowed({ref}))",
                    "int": f"Number({ref})",
                    "bool": f"Bool({ref})",
                    "optional": f"{ref}.map(|s| Data(Cow::Borrowed(s)))"
                                ".unwrap_or(Absent)",
                }[kind]
                # An index in an untaken branch must not stop the VM.
                if "?" in ref:
                    value = f"(|| Some({value}))().unwrap_or(Absent)"
                values.append(value)
        if len(values) > 255:
            _fail(node, "Too many inputs in one expression")
        typ, code = embedded._expr(expr, names)
        data = ",".join(map(str, embedded._VERSION + code))
        run = f"run(&[{data}], &[{', '.join(values)}])?"
        if typ is bytes:
            return "bytes", f"{run}.bytes()?.as_slice()"
        if typ is bool:
            return "bool", f"{run}.boolean()?"
        return "int", (f"match {run} {{ Number(n) => n, "
                       "_ => return None }")

    def expect(self, node: ast.expr, kind: str) -> str:
        actual, code = self.expression(node)
        if actual != kind:
            _fail(node, f"Expected {kind}, got {actual}")
        return code

    def requests(self, call: ast.Call) -> str:
        if (not call.args or len(call.keywords) > 1
                or any(k.arg != "subscribe" for k in call.keywords)):
            _fail(call, "Supply at least one key and optionally subscribe")
        default = (self.expect(call.keywords[0].value, "bool")
                   if call.keywords else "false")
        pairs = []
        for arg in call.args:
            mode = default
            if isinstance(arg, ast.Tuple) and len(arg.elts) == 2:
                arg, flag = arg.elts
                mode = self.expect(flag, "bool")
            pairs.append(f"({self.expect(arg, 'bytes')}, {mode})")
        return ("return Some(UpdateModification::requires(request(&["
                + ", ".join(pairs) + "])?));")

    def check(self, node: ast.AST, name: str):
        if name in _rejection.NAMES | {self.batch, self.item, "len", "min",
                                       "max", "bytes", "requires"}:
            _fail(node, f"Reserved name {name}")

    def assign(self, node: ast.Assign) -> str:
        if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            _fail(node, "Assign to one local variable")
        name = node.targets[0].id
        self.check(node, name)
        kind, code = self.expression(node.value)
        if kind == "bytes":
            code = f"({code}).to_vec()"
        if name in self.env:
            previous, ref = self.env[name]
            if previous != kind or not ref.startswith("_v"):
                _fail(node, "Keep local types fixed and arguments unchanged")
            return f"{ref.removesuffix('.as_slice()')} = {code};"
        target = f"_v{len(self.env)}"
        self.env[name] = kind, target + (".as_slice()" if kind == "bytes"
                                         else "")
        return f"let mut {target} = {code};"

    def block(self, body: list[ast.stmt]) -> str:
        outer = self.env.copy()
        lines = []
        for stmt in body:
            if isinstance(stmt, ast.Assign):
                lines.append(self.assign(stmt))
            elif (isinstance(stmt, ast.AugAssign)
                  and isinstance(stmt.target, ast.Name)):
                operation = ast.BinOp(stmt.target, stmt.op, stmt.value)
                assign = ast.Assign([stmt.target], operation)
                lines.append(self.assign(ast.copy_location(assign, stmt)))
            elif isinstance(stmt, ast.If):
                condition = self.expect(stmt.test, "bool")
                lines.append(f"if {condition} {{ {self.block(stmt.body)} }}")
                if stmt.orelse:
                    lines.append(f"else {{ {self.block(stmt.orelse)} }}")
            elif isinstance(stmt, ast.For):
                if (self.item or stmt.orelse
                        or not _name(stmt.iter, self.batch)
                        or not isinstance(stmt.target, ast.Name)
                        or stmt.target.id in self.env):
                    _fail(stmt, "Use a single loop over the update batch")
                self.check(stmt, stmt.target.id)
                self.item = stmt.target.id
                lines.append("for change in updates {"
                             "let item = view(change)?;"
                             + self.block(stmt.body) + "}")
                self.item = ""
            elif self.item and isinstance(stmt, (ast.Break, ast.Continue)):
                lines.append("break;" if isinstance(stmt, ast.Break)
                             else "continue;")
            elif isinstance(stmt, ast.Return) and stmt.value is not None:
                value = stmt.value
                if isinstance(value, ast.Call) and _name(value.func,
                                                         "requires"):
                    lines.append(self.requests(value))
                else:
                    data = self.expect(value, "bytes")
                    lines.append("return Some(Ok(UpdateModification::valid("
                                 f"State::from(({data}).to_vec()))));")
            elif isinstance(stmt, ast.Raise):
                lines.append(f"return Some(Err({_rejection.rust(stmt)}));")
            else:
                _fail(stmt, "Unsupported batch statement")
        self.env = outer
        return "\n".join(lines)


def emit(fn: ast.FunctionDef, *, interpreted: bool) -> str:
    args = fn.args
    actual = args.posonlyargs + args.args
    if (len(actual) not in (2, 3) or args.kwonlyargs or args.defaults
            or args.vararg or args.kwarg or fn.decorator_list
            or getattr(fn, "type_params", None)
            or len({a.arg for a in actual}) != len(actual)):
        _fail(fn, "Use update_batch(state, updates[, parameters])")
    if not isinstance(fn.body[-1], (ast.Return, ast.Raise)):
        _fail(fn, "End update_batch with a return or raise")
    program = _Program(actual[1].arg, interpreted)
    if program.batch in _rejection.NAMES | {"min", "max", "bytes", "len",
                                            "requires"}:
        _fail(fn, "Choose another name for the batch")
    setup = ""
    written = {n.id for n in ast.walk(fn)
               if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    for i, arg in enumerate(actual):
        if i != 1:
            program.check(arg, arg.arg)
            ref = "state" if i == 0 else "params"
            if arg.arg in written:
                setup += f"let mut _var{i} = {ref}.to_vec();\n"
                ref = f"_var{i}.as_slice()"
            program.env[arg.arg] = "bytes", ref
    return _RUNTIME + setup + program.block(fn.body) + "\n}\n"
