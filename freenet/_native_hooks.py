"""Compile local, freestanding C or C++ hooks for Python WASM projects."""

from collections.abc import Iterator
from contextlib import contextmanager
from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import _hooks


def _compiler(cpp: bool) -> list[str]:
    clang = os.environ.get("FREENET_CLANG")
    zig = os.environ.get("FREENET_ZIG")
    if clang and zig:
        raise ValueError("Select FREENET_ZIG or FREENET_CLANG")
    if not clang:
        zig = zig or shutil.which("zig")
        if zig or find_spec("ziglang") is not None:
            prefix = [zig] if zig else [sys.executable, "-m", "ziglang"]
            return prefix + ["c++" if cpp else "cc", "-target",
                             "wasm32-freestanding"]
    clang = clang or shutil.which("clang")
    if not clang:
        raise ValueError("Choose a WASM compiler with FREENET_ZIG or "
                         "FREENET_CLANG")
    return [clang, "--target=wasm32-unknown-unknown"]


def _bindings(name: str, inputs: tuple[str, ...]) -> tuple[str, str]:
    """Generate matching declarations for one hook on both sides."""
    signature, native, prototype, values = [], [], [], []
    for arg in (*inputs, "parameters"):
        if arg == "delta":
            signature.append("delta: bool")
            native.append("delta: i32")
            prototype.append("int32_t delta")
            values.append("i32::from(delta)")
        else:
            signature.append(f"{arg}: &[u8]")
            native.append(f"{arg}: *const u8, {arg}_len: usize")
            prototype.append(f"const uint8_t *{arg}, size_t {arg}_len")
            values.append(f"{arg}.as_ptr(), {arg}.len()")
    arguments = ", ".join(values)
    symbol = "freenet_" + name
    entry = "process_message" if name == "process" else name
    if name in _hooks.PREDICATES:
        result = "bool"
        body = f"Some(unsafe {{ {symbol}({arguments}) }} == 1)"
    else:
        result = "Vec<u8>"
        native.append("out: *mut u8, capacity: usize")
        prototype.append("uint8_t *out, size_t capacity")
        body = f"""let call = |out, capacity| unsafe {{
        {symbol}({arguments}, out, capacity)
    }};
    let size = usize::try_from(call(std::ptr::null_mut(), 0)).ok()?;
    if size > 52428800 {{ return None; }}
    let mut output = Vec::new();
    output.try_reserve_exact(size).ok()?;
    output.resize(size, 0);
    if size != 0 && call(output.as_mut_ptr(), size) != size as i32 {{
        return None;
    }}
    Some(output)"""
    header = f"int32_t {symbol}({', '.join(prototype)});"
    rust = f"""extern "C" {{
    fn {symbol}({', '.join(native)}) -> i32;
}}

fn {entry}({', '.join(signature)}) -> Option<{result}> {{
    {body}
}}
"""
    return header, rust


def _compile(source: Path, header: Path, output: Path) -> None:
    cpp = source.suffix == ".cpp"
    args = _compiler(cpp)
    if cpp:
        args += ["-std=c++17", "-fno-exceptions", "-fno-rtti",
                 "-fno-threadsafe-statics", "-nostdinc++"]
    else:
        args.append("-std=c11")
    args += ["-ffreestanding", "-fno-stack-protector", "-fvisibility=hidden",
             "-O2", "-include", str(header), "-c", str(source),
             "-o", str(output)]
    subprocess.run(args, check=True)


@contextmanager
def prepare(project: Path) -> Iterator[list[Path]]:
    """Keep local source files intact and discard all temporary objects."""
    src = project.resolve() / "src"
    lib = src / "lib.rs"
    if not lib.is_file():
        yield []
        return
    original = lib.read_text(encoding="utf-8")
    generated = original
    headers = []
    sources = []
    for hooks in _hooks.SIGNATURES.values():
        for name, inputs in hooks.items():
            stub = _hooks.rust_hook(name)
            if stub not in original:
                continue
            candidates = [src / f"{name}.{ext}" for ext in ("c", "cpp", "rs")]
            found = [p for p in candidates if p.exists()]
            if len(found) != 1 or not found[0].is_file():
                raise ValueError(f"Choose one .c, .cpp or .rs file for {name}")
            if found[0].suffix == ".rs":
                continue
            prototype, rust = _bindings(name, inputs)
            generated = generated.replace(stub, rust)
            headers.append(prototype)
            sources.append(found[0])
    if not sources:
        yield []
        return
    helpers = src / "native"
    sources.extend(sorted(p for p in helpers.glob("*")
                          if p.suffix in (".c", ".cpp")))
    with TemporaryDirectory() as tmp:
        header = Path(tmp) / "hooks.h"
        header.write_text(
            "#include <stdint.h>\n#include <stddef.h>\n"
            "#ifdef __cplusplus\nextern \"C\" {\n#endif\n"
            + "\n".join(headers) + "\n#ifdef __cplusplus\n}\n#endif\n",
            encoding="utf-8",
        )
        objects = []
        for i, source in enumerate(sources):
            obj = Path(tmp) / f"hook{i}.o"
            _compile(source, header, obj)
            objects.append(obj)
        try:
            lib.write_text(generated, encoding="utf-8")
            yield objects
        finally:
            lib.write_text(original, encoding="utf-8")
