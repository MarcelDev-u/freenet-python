"""Resolve direct calls to Python helpers without importing their modules."""

from __future__ import annotations

import ast
from copy import deepcopy
from importlib.machinery import PathFinder
from importlib.util import resolve_name
from pathlib import Path
import sys
import tokenize


_BUILTINS = {"min", "max", "bytes", "len"}
_Import = tuple[str, str | None]
_Symbol = ast.FunctionDef | ast.Constant | _Import | None


def _bindings(node: ast.Import | ast.ImportFrom, package: str):
    for item in node.names:
        if isinstance(node, ast.Import):
            name = item.asname or item.name.split(".")[0]
            yield name, (item.name if item.asname else name, None)
        else:
            module = "." * node.level + (node.module or "")
            if node.level:
                if not package:
                    raise ValueError("Use absolute imports in the entry file")
                module = resolve_name(module, package)
            yield item.asname or item.name, (module, item.name)


class _Library:
    def __init__(self, root: Path):
        self.paths = [str(root), *sys.path]
        self.modules: dict[str, dict[str, _Symbol]] = {}
        self.remaining = 4096

    def load(self, module: str):
        if module in self.modules:
            return self.modules[module]
        paths = self.paths
        parts = module.split(".")
        for i in range(len(parts)):
            spec = PathFinder.find_spec(".".join(parts[:i + 1]), paths)
            if spec is None:
                raise ValueError(f"Cannot find {module}. Install the package "
                                 "in this Python environment or supply a "
                                 "local .py file.")
            paths = list(spec.submodule_search_locations or ())
            if not paths and i + 1 < len(parts):
                raise ValueError(f"Expected a package in {module}")
        if not spec or not spec.origin or not spec.origin.endswith(".py"):
            raise ValueError(f"{module} needs .py source. Native extensions "
                             "need a WASM build.")
        path = Path(spec.origin)
        if path.stat().st_size > 2**20 or len(self.modules) >= 64:
            raise ValueError(f"Dependency limit exceeded at {module}")
        with tokenize.open(path) as file:
            body = ast.parse(file.read(), str(path)).body
        package = module if paths else module.rpartition(".")[0]
        symbols: dict[str, _Symbol] = {}
        for node in body:
            if isinstance(node, ast.FunctionDef):
                symbols[node.name] = node
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                symbols.update(_bindings(node, package))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                value = node.value
                for target in ast.walk(node):
                    if (isinstance(target, ast.Name)
                            and isinstance(target.ctx, ast.Store)):
                        symbols[target.id] = (
                            value if isinstance(value, ast.Constant)
                            else None
                        )
        self.modules[module] = symbols
        return symbols

    def expand(self, module: str, name: str, args: list[ast.expr],
               stack: tuple[str, ...]) -> ast.expr:
        key = f"{module}.{name}"
        if key in stack or len(stack) >= 24:
            raise ValueError(f"Recursive or deep helper call at {key}")
        symbols = self.load(module)
        fn = symbols.get(name)
        if isinstance(fn, tuple) and fn[1]:
            return self.expand(fn[0], fn[1], args, (*stack, key))
        if not isinstance(fn, ast.FunctionDef):
            raise ValueError(f"Cannot find a Python function for {key}")
        params = fn.args
        names = [p.arg for p in params.posonlyargs + params.args]
        body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
        if (fn.decorator_list or params.defaults or params.kwonlyargs
                or params.vararg or params.kwarg or len(body) != 1
                or not isinstance(body[0], ast.Return) or not body[0].value):
            raise ValueError(f"{key} must have plain positional parameters "
                             "and one return expression")
        if len(args) != len(names):
            raise ValueError(f"{key} expects {len(names)} arguments")
        if not all(isinstance(a, (ast.Name, ast.Constant)) for a in args):
            raise ValueError(f"Pass names or literals to {key} so the "
                             "compiler can substitute arguments safely")
        expr = body[0].value
        self.remaining -= sum(1 for _ in ast.walk(expr))
        if self.remaining < 0:
            raise ValueError(f"Helper expansion limit exceeded at {key}")
        scope = _Calls(self, module, symbols, (*stack, key))
        scope.parameters = dict(zip(names, args))
        return scope.visit(deepcopy(expr))


class _Calls(ast.NodeTransformer):
    def __init__(self, library, module, symbols, stack=()) -> None:
        self.library = library
        self.module = module
        self.symbols = symbols
        self.stack = stack
        self.parameters: dict[str, ast.expr] = {}
        self.used: set[str] = set()
        self.bound: set[str] = set()

    def visit_FunctionDef(self, node):
        args = node.args.posonlyargs + node.args.args
        self.bound = {a.arg for a in args}
        return self.generic_visit(node)

    def visit_Assign(self, node):
        self.generic_visit(node)
        self.bound.update(t.id for t in node.targets
                          if isinstance(t, ast.Name))
        return node

    def visit_If(self, node):
        # Host hooks can return early. Branch locals end with the block.
        outer = self.bound.copy()
        self.generic_visit(node)
        self.bound = outer
        return node

    def visit_Name(self, node):
        if not self.stack:
            return node
        if node.id in self.parameters:
            return self.parameters[node.id]
        value = self.symbols.get(node.id)
        if isinstance(value, ast.Constant):
            return value
        raise ValueError(f"{self.stack[-1]} uses the unsupported global "
                         f"{node.id}")

    def visit_Call(self, node):
        target = node.func
        attrs = []
        while isinstance(target, ast.Attribute):
            attrs.append(target.attr)
            target = target.value
        if not isinstance(target, ast.Name):
            return self.generic_visit(node)
        name = target.id
        if name in self.parameters:
            raise ValueError("A helper cannot call a parameter")
        if name not in self.symbols:
            if self.stack and name in _BUILTINS and not attrs:
                node.args = [self.visit(a) for a in node.args]
                if node.keywords:
                    raise ValueError("Use positional arguments")
                return node
            return self.generic_visit(node)
        self.used.add(name)
        binding = self.symbols[name]
        if isinstance(binding, ast.FunctionDef):
            module, member = self.module, name
        elif isinstance(binding, tuple):
            module, member = binding
        else:
            raise ValueError(f"Expected a function for {name}")
        if attrs and member is None:
            member = attrs.pop(0)
            module = ".".join([module, *reversed(attrs)])
        elif attrs or not member:
            raise ValueError(f"Call a function from {module}")
        if node.keywords:
            raise ValueError(f"Use positional arguments for {member}")
        # A helper can ignore an argument. Check it before substitution.
        if not self.stack:
            for arg in node.args:
                if isinstance(arg, ast.Name) and arg.id not in self.bound:
                    raise ValueError(f"Line {arg.lineno}: Unknown {arg.id}")
                if isinstance(arg, ast.Constant) and type(arg.value) not in (
                        int, bytes, bool):
                    raise ValueError(f"Line {arg.lineno}: Invalid literal")
        args = [self.visit(a) for a in node.args]
        return self.library.expand(module, member, args, self.stack)


def resolve(tree: ast.Module, root: Path) -> ast.Module:
    """Replace imported helper calls with their return expressions."""
    imports: dict[str, _Import] = {}
    lines = {}
    hooks: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if hooks:
                raise ValueError("Put imports before the hooks")
            for name, binding in _bindings(node, ""):
                if name in imports or name in _BUILTINS or name == "*":
                    raise ValueError(f"Invalid import name {name}")
                lines[name] = node.lineno
                imports[name] = binding
        else:
            hooks.append(node)
    if not imports:
        return tree
    tree.body = hooks
    for part in ast.walk(tree):
        if ((isinstance(part, ast.arg) and part.arg in imports)
                or (isinstance(part, ast.FunctionDef) and part.name in imports)
                or (isinstance(part, ast.Name)
                    and isinstance(part.ctx, ast.Store)
                    and part.id in imports)):
            raise ValueError("Do not reuse an imported name")
    calls = _Calls(_Library(root), "", imports)
    calls.visit(tree)
    unused = imports.keys() - calls.used
    if unused:
        name = sorted(unused)[0]
        raise ValueError(f"Line {lines[name]}: Remove unused import {name}")
    return tree
