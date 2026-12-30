"""Translate the schema annotations that PocketPy cannot inspect."""

from __future__ import annotations

import ast


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _schema(node: ast.expr, units: set[str]) -> str:
    def child(item: ast.expr) -> str:
        return _schema(item, units)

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
            return f"('wrapped', {child(arg)})"
        if name in ("list", "List"):
            return f"('list', {child(arg)}, None)"
        if isinstance(arg, ast.Tuple):
            if name in ("tuple", "Tuple"):
                items = ", ".join(map(child, arg.elts))
                return f"('tuple', [{items}])"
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
                                return f"('list', {child(left.slice)}, {n})"
                    if tag == "Variants" and right.args:
                        types = ", ".join(map(child, right.args))
                        return f"('variants', [{types}])"
    raise ValueError(f"Unsupported bincode schema: {ast.unparse(node)}")


class _Lower(ast.NodeTransformer):
    def visit_Module(self, node):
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
        if _name(node.func) in ("BincodeEncoder", "JsonEncoder"):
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
        if any(isinstance(dec, ast.Call) and _name(dec.func) == "dataclass"
               for dec in node.decorator_list):
            raise ValueError("Use @dataclass without arguments in PocketPy")
        if any(_name(b) == "Enum" for b in node.bases):
            members = [f"{name}.{x.targets[0].id}" for x in node.body
                       if isinstance(x, ast.Assign)
                       and isinstance(x.targets[0], ast.Name)]
            plan = f"('enum', [{', '.join(members)}])"
        elif any(_name(dec) == "dataclass" for dec in node.decorator_list):
            fields = []
            for item in node.body:
                if isinstance(item, ast.AnnAssign):
                    schema = _schema(item.annotation, self.units)
                    fields.append(f"({_name(item.target)!r}, {schema})")
                    item.annotation = ast.Name(id="object", ctx=ast.Load())
            plan = f"('record', [{', '.join(fields)}])"
        else:
            return node
        metadata = ast.parse(f"{name}._sdk_schema = {plan}").body[0]
        return [node, metadata]


def lower(source: str, shared: bool = False) -> str:
    """Generate field metadata without importing the user's module."""
    markers: tuple[str, ...] = (
        "BincodeEncoder", "JsonEncoder",
        "freenet.serde", "from freenet import serde",
    )
    if shared:
        markers += ("dataclass", "Enum")
    if not any(t in source for t in markers):
        return source
    tree = _Lower().visit(ast.parse(source))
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
