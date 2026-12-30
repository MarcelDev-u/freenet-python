"""Prepare module-level typing guards for PocketPy."""

import ast
from collections import deque


def _bindings(node: ast.AST):
    if isinstance(node, ast.alias):
        yield node.asname or node.name.partition(".")[0]
    elif isinstance(node, (ast.ClassDef, ast.FunctionDef,
                           ast.AsyncFunctionDef)):
        # Local variables do not hide module-level imports.
        yield node.name
    elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        yield node.id
    elif (isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING"
          and not isinstance(node.ctx, ast.Load)):
        yield "*"
    else:
        for child in ast.iter_child_nodes(node):
            yield from _bindings(child)


def runtime(source: str) -> str:
    """Keep runtime branches and leave annotation syntax for the codec."""
    if "__future__" not in source and "TYPE_CHECKING" not in source:
        return source
    tree = ast.parse(source)
    guards: dict[str, str] = {}
    body: list[ast.stmt] = []
    changed = False
    pending = deque(tree.body)
    while pending:
        stmt = pending.popleft()
        if (isinstance(stmt, ast.ImportFrom) and not stmt.level
                and stmt.module == "__future__"):
            if any(a.name != "annotations" for a in stmt.names):
                raise ValueError("PocketPy cannot import __future__")
            changed = True
            continue
        if isinstance(stmt, ast.If) and guards:
            test = stmt.test
            branch = stmt.orelse
            if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
                test = test.operand
                branch = stmt.body
            if ast.unparse(test) in guards.values():
                pending.extendleft(reversed(branch))
                changed = True
                continue
        body.append(stmt)

        # A local binding can hide an earlier import.
        if guards:
            for name in _bindings(stmt):
                if name == "*":
                    guards.clear()
                guards.pop(name, None)
        if isinstance(stmt, ast.Import):
            for item in stmt.names:
                if item.name == "typing":
                    name = item.asname or item.name
                    guards[name] = name + ".TYPE_CHECKING"
        if (isinstance(stmt, ast.ImportFrom) and not stmt.level
                and stmt.module == "typing"):
            for item in stmt.names:
                if item.name == "TYPE_CHECKING":
                    name = item.asname or item.name
                    guards[name] = name
    if not changed:
        return source
    tree.body = body
    return ast.unparse(tree) + "\n"
