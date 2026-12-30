"""Create and build trusted Rust projects for Freenet."""

from dataclasses import dataclass, field
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from typing import Literal

from . import manifest
from .delegates import DelegateKey
from .wire import ContractKey

DelegateManifest = manifest.DelegateManifest
inspect_manifest = manifest.inspect_manifest


Backend = Literal["rust", "static", "embedded", "pocketpy"]
Profile = Literal["release", "dev", "size", "speed"]


_CONTRACT = """use freenet_stdlib::prelude::*;

struct Flags;

fn valid(data: &[u8]) -> bool {
    data.len() == 256 && data.iter().all(|&b| b <= 1)
}

#[contract]
impl ContractInterface for Flags {
    fn validate_state(
        _: Parameters<'static>, state: State<'static>,
        _: RelatedContracts<'static>,
    ) -> Result<ValidateResult, ContractError> {
        Ok(if valid(&state) {
            ValidateResult::Valid
        } else {
            ValidateResult::Invalid
        })
    }

    fn update_state(
        _: Parameters<'static>, state: State<'static>,
        updates: Vec<UpdateData<'static>>,
    ) -> Result<UpdateModification<'static>, ContractError> {
        if !valid(&state) {
            return Err(ContractError::InvalidState);
        }
        let mut flags = state.into_bytes();
        for change in updates {
            match change {
                UpdateData::Delta(indices) => {
                    for &index in indices.iter() {
                        flags[index as usize] = 1;
                    }
                }
                UpdateData::State(data)
                | UpdateData::StateAndDelta { state: data, .. }
                    if valid(&data) => {
                    for (dst, src) in flags.iter_mut().zip(data.iter()) {
                        *dst |= *src;
                    }
                }
                _ => return Err(ContractError::InvalidUpdate),
            }
        }
        Ok(UpdateModification::valid(State::from(flags)))
    }

    fn summarize_state(
        _: Parameters<'static>, state: State<'static>,
    ) -> Result<StateSummary<'static>, ContractError> {
        if !valid(&state) {
            return Err(ContractError::InvalidState);
        }
        let mut bits = vec![0u8; 32];
        for (i, flag) in state.iter().enumerate() {
            bits[i / 8] |= flag << (i % 8);
        }
        Ok(StateSummary::from(bits))
    }

    fn get_state_delta(
        _: Parameters<'static>, state: State<'static>,
        summary: StateSummary<'static>,
    ) -> Result<StateDelta<'static>, ContractError> {
        if !valid(&state) {
            return Err(ContractError::InvalidState);
        }
        let mut missing = Vec::new();
        for (i, &flag) in state.iter().enumerate() {
            let byte = summary.get(i / 8).copied().unwrap_or(0);
            if flag == 1 && byte & (1 << (i % 8)) == 0 {
                missing.push(i as u8);
            }
        }
        Ok(StateDelta::from(missing))
    }
}
"""

_DELEGATE = """use freenet_stdlib::prelude::*;

struct Echo;

#[delegate]
impl DelegateInterface for Echo {
    fn process(
        _: &mut DelegateCtx, _: Parameters<'static>,
        _: Option<MessageOrigin>, message: InboundDelegateMsg,
    ) -> Result<Vec<OutboundDelegateMsg>, DelegateError> {
        match message {
            InboundDelegateMsg::ApplicationMessage(msg) => {
                Ok(vec![msg.processed(true).into()])
            }
            _ => Ok(Vec::new()),
        }
    }
}
"""


def _backend(name: str):
    if name not in ("static", "embedded", "pocketpy"):
        raise ValueError("Select static, embedded or pocketpy")
    return import_module(f".{name}", __package__)


def create(directory: str | Path, kind: str = "contract", *,
           backend: Backend = "rust", source: str | None = None) -> Path:
    """Create an editable contract or delegate. Require a new directory."""
    if kind not in ("contract", "delegate"):
        raise ValueError("Select contract or delegate")
    if backend != "rust":
        if backend not in ("static", "embedded", "pocketpy"):
            raise ValueError("Select rust, static, embedded or pocketpy")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Supply Python source text")
        return _backend(backend).create(directory, source, kind)
    if source is not None:
        raise ValueError("Select static, embedded or pocketpy")
    path = Path(directory)
    path.mkdir(parents=True)
    (path / "src").mkdir()
    manifest = f"""[package]
name = "sdk_{kind}"
version = "0.1.0"
edition = "2021"

[lib]
crate-type = ["cdylib"]

[features]
default = ["freenet-main-{kind}"]
freenet-main-{kind} = []
trace = ["freenet-stdlib/trace"]

[dependencies]
freenet-stdlib = {{ version = "=0.12.4", features = ["contract"] }}

[workspace]
"""
    (path / "Cargo.toml").write_text(manifest, encoding="utf-8")
    code = _CONTRACT if kind == "contract" else _DELEGATE
    (path / "src/lib.rs").write_text(code, encoding="utf-8")
    (path / ".gitignore").write_text("/target/\n", encoding="utf-8")
    return path


def _profile_args(profile: Profile) -> list[str]:
    if profile == "release":
        return ["--release"]
    if profile == "dev":
        return ["--profile", "dev", "--config", "profile.dev.debug=false",
                "--config", 'profile.dev.strip="symbols"']
    if profile not in ("size", "speed"):
        raise ValueError("Select release, dev, size or speed")
    name = f"freenet-{profile}"
    args = ["--profile", name]
    level = '"z"' if profile == "size" else "3"
    for setting in ('inherits="release"', 'strip="symbols"', "lto=true",
                    "codegen-units=1", f"opt-level={level}"):
        args.extend(["--config", f"profile.{name}.{setting}"])
    return args


def build(directory: str | Path, *, locked: bool = False,
          profile: Profile = "release") -> bytes:
    """Run Cargo in a trusted project and return its WASM module."""
    options = _profile_args(profile)
    path = Path(directory)
    marker = path / ".freenet-backend"
    if marker.exists():
        name = marker.read_text(encoding="utf-8").strip()
        if name == "pocketpy":
            with TemporaryDirectory() as tmp:
                assets = _backend(name).prepare(path, work=Path(tmp))
                return _cargo(path, options, locked, assets)
        _backend(name).prepare(path)
        from . import _native_hooks

        with _native_hooks.prepare(path) as objects:
            return _cargo(path, options, locked, objects)
    return _cargo(path, options, locked)


def build_file(source: str | Path, *,
               backend: Backend | Literal["auto"] = "static",
               kind: str = "contract", profile: Profile = "release") -> bytes:
    """Build one file. Select auto to allow the PocketPy fallback."""
    options = _profile_args(profile)
    file = Path(source).resolve()
    if file.suffix != ".py":
        raise ValueError("Supply a Python source file with a .py suffix")
    text = file.read_text(encoding="utf-8")
    with TemporaryDirectory() as tmp:
        path = create(Path(tmp) / "project", kind)
        (path / f"{kind}.py").write_text(text, encoding="utf-8")
        selected: str = backend
        assets = None
        try:
            rust = None
            if backend == "auto":
                from . import _auto

                rust = _auto.translate(text, kind, file)
                selected = "static" if rust is not None else "pocketpy"
            if rust is not None:
                (path / "src/lib.rs").write_text(rust, encoding="utf-8")
            else:
                assets = _backend(selected).prepare(path, root=file.parent)
        except (ValueError, SyntaxError) as exc:
            raise ValueError(f"{file} ({selected}): {exc}") from exc
        target = os.environ.get("CARGO_TARGET_DIR")
        if not target:
            base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
            target = str(Path(base) / "freenet-async" / "target")
        options.extend(["--target-dir", str(Path(target).resolve())])
        return _cargo(path, options, False,
                      assets if selected == "pocketpy" else None)


def _module_name(directory: Path, locked: bool) -> str:
    """Keep the original file name in the WebAssembly name section."""
    args = ["cargo", "metadata", "--format-version", "1", "--no-deps"]
    if locked:
        args.append("--locked")
    result = subprocess.run(args, cwd=directory, check=True,
                            stdout=subprocess.PIPE, encoding="utf-8")
    manifest = (directory / "Cargo.toml").resolve()
    names = [
        target["name"]
        for package in json.loads(result.stdout)["packages"]
        if Path(package["manifest_path"]).resolve() == manifest
        for target in package["targets"]
        if "cdylib" in target["crate_types"]
    ]
    if len(names) != 1:
        raise ValueError("Expected one cdylib target in Cargo.toml")
    return names[0] + ".wasm"


def _cargo(directory: Path, options: list[str], locked: bool,
           objects: list[Path] | None = None) -> bytes:
    name = _module_name(directory, locked)
    args = ["cargo", "rustc", *options, "--lib", "--target",
            "wasm32-unknown-unknown"]
    if locked:
        args.append("--locked")
    # Cargo can reuse another project's output for a crate of the same
    # name. A unique link path also keeps the file private until we read it.
    with TemporaryDirectory() as tmp:
        output = Path(tmp).resolve() / name
        args.extend(["--", f"--emit=link={output}"])
        if objects:
            args.append("-Clink-arg=--unresolved-symbols=report-all")
            args.extend(f"-Clink-arg={obj}" for obj in objects)
        subprocess.run(args, cwd=directory, check=True)
        if not output.is_file():
            raise ValueError("Expected one WASM module")
        code = output.read_bytes()
    if not code.startswith(b"\0asm\x01\0\0\0"):
        raise ValueError("Invalid WASM header")
    return code


@dataclass(frozen=True, slots=True)
class WrappedContract:
    """Contract code and parameters with their computed instance key."""

    code: bytes = field(compare=False, repr=False)
    parameters: bytes = field(default=b"", compare=False, repr=False)
    key: ContractKey = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.code, bytes) or not isinstance(
                self.parameters, bytes):
            raise TypeError("Expected bytes for contract code and parameters")
        key = ContractKey.from_code(self.code, self.parameters)
        object.__setattr__(self, "key", key)

    @classmethod
    def from_versioned(cls, data: bytes | Path,
                       parameters: bytes = b"") -> "WrappedContract":
        """Verify and unpack versioned code before deriving the key."""
        code, _ = load_versioned(data)
        return cls(code, parameters)

    @classmethod
    def from_raw(cls, data: bytes | Path) -> "WrappedContract":
        """Read the parameter and code sections used by Contract::try_from."""
        from .bincode import _Reply

        frame = _Reply(data.read_bytes() if isinstance(data, Path) else data)
        parameters = frame.blob()
        return cls(frame.blob(), parameters)

    def to_raw(self) -> bytes:
        """Write parameters then code, each with a little-endian u64 length."""
        from .bincode import _size

        return b"".join((_size(self.parameters), self.parameters,
                         _size(self.code), self.code))


def pack_versioned(code: bytes, version: str = "0.0.1") -> bytes:
    """Add the Freenet API version and code hash to raw module bytes."""
    from .wire import code_hash
    if version != "0.0.1":
        raise ValueError(f"Unsupported WASM API version {version}")
    return bytes(8) + code_hash(code) + code


def load_versioned(data: bytes | Path) -> tuple[bytes, str]:
    """Read a contract or delegate and verify its stored code hash."""
    from .wire import code_hash
    if isinstance(data, Path):
        data = data.read_bytes()
    if len(data) < 40:
        raise ValueError("Incomplete versioned WASM header")
    if data[:8] != bytes(8):
        raise ValueError("Unsupported WASM API version")
    code = data[40:]
    if data[8:40] != code_hash(code):
        raise ValueError("Incorrect WASM code hash")
    return code, "0.0.1"


@dataclass(frozen=True, slots=True)
class WrappedDelegate:
    """Bind a delegate module to the parameters that define its instance."""

    code: bytes = field(repr=False)
    parameters: bytes = field(default=b"", repr=False)
    key: DelegateKey = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.code, bytes) or not isinstance(
                self.parameters, bytes):
            raise TypeError("Supply the module and parameters as bytes")
        key = DelegateKey.from_code(self.code, self.parameters)
        object.__setattr__(self, "key", key)

    @classmethod
    def from_raw(cls, data: bytes | Path,
                 parameters: bytes = b"") -> "WrappedDelegate":
        return cls(data.read_bytes() if isinstance(data, Path) else data,
                   parameters)

    @classmethod
    def from_versioned(cls, data: bytes | Path,
                       parameters: bytes = b"") -> "WrappedDelegate":
        code, _ = load_versioned(data)
        return cls(code, parameters)

    def to_versioned(self) -> bytes:
        """Write the module and its hash. Keep the parameters separate."""
        return pack_versioned(self.code)

    @property
    def size(self) -> int:
        return len(self.code) + len(self.parameters)
