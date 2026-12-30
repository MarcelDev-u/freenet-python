"""Translate explicit contract errors without evaluating user code."""

import ast


_REASONS = {"InvalidUpdate", "InvalidUpdateWithInfo", "Deser", "Other"}
NAMES = _REASONS | {"InvalidState", "InvalidDelta"}


def rust(stmt: ast.Raise) -> str:
    """Return a freenet-stdlib ContractError expression."""
    call = stmt.exc
    if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
            or call.func.id not in NAMES or call.keywords or stmt.cause):
        raise ValueError(f"Unsupported contract error on line {stmt.lineno}")
    name = call.func.id
    if not call.args and name in {"InvalidDelta", "InvalidState",
                                  "InvalidUpdate"}:
        return f"ContractError::{name}"
    if (name not in _REASONS or len(call.args) != 1
            or not isinstance(call.args[0], ast.Constant)
            or not isinstance(call.args[0].value, str)):
        raise ValueError(f"Check the error arguments for {name}")
    message = call.args[0].value.encode()
    if name == "InvalidUpdate" and not message:
        return "ContractError::InvalidUpdate"
    # Numeric byte literals cannot inject Rust source into the wrapper.
    reason = f"String::from_utf8_lossy(&{list(message)}).into_owned()"
    if name in {"InvalidUpdate", "InvalidUpdateWithInfo"}:
        return f"ContractError::InvalidUpdateWithInfo {{ reason: {reason} }}"
    return f"ContractError::{name}({reason})"


def imports(tree: ast.Module, kind: str) -> ast.Module:
    names = (NAMES if kind == "contract" else
             {"DelegateError", "DelegateDeser"})
    if kind in {"contract", "delegate"}:
        for node in tree.body:
            if (isinstance(node, ast.ImportFrom) and not node.level
                    and node.module == "freenet.guest"):
                node.names = [a for a in node.names
                              if a.name not in names or a.asname]
        tree.body = [node for node in tree.body
                     if not isinstance(node, ast.ImportFrom) or node.names]
    return tree


def guards(fn: ast.FunctionDef):
    """Separate leading rejections from the normal return path."""
    while fn.body:
        stmt = fn.body[0]
        if isinstance(stmt, ast.Raise) and len(fn.body) == 1:
            yield None, rust(stmt)
            return
        if (not isinstance(stmt, ast.If) or stmt.orelse
                or len(stmt.body) != 1 or not isinstance(stmt.body[0],
                                                         ast.Raise)):
            break
        yield stmt.test, rust(stmt.body[0])
        fn.body.pop(0)
    if not fn.body:
        raise ValueError(f"Add a return after the guards in {fn.name}")
