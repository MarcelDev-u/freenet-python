"""Translate explicit contract errors without evaluating user code."""

import ast


NAMES = {"InvalidUpdate", "InvalidState", "InvalidDelta", "Deser", "Other"}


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
    if (name not in {"InvalidUpdate", "Deser", "Other"} or len(call.args) != 1
            or not isinstance(call.args[0], ast.Constant)
            or not isinstance(call.args[0].value, str)):
        raise ValueError(f"Check the error arguments for {name}")
    message = call.args[0].value.encode()
    # Numeric byte literals cannot inject Rust source into the wrapper.
    reason = f"String::from_utf8_lossy(&{list(message)}).into_owned()"
    if name == "InvalidUpdate":
        return f"ContractError::InvalidUpdateWithInfo {{ reason: {reason} }}"
    return f"ContractError::{name}({reason})"
