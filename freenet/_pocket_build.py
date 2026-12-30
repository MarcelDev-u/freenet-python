"""Build the PocketPy guest and keep its runtime in the local cache."""

from hashlib import sha256
from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.request import urlopen


_VERSION = "2.2.1"
_ZIG = "0.14.1"
_RELEASE = ("https://github.com/pocketpy/pocketpy/releases/download/v"
            + _VERSION)
_HASHES = {
    "pocketpy.c":
        "195e4401002afd4ff15d8ece0632bfc6695079e9813baf26f4842b7b8ac3bdd2",
    "pocketpy.h":
        "4a761b5891bcdb88a4caba735e05a830ea7db1579e5facd398c155796a0e80a4",
}
_FLAGS = ("-target", "wasm32-wasi", "-Oz", "-std=gnu11", "-DNDEBUG",
          "-fno-fast-math", "-ffp-contract=off",
          "-Wno-deprecated-declarations",
          "-DPK_ENABLE_OS=0", "-DPK_ENABLE_DETERMINISM=1")
_LIBS = ("libc.a", "libcompiler_rt.a")


def _zig() -> str:
    binary = os.getenv("FREENET_ZIG")
    if not binary:
        spec = find_spec("ziglang")
        if spec and spec.origin:
            name = "zig.exe" if os.name == "nt" else "zig"
            binary = str(Path(spec.origin).with_name(name))
    path = shutil.which(binary or "zig")
    if not path or subprocess.check_output(
            [path, "version"], text=True).strip() != _ZIG:
        raise ValueError(f"Install freenet-async[wasm] or set FREENET_ZIG "
                         f"to Zig {_ZIG}")
    return str(Path(path).resolve())


def _source(root: Path, name: str) -> bytes:
    local = os.getenv("FREENET_POCKETPY_DIR")
    path = (Path(local) if local else root) / name
    download = not local and not path.exists()
    if download:
        with urlopen(f"{_RELEASE}/{name}", timeout=30) as response:
            data = response.read(2 ** 21)
    else:
        data = path.read_bytes()
    if sha256(data).hexdigest() != _HASHES[name]:
        raise ValueError(f"Incorrect SHA-256 for PocketPy {_VERSION} {path}")
    if download:
        with TemporaryDirectory(dir=root) as tmp:
            staged = Path(tmp) / name
            staged.write_bytes(data)
            staged.replace(path)
    return data


def _guest(source: bytes) -> bytes:
    # vmath and array2d need the raw memory interface from stdc.
    for name in (b"stdc", b"vmath", b"array2d", b"random", b"time"):
        line = b"    pk__add_module_" + name + b"();"
        if source.count(line) != 1:
            raise ValueError(f"Unexpected PocketPy registration for {name!r}")
        source = source.replace(line, b"")
    # Use the built-in zero clock when the VM reads the time internally.
    if source.count(b"#ifndef __circle__") != 1:
        raise ValueError("Unexpected PocketPy clock implementation")
    return source.replace(b"#ifndef __circle__", b"#if 0")


def _build(zig: str, dest: Path, source: bytes, header: bytes) -> None:
    with TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        stage = work / "runtime"
        stage.mkdir()
        cache = work / "zig"
        env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(cache))
        (work / "main.c").write_text("int main(void){return 0;}")
        # A link step makes Zig compile the two WASI archives we need.
        subprocess.run([zig, "cc", "-target", "wasm32-wasi", "-Oz", "main.c",
                        "-o", "main.wasm"], cwd=work, env=env, check=True)
        for name in _LIBS:
            paths = list((cache / "o").glob("*/" + name))
            if len(paths) != 1:
                raise ValueError(f"Expected one Zig archive for {name}")
            shutil.copyfile(paths[0], stage / name)
        (work / "pocketpy.h").write_bytes(header)
        (work / "pocketpy.c").write_bytes(source)
        subprocess.run([zig, "cc", *_FLAGS, "-c", "pocketpy.c",
                        "-o", "runtime/pocketpy.o"], cwd=work, env=env,
                       check=True)
        try:
            stage.rename(dest)
        except OSError:
            # Another build can publish the same complete directory first.
            if not dest.is_dir():
                raise


def objects(directory: Path, bridge: str) -> list[Path]:
    """Compile the bridge in a private directory for this build."""
    zig = _zig()
    base = os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache"
    root = Path(base).resolve() / "freenet-async" / "pocketpy" / _VERSION
    root.mkdir(parents=True, exist_ok=True)
    source = _guest(_source(root, "pocketpy.c"))
    header = _source(root, "pocketpy.h")
    key = sha256(repr((_ZIG, _FLAGS)).encode() + source + header)
    runtime = root / key.hexdigest()
    if not runtime.is_dir():
        _build(zig, runtime, source, header)
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pocketpy.h").write_bytes(header)
    (directory / "bridge.c").write_text(bridge, encoding="utf-8")
    env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(directory / "zig"))
    subprocess.run([zig, "cc", *_FLAGS, "-c", "bridge.c", "-o", "bridge.o"],
                   cwd=directory, env=env, check=True)
    return [directory / "bridge.o", runtime / "pocketpy.o",
            *(runtime / name for name in _LIBS)]
