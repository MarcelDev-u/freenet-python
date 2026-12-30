"""Inspect function imports without running a WASM module."""

from typing import NamedTuple

from .manifest import _size


class HostImport(NamedTuple):
    module: str
    name: str


def _delegate(group: str, name: str) -> HostImport:
    return HostImport("freenet_delegate_" + group, "__frnt__delegate__" + name)


DECLARED_HOST_IMPORTS = (
    HostImport("freenet_contract_io", "__frnt__fill_buffer"),
    _delegate("contracts", "get_contract_state"),
    _delegate("contracts", "get_contract_state_len"),
    _delegate("ctx", "ctx_len"),
    _delegate("ctx", "ctx_read"),
    _delegate("ctx", "ctx_write"),
    _delegate("management", "create_delegate"),
    _delegate("secrets", "get_secret"),
    _delegate("secrets", "get_secret_len"),
    _delegate("secrets", "has_secret"),
    _delegate("secrets", "list_secrets"),
    _delegate("secrets", "list_secrets_len"),
    _delegate("secrets", "remove_secret"),
    _delegate("secrets", "set_secret"),
    HostImport("freenet_log", "__frnt__logger__info"),
    HostImport("freenet_rand", "__frnt__rand__rand_bytes"),
    HostImport("freenet_time", "__frnt__time__utc_now"),
)


def _name(code: bytes, pos: int, end: int) -> tuple[str, int]:
    size, pos = _size(code, pos, end)
    if pos + size > end:
        raise ValueError("Truncated WASM import name")
    return code[pos:pos + size].decode(), pos + size


def inspect_imports(code: bytes) -> tuple[HostImport, ...]:
    """Read the function names in a raw Freenet WASM module."""
    if not code.startswith(b"\0asm\1\0\0\0"):
        raise ValueError("Expected raw WASM")
    imports = []
    found = False
    pos = 8
    while pos < len(code):
        section = code[pos]
        size, start = _size(code, pos + 1, len(code))
        pos = start + size
        if pos > len(code):
            raise ValueError("Truncated WASM section")
        if section != 2:
            continue
        if found:
            raise ValueError("Duplicate WASM import section")
        found = True
        count, start = _size(code, start, pos)
        for _ in range(count):
            module, start = _name(code, start, pos)
            name, start = _name(code, start, pos)
            if start == pos or code[start] != 0:
                raise ValueError("Expected a WASM function import")
            _, start = _size(code, start + 1, pos)
            imports.append(HostImport(module, name))
        if start != pos:
            raise ValueError("Unexpected data after WASM imports")
    return tuple(imports)
