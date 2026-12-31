"""Translate the schema annotations that PocketPy cannot inspect."""

from __future__ import annotations

import ast
from importlib.util import resolve_name


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _schema(node: ast.expr, units: set[str]) -> str:
    def child(item: ast.expr) -> str:
        return _schema(item, units)

    def single(item: ast.expr) -> str:
        # A trailing comma makes the subscript a tuple in the syntax tree.
        if isinstance(item, ast.Tuple) and len(item.elts) == 1:
            item = item.elts[0]
        return child(item)

    def optional(item: ast.expr) -> str:
        inner = child(item)
        if inner in units or inner.startswith(("('option',", "('wrapped',")):
            raise ValueError("Use Option for each nested bincode option")
        return f"('option', {inner})"

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return child(ast.parse(node.value, mode="eval").body)
    if isinstance(node, (ast.Name, ast.Attribute)):
        if _name(node) in ("int", "float"):
            raise ValueError("Specify a bincode numeric width")
        return ast.unparse(node)
    if (isinstance(node, ast.Call) and _name(node.func) == "type"
            and len(node.args) == 1 and isinstance(node.args[0], ast.Constant)
            and node.args[0].value is None):
        return "type(None)"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        for first, last in ((node.left, node.right), (node.right, node.left)):
            if isinstance(last, ast.Constant) and last.value is None:
                return optional(first)
    if isinstance(node, ast.Subscript):
        name = _name(node.value)
        arg = node.slice
        if name == "Optional":
            return optional(arg)
        if name == "Option":
            return f"('wrapped', {single(arg)})"
        if name in ("list", "List"):
            return f"('list', {single(arg)}, None)"
        if name in ("tuple", "Tuple"):
            fields = arg.elts if isinstance(arg, ast.Tuple) else [arg]
            items = ", ".join(map(child, fields))
            return f"('tuple', [{items}])"
        if isinstance(arg, ast.Tuple):
            if len(arg.elts) == 2:
                left, right = arg.elts
                if name in ("dict", "Dict"):
                    return f"('map', {child(left)}, {child(right)})"
                if name == "Annotated" and isinstance(right, ast.Call):
                    tag = _name(right.func)
                    if tag == "Fixed" and len(right.args) == 1:
                        n = ast.literal_eval(right.args[0])
                        if type(n) is int and 0 <= n < 2**31:
                            if _name(left) == "bytes":
                                return f"('bytes', {n})"
                            if (isinstance(left, ast.Subscript)
                                    and _name(left.value) in ("list", "List")):
                                return f"('list', {single(left.slice)}, {n})"
                    if tag == "Variants" and right.args:
                        types = ", ".join(map(child, right.args))
                        return f"('variants', [{types}])"
    raise ValueError(f"Unsupported bincode schema: {ast.unparse(node)}")


def _references(node: ast.AST):
    if isinstance(node, (ast.Name, ast.Attribute)):
        yield ast.unparse(node)
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield from _references(ast.parse(node.value, mode="eval").body)
    else:
        for child in ast.iter_child_nodes(node):
            yield from _references(child)


def _imports(tree: ast.Module | ast.FunctionDef,
             package: str) -> dict[str, str]:
    bindings = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            path = "." * node.level + (node.module or "")
            origin = resolve_name(path, package)
            for alias in node.names:
                key = alias.asname or alias.name
                bindings[key] = origin + "." + alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.partition(".")[0]
                if alias.asname:
                    bindings[alias.asname] = alias.name
                else:
                    bindings[root] = root
    return bindings


def _encoders(tree: ast.Module) -> set[str]:
    names = {"BincodeEncoder", "JsonEncoder"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in (
                "freenet", "freenet.serde"):
            for alias in node.names:
                if alias.name in names and alias.asname:
                    names.add(alias.asname)
    return names


def _resolve(module: str, ref: str, imports: dict[str, str]):
    root, sep, rest = ref.partition(".")
    if root not in imports:
        return module, ref
    target, _, name = (imports[root] + sep + rest).rpartition(".")
    return target, name


def _roots(node: ast.AST, module: str, package: str,
           encoders: set[str], local: dict[str, str]):
    if isinstance(node, ast.FunctionDef):
        local = local | _imports(node, package)
    if isinstance(node, ast.Call) and _name(node.func) in encoders:
        args = node.args[:1] + [kw.value for kw in node.keywords
                                if kw.arg == "schema"]
        for arg in args:
            for ref in _references(arg):
                yield _resolve(module, ref, local)
    for child in ast.iter_child_nodes(node):
        yield from _roots(child, module, package, encoders, local)


def records(
    modules: dict[str, tuple[ast.Module, bool]],
) -> dict[str, set[str]]:
    """Follow encoder arguments through imports and record annotations."""
    classes: dict[tuple[str, str], ast.ClassDef | ast.Assign] = {}
    imports = {}
    pending: list[tuple[str, str]] = []
    selected: dict[str, set[str]] = {}
    for module, (tree, is_package) in modules.items():
        package = module if is_package else module.rpartition(".")[0]
        imports[module] = _imports(tree, package)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                classes[module, node.name] = node
            elif (isinstance(node, ast.Assign)
                  and isinstance(node.value, (ast.Name, ast.Attribute))):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        classes[module, target.id] = node
        pending.extend(_roots(tree, module, package, _encoders(tree), {}))

    seen = set()
    while pending:
        module, ref = pending.pop()
        if (module, ref) in seen:
            continue
        seen.add((module, ref))
        origin = _resolve(module, ref, imports.get(module, {}))
        if origin != (module, ref):
            pending.append(origin)
            continue
        record = classes.get((module, ref))
        if isinstance(record, ast.Assign):
            pending.append((module, ast.unparse(record.value)))
        elif isinstance(record, ast.ClassDef):
            selected.setdefault(module, set()).add(ref)
            for field in record.body:
                if isinstance(field, ast.AnnAssign):
                    pending.extend((module, name) for name in
                                   _references(field.annotation))
    return selected


class _Lower(ast.NodeTransformer):
    def __init__(self, selected: set[str]):
        self.selected = selected

    def visit_Module(self, node):
        self.encoders = _encoders(node)
        self.units = {"type(None)"}
        for item in node.body:
            if (isinstance(item, (ast.Assign, ast.AnnAssign))
                    and item.value and ast.unparse(item.value) in self.units):
                targets = (item.targets if isinstance(item, ast.Assign)
                           else [item.target])
                self.units.update(_name(t) for t in targets)
        return self.generic_visit(node)

    def visit_ImportFrom(self, node):
        for name in node.names:
            if name.asname and name.asname != name.name and (
                    {name.name, name.asname} & {"Option", "Optional"}):
                raise ValueError("Use Option and Optional without aliases")
        if node.module == "typing":
            node.names = [n for n in node.names if n.name != "Annotated"]
            return node if node.names else None
        return node

    def visit_Call(self, node):
        if _name(node.func) in self.encoders:
            if node.args:
                plan = _schema(node.args[0], self.units)
                node.args[0] = ast.parse(plan, mode="eval").body
            for kw in node.keywords:
                if kw.arg == "schema":
                    plan = _schema(kw.value, self.units)
                    kw.value = ast.parse(plan, mode="eval").body
            return node
        return self.generic_visit(node)

    def visit_ClassDef(self, node):
        self.generic_visit(node)
        name = node.name
        if name not in self.selected:
            return node
        if any(isinstance(dec, ast.Call) and _name(dec.func) == "dataclass"
               for dec in node.decorator_list):
            raise ValueError("Use @dataclass without arguments in PocketPy")
        if any(_name(b) == "Enum" for b in node.bases):
            names = []
            for index, item in enumerate(node.body):
                if isinstance(item, ast.AnnAssign) and item.value is not None:
                    # PocketPy only needs the value of an enum member.
                    item = ast.copy_location(
                        ast.Assign([item.target], item.value), item)
                    node.body[index] = item
                if isinstance(item, ast.Assign):
                    target, = item.targets
                    if not isinstance(target, ast.Name):
                        raise ValueError("Assign one enum member at a time")
                    key = target.id
                    if key.startswith("__") and key.endswith("__"):
                        continue
                    # PocketPy skips all names that start with an underscore.
                    if key.startswith("_"):
                        raise ValueError("Use public enum members in PocketPy")
                    names.append(key)
            members = [f"{name}.{key}" for key in names]
            plan = f"('enum', [{', '.join(members)}], {names!r})"
        elif any(_name(dec) == "dataclass" for dec in node.decorator_list):
            fields = []
            aliases = {}
            names_seen = set()
            prefix = name.lstrip("_")
            for item in node.body:
                if isinstance(item, ast.AnnAssign):
                    if not item.simple:
                        raise ValueError("Use a simple name for each field")
                    key = _name(item.target)
                    if key == "_sdk_schema":
                        raise ValueError("Reserved field name: _sdk_schema")
                    schema = _schema(item.annotation, self.units)
                    fields.append(f"({key!r}, {schema})")
                    # CPython adds the class name to private fields.
                    if prefix and key.startswith("__") and not key.endswith(
                            "__"):
                        aliases[key] = "_" + prefix + key
                    wire_name = aliases.get(key, key)
                    if wire_name in names_seen:
                        raise ValueError(f"Duplicate field: {wire_name}")
                    names_seen.add(wire_name)
                    item.annotation = ast.Name(id="object", ctx=ast.Load())
            plan = f"('record', [{', '.join(fields)}], {aliases!r})"
        else:
            return node
        metadata = ast.parse(f"{name}._sdk_schema = {plan}").body[0]
        return [node, metadata]


def lower(source: str, selected: set[str] | None = None) -> str:
    """Generate field metadata without importing the user's module."""
    markers: tuple[str, ...] = (
        "BincodeEncoder", "JsonEncoder",
        "freenet.serde", "from freenet import serde",
    )
    if not selected and not any(t in source for t in markers):
        return source
    tree = ast.parse(source)
    if selected is None:
        selected = records({"": (tree, False)}).get("", set())
    tree = _Lower(selected).visit(tree)
    return ast.unparse(tree) + "\n"


def entry(code: str, kind: str, source: str, *, force=False) -> str:
    lowered = lower(source)
    if not force and lowered == source:
        return code
    marks = "#"
    while '"' + marks in lowered:
        marks += "#"
    if len(marks) > 255:
        raise ValueError("Cannot quote the bincode entry source")
    return code.replace(f'include_str!("../{kind}.py")',
                        f'r{marks}"{lowered}"{marks}')


CHECK = """
#[no_mangle]
unsafe extern "C" fn sdk_utf8(text: *const u8, size: usize) -> i32 {
    // PocketPy keeps these bytes alive until this call returns.
    let bytes = std::slice::from_raw_parts(text, size);
    std::str::from_utf8(bytes).is_ok() as i32
}
"""


NATIVE = """
extern int sdk_utf8(const unsigned char *, unsigned);
static bool codec_string(int argc, py_StackRef argv) {
    if (argc != 1 || !py_istype(py_arg(0), tp_bytes))
        return TypeError("Expected bytes");
    int n;
    unsigned char *data = py_tobytes(py_arg(0), &n);
    if (n && !sdk_utf8(data, n)) return ValueError("Invalid UTF-8");
    py_newstrv(py_retval(), (c11_sv){(const char *)data, n});
    return true;
}

static bool codec_float(int argc, py_StackRef argv) {
    if (argc != 2 || !py_isint(py_arg(1))) return ValueError("Float size");
    int64_t n = py_toint(py_arg(1));
    if (n != 4 && n != 8) return ValueError("Float size");
    if (py_isfloat(py_arg(0))) {
        double d = py_tofloat(py_arg(0));
        float f = (float)d;
        if (n == 4 && __builtin_isfinite(d) && !__builtin_isfinite(f))
            return ValueError("Float overflow");
        unsigned char *out = py_newbytes(py_retval(), n);
        if (n == 4) memcpy(out, &f, 4);
        else memcpy(out, &d, 8);
    } else {
        if (!py_istype(py_arg(0), tp_bytes)) return TypeError("Float");
        int size;
        unsigned char *data = py_tobytes(py_arg(0), &size);
        if (size != n) return ValueError("Invalid float");
        float f;
        double d;
        if (n == 4) { memcpy(&f, data, 4); d = f; }
        else memcpy(&d, data, 8);
        py_newfloat(py_retval(), d);
    }
    return true;
}
"""

SETUP = """
    py_Ref codec = py_newmodule("_sdk_bincode");
    py_bindfunc(codec, "convert", codec_float);
    py_bindfunc(codec, "text", codec_string);
"""
