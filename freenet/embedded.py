"""Compile a restricted Python syntax for a small interpreter in WASM."""

import ast
from pathlib import Path
from struct import pack

from . import _batch, _batch_compile, _delegate_host, _hooks, _imports, wasm
from . import _rejection


_HOOKS = _hooks.SIGNATURES
_COMPARE = {
    ast.Eq: 10, ast.NotEq: 11, ast.Lt: 12, ast.LtE: 13,
    ast.Gt: 14, ast.GtE: 15,
}
_VERSION = b"FP\x01"


def _branch(condition: bytes, yes: bytes, no: bytes) -> bytes:
    lengths = pack("<II", len(yes), len(no))
    return b"\x11" + condition + lengths + yes + no


def _expr(node: ast.expr, names: dict[str, type], depth: int = 0):
    """Emit a typed prefix expression. Reject unsupported nodes."""
    if depth >= 32:
        raise ValueError("Expression depth exceeds 32")

    def emit(child):
        return _expr(child, names, depth + 1)

    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id], bytes([1, list(names).index(node.id)])
    if isinstance(node, ast.Constant):
        value = node.value
        if type(value) is bytes:
            return bytes, pack("<BI", 2, len(value)) + value
        if type(value) is int and 0 <= value < 2**63:
            return int, pack("<Bq", 3, value)
        if type(value) is bool:
            return bool, bytes([4, value])
    if isinstance(node, ast.Subscript):
        target, data = emit(node.value)
        index, pos = emit(node.slice)
        if target is bytes and index is int:
            return int, b"\x06" + data + pos
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.keywords:
            raise ValueError("Use positional arguments")
        func = node.func.id
        args = node.args
        if func == "len" and len(args) == 1:
            kind, data = emit(args[0])
            if kind is bytes:
                return int, b"\x05" + data
        if func in ("max", "min") and len(args) == 2:
            a, x = emit(args[0])
            b, y = emit(args[1])
            if a is b:
                return a, bytes([8 if func == "max" else 9]) + x + y
        if func == "bytes" and len(args) == 1:
            items = args[0]
            if isinstance(items, (ast.List, ast.Tuple)):
                entries = [emit(item) for item in items.elts]
                if all(t is int for t, _ in entries):
                    body = b"".join(code for _, code in entries)
                    return bytes, pack("<BI", 18, len(entries)) + body
    if isinstance(node, ast.BinOp):
        a, x = emit(node.left)
        b, y = emit(node.right)
        if isinstance(node.op, ast.Add) and a is b and a in (bytes, int):
            return a, b"\x07" + x + y
        operators = {ast.Sub: 19, ast.Mult: 20, ast.BitAnd: 21,
                     ast.BitOr: 22, ast.BitXor: 23}
        if type(node.op) in operators and a is int and b is int:
            return int, bytes([operators[type(node.op)]]) + x + y
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        a, x = emit(node.left)
        b, y = emit(node.comparators[0])
        op = _COMPARE.get(type(node.ops[0]))
        if op and a is b:
            return bool, bytes([op]) + x + y
    if isinstance(node, ast.UnaryOp):
        kind, data = emit(node.operand)
        if isinstance(node.op, ast.Not) and kind is bool:
            return bool, b"\x10" + data
        if isinstance(node.op, ast.USub) and kind is int:
            return int, b"\x13" + pack("<Bq", 3, 0) + data
    if isinstance(node, ast.IfExp):
        check, condition = emit(node.test)
        a, yes = emit(node.body)
        b, no = emit(node.orelse)
        if check is bool and a is b:
            return a, _branch(condition, yes, no)
    if isinstance(node, ast.BoolOp) and len(node.values) == 2:
        a, x = emit(node.values[0])
        b, y = emit(node.values[1])
        if a is bool and b is bool:
            if isinstance(node.op, ast.And):
                return bool, _branch(x, y, b"\x04\x00")
            return bool, _branch(x, b"\x04\x01", y)
    raise ValueError(f"Unsupported expression or types on line {node.lineno}")


def _annotation(node: ast.expr | None, expected: type) -> None:
    if node is not None:
        if not isinstance(node, ast.Name) or node.id != expected.__name__:
            raise ValueError(f"Expected a {expected.__name__} annotation")


def _compile(source: str, kind: str, *,
             root: Path = Path(".")) -> dict[str, bytes]:
    if kind not in _HOOKS:
        raise ValueError("Select contract or delegate")
    if not isinstance(source, str) or len(source.encode()) > 65536:
        raise ValueError("Supply at most 65536 bytes of Python text")
    try:
        tree, marker = _batch_compile.parse(source, kind)
        tree = _imports.resolve(_rejection.imports(tree, kind), root)
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Invalid Python source") from exc
    if sum(1 for _ in ast.walk(tree)) > 512:
        raise ValueError("The program exceeds 512 syntax nodes")
    if kind == "delegate":
        host = _delegate_host.translate(tree, interpreted=True)
        if host is not None:
            return {"lib.rs": host.encode()}
    hooks = _batch.signatures(tree, kind)
    result: dict[str, bytes] = {}
    if marker:
        result["update_validates"] = b""
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name not in hooks:
            raise ValueError("Only hook definitions are allowed")
        if fn.name in result:
            raise ValueError(f"Duplicate hook {fn.name}")
        if fn.name == "update_batch":
            batch = _batch_compile.emit(fn, interpreted=True)
            result[fn.name] = batch.encode()
            continue
        args = fn.args
        actual = args.posonlyargs + args.args
        expected = (*hooks[fn.name], "parameters")
        if (len(actual) not in (len(expected), len(expected) - 1)
                or args.defaults or args.kwonlyargs or args.vararg
                or args.kwarg or fn.decorator_list
                or getattr(fn, "type_params", None)):
            raise ValueError(f"Invalid arguments for {fn.name}")
        names: dict[str, type] = {}
        for arg, key in zip(actual, expected):
            if arg.arg in names or arg.arg in {"len", "max", "min", "bytes"}:
                raise ValueError("Duplicate or reserved argument")
            kind_type = bool if key == "delta" else bytes
            _annotation(arg.annotation, kind_type)
            names[arg.arg] = kind_type
        result_type = bool if fn.name in _hooks.PREDICATES else bytes
        _annotation(fn.returns, result_type)
        if _hooks.rust_stub(fn):
            # Bytecode always starts with the version. An empty value
            # selects the Rust module without a bytecode file.
            result[fn.name] = b""
            continue
        guard = ""
        if kind == "contract":
            for test, error in _rejection.guards(fn):
                if test is None:
                    guard += f"return reject({error});"
                    break
                flag, check = _expr(test, names)
                if flag is not bool:
                    raise ValueError("A rejection guard needs a boolean")
                data = list(_VERSION + check)
                guard += (f"if run(&{data}, &args)?.boolean()? "
                          f"{{ return reject({error}); }}\n")
            if guard:
                result["guard:" + fn.name] = guard.encode()
                if isinstance(fn.body[0], ast.Raise):
                    result[fn.name] = _VERSION
                    continue
        if (len(fn.body) != 1 or not isinstance(fn.body[0], ast.Return)
                or fn.body[0].value is None):
            raise ValueError(f"Use one return expression in {fn.name}")
        output, code = _expr(fn.body[0].value, names)
        if output is not result_type:
            raise ValueError(f"Incorrect return type for {fn.name}")
        result[fn.name] = _VERSION + code
    missing = hooks.keys() - result.keys() - _hooks.RELATED.keys()
    if missing:
        raise ValueError("Missing hooks: " + ", ".join(sorted(missing)))
    return result


def _entry(name: str, inputs: tuple[str, ...], guards=b"") -> str:
    entry = "process_message" if name == "process" else name
    signature = []
    args = []
    for arg in (*inputs, "parameters"):
        if arg == "delta":
            signature.append("delta: bool")
            args.append("Bool(delta)")
        else:
            signature.append(f"{arg}: &[u8]")
            args.append(f"Data(Cow::Borrowed({arg}))")
    out = "bool" if name in _hooks.PREDICATES else "Vec<u8>"
    extract = "boolean" if name in _hooks.PREDICATES else "bytes"
    return f"""
fn {entry}({', '.join(signature)}) -> Option<{out}> {{
    let args = [{', '.join(args)}];
    {guards.decode()}
    run(include_bytes!("{name}.bin"), &args)?.{extract}()
}}
"""


def _write(path: Path, kind: str, programs: dict[str, bytes]) -> None:
    if "lib.rs" in programs:
        target = path / "src/lib.rs"
        if not target.exists() or target.read_bytes() != programs["lib.rs"]:
            target.write_bytes(programs["lib.rs"])
        return
    batch = programs.get("update_batch")
    wrapper = _hooks.DELEGATE
    if kind == "contract":
        wrapper = _hooks.contract(
            programs, update=_batch_compile.DISPATCH if batch else "",
            marker="update_validates" in programs)
    glue = "".join(
        _entry(k, v, programs.get("guard:" + k, b"")) if programs[k]
        else _hooks.rust_hook(k)
        for k, v in _HOOKS[kind].items() if k in programs
    )
    files = {f"{k}.bin": code for k, code in programs.items()
             if code and k in _HOOKS[kind]}
    runtime = _VM if files or batch else ""
    if batch:
        glue += batch.decode()
    files["lib.rs"] = (wrapper + runtime + glue).encode()
    for name, data in files.items():
        dest = path / "src" / name
        if not dest.exists() or dest.read_bytes() != data:
            dest.write_bytes(data)


def create(directory: str | Path, source: str, kind: str = "contract") -> Path:
    """Create a WASM project that runs Python expression bytecode."""
    programs = _compile(source, kind)
    path = wasm.create(directory, kind)
    (path / ".freenet-backend").write_text("embedded\n", encoding="utf-8")
    (path / f"{kind}.py").write_text(source, encoding="utf-8")
    _write(path, kind, programs)
    return path


def prepare(directory: str | Path, *, root: Path | None = None):
    """Compile the Python file again before a build."""
    path = Path(directory)
    kinds = [k for k in _HOOKS if (path / f"{k}.py").is_file()]
    if len(kinds) != 1:
        raise ValueError("Supply either contract.py or delegate.py")
    kind = kinds[0]
    source = (path / f"{kind}.py").read_text(encoding="utf-8")
    _write(path, kind, _compile(source, kind, root=root or path))


_VM = r'''
use std::borrow::Cow;
use Value::*;

#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
enum Value<'a> {
    Data(Cow<'a, [u8]>),
    Number(i64),
    Bool(bool),
    #[allow(dead_code)]
    Absent,
}

impl Value<'_> {
    fn boolean(self) -> Option<bool> {
        if let Bool(x) = self { Some(x) } else { None }
    }

    fn bytes(self) -> Option<Vec<u8>> {
        if let Data(x) = self { Some(x.into_owned()) } else { None }
    }
}

fn take<'a>(code: &mut &'a [u8], n: usize) -> Option<&'a [u8]> {
    let head = code.get(..n)?;
    *code = code.get(n..)?;
    Some(head)
}

fn size(code: &mut &[u8]) -> Option<usize> {
    Some(u32::from_le_bytes(take(code, 4)?.try_into().ok()?) as usize)
}

struct Vm<'a> {
    args: &'a [Value<'a>],
    budget: usize,
}

impl<'a> Vm<'a> {
    fn eval(&mut self, pc: &mut &'a [u8], depth: u8) -> Option<Value<'a>> {
        let next = depth.checked_sub(1)?;
        let op = *take(pc, 1)?.first()?;
        match op {
            1 => self.args.get(*take(pc, 1)?.first()? as usize)
                .filter(|v| !matches!(v, Absent)).cloned(),
            2 => {
                let n = size(pc)?;
                Some(Data(Cow::Borrowed(take(pc, n)?)))
            }
            3 => Some(Number(i64::from_le_bytes(
                take(pc, 8)?.try_into().ok()?
            ))),
            4 => Some(Bool(*take(pc, 1)?.first()? != 0)),
            5 => match self.eval(pc, next)? {
                Data(x) => Some(Number(x.len() as i64)),
                _ => None,
            },
            6 => {
                let Data(x) = self.eval(pc, next)? else { return None };
                let Number(i) = self.eval(pc, next)? else { return None };
                let index = if i < 0 { x.len() as i64 + i } else { i };
                Some(Number(*x.get(usize::try_from(index).ok()?)? as i64))
            }
            7..=15 | 19..=23 => {
                let x = self.eval(pc, next)?;
                let y = self.eval(pc, next)?;
                if std::mem::discriminant(&x) != std::mem::discriminant(&y) {
                    return None;
                }
                Some(match op {
                    7 => match (x, y) {
                        (Number(a), Number(b)) => Number(a.checked_add(b)?),
                        (Data(a), Data(b)) => {
                            let n = a.len().checked_add(b.len())?;
                            self.budget = self.budget.checked_sub(n)?;
                            let mut out = Vec::new();
                            out.try_reserve_exact(n).ok()?;
                            out.extend_from_slice(&a);
                            out.extend_from_slice(&b);
                            Data(Cow::Owned(out))
                        }
                        _ => return None,
                    },
                    8 => x.max(y),
                    9 => x.min(y),
                    10 => Bool(x == y),
                    11 => Bool(x != y),
                    12 => Bool(x < y),
                    13 => Bool(x <= y),
                    14 => Bool(x > y),
                    15 => Bool(x >= y),
                    _ => {
                        let (Number(a), Number(b)) = (x, y) else {
                            return None;
                        };
                        Number(match op {
                            19 => a.checked_sub(b)?,
                            20 => a.checked_mul(b)?,
                            21 => a & b,
                            22 => a | b,
                            23 => a ^ b,
                            _ => return None,
                        })
                    }
                })
            }
            16 => Some(Bool(!self.eval(pc, next)?.boolean()?)),
            17 => {
                let cond = self.eval(pc, next)?.boolean()?;
                let yes = size(pc)?;
                let no = size(pc)?;
                let a = take(pc, yes)?;
                let b = take(pc, no)?;
                let mut branch = if cond { a } else { b };
                let result = self.eval(&mut branch, next)?;
                if branch.is_empty() { Some(result) } else { None }
            }
            18 => {
                let n = size(pc)?;
                self.budget = self.budget.checked_sub(n)?;
                let mut out = Vec::new();
                out.try_reserve_exact(n).ok()?;
                for _ in 0..n {
                    let Number(x) = self.eval(pc, next)? else {
                        return None;
                    };
                    out.push(u8::try_from(x).ok()?);
                }
                Some(Data(Cow::Owned(out)))
            }
            _ => None,
        }
    }
}

fn run<'a>(code: &'a [u8], args: &'a [Value<'a>]) -> Option<Value<'a>> {
    let mut pc = code.strip_prefix(b"FP\x01")?;
    let mut vm = Vm { args, budget: 4 * 1024 * 1024 };
    let result = vm.eval(&mut pc, 64)?;
    if pc.is_empty() { Some(result) } else { None }
}
'''
