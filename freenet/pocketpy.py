"""Build a self-contained PocketPy guest for Freenet."""

from __future__ import annotations

import ast
from pathlib import Path

from . import _batch, _delegate_events, _freeze, _hooks, _serde_build
from . import _hints, _json_build, _validation


_BRIDGE = """#include <time.h>
#include <string.h>
#include "pocketpy.h"
clock_t clock(void) { return 0; }
static char *load(const char *path, int *size) {
    const char *data = NULL;
    MODULES
    if (!data) return NULL;
    int n = strlen(data);
    char *result = py_malloc(n + 1);
    if (!result) return NULL;
    memcpy(result, data, n + 1);
    if (size) *size = n;
    return result;
}
/* CODEC_CALLS */
/* CONTRACT_CALLS */
static int started;
int fp_start(const char *code) {
    if (!started) { py_initialize(); started=1; }
    else py_resetvm();
    py_callbacks()->importfile = load;
    /* CODEC_SETUP */
    /* CONTRACT_SETUP */
    return py_exec(code,"contract.py",EXEC_MODE,NULL);
}
void fp_bytes(int i, const unsigned char *ptr, int n) {
    unsigned char *data = py_newbytes(py_getreg(i),n);
    if(n) memcpy(data,ptr,n);
}
void fp_flag(int i, int value) { py_newbool(py_getreg(i),value); }
int fp_call(const char *fn, int n, int flag, const unsigned char **out) {
    py_Ref f=py_getglobal(py_name(fn));
    if (!f || !py_call(f,n,py_r0())) return -1;
    py_Ref ret=py_retval();
    if (py_istype(ret, tp_tuple) && py_tuple_len(ret) == 1) {
        py_Ref error = py_tuple_getitem(ret, 0);
        if (!py_istype(error, tp_bytes)) return -1;
        int n;
        *out = py_tobytes(error, &n);
        return -2 - n;
    }
    if (flag) return py_isbool(ret) ? (int)py_tobool(ret) : -1;
    if (!py_istype(ret,tp_bytes)) return -1;
    int size;
    *out = py_tobytes(ret,&size);
    return size;
}
#include <stdint.h>
#include <errno.h>
#define WASI(name) __imported_wasi_snapshot_preview1_##name
int WASI(clock_time_get)(int id, int64_t precision, int ptr) {
    return ENOTSUP;
}
int WASI(fd_close)(int fd) { return EBADF; }
int WASI(fd_fdstat_get)(int fd, int ptr) { return EBADF; }
int WASI(fd_prestat_get)(int fd, int ptr) { return EBADF; }
int WASI(fd_prestat_dir_name)(int fd, int ptr, int n) { return EBADF; }
int WASI(fd_read)(int fd, int p, int n, int out) { return EBADF; }
int WASI(fd_seek)(int fd, int64_t offset, int mode, int out) { return EBADF; }
int WASI(fd_write)(int fd, int p, int n, int out) { return EBADF; }
_Noreturn void WASI(proc_exit)(int status) { __builtin_trap(); }
"""

_RUNTIME = r"""
extern "C" {
    fn fp_start(source: *const u8) -> i32;
    fn fp_bytes(i: i32, data: *const u8, n: usize);
    #[allow(dead_code)]
    fn fp_flag(i: i32, value: i32);
    fn fp_call(name: *const u8, n: i32, flag: i32, out: *mut *const u8) -> i32;
}

#[used]
static POCKETPY_LICENSE: &[u8] = br#"MIT License

Copyright (c) 2026 blueloveTH

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"#.as_slice();
"""


def _quote(text: str) -> str:
    return '"' + "".join(f"\\{b:03o}" for b in text.encode()) + '"'


def _bridge(source: str, root: Path) -> str:
    tree = ast.parse(_hints.runtime(source))
    if _batch.enabled(tree):
        tree.body.extend(ast.parse(_batch.SHIM).body)
    if _validation.enabled(tree):
        tree.body.extend(ast.parse(_validation.SHIM).body)
    if any(isinstance(fn, ast.FunctionDef)
           and fn.name in {"validate", "process"}
           for fn in tree.body):
        tree.body.append(ast.parse("import freenet.guest").body[0])
    modules = _freeze.sources(tree, root)
    cases = []
    for name, (body, package) in sorted(modules.items()):
        file = name.replace(".", "/") + ("/__init__.py" if package else ".py")
        cases.append(f"if (!strcmp(path, {_quote(file)})) "
                     f"data = {_quote(body)};")
    bridge = _BRIDGE.replace("MODULES", "\n    ".join(cases))
    if "freenet.serde" in modules:
        calls = _serde_build.NATIVE
        setup = _serde_build.SETUP
        if "freenet._json_codec" in modules:
            calls += _json_build.NATIVE
            setup += _json_build.SETUP
        bridge = bridge.replace("/* CODEC_CALLS */", calls)
        bridge = bridge.replace("/* CODEC_SETUP */", setup)
    return bridge


def _entry(fn: ast.FunctionDef, inputs: tuple[str, ...]) -> str:
    params = fn.args
    actual = params.posonlyargs + params.args
    if (len(actual) not in (len(inputs), len(inputs) + 1)
            or params.kwonlyargs or params.vararg or params.kwarg):
        raise ValueError(f"Check the arguments to {fn.name}")
    args = []
    signature = []
    for i, key in enumerate((*inputs, "parameters")):
        name = f"_a{i}"
        flag = key == "delta"
        kind = "bool" if flag else "&[u8]"
        signature.append(f"{name}: {kind}")
        if i < len(actual):
            if flag:
                args.append(f"fp_flag({i}, {name} as i32);")
            else:
                args.append(f"fp_bytes({i}, {name}.as_ptr(), {name}.len());")
    symbol = "process_message" if fn.name == "process" else fn.name
    target = "_sdk_batch" if fn.name == "update_batch" else fn.name
    predicate = fn.name in _hooks.PREDICATES
    if fn.name == "validate" and len(actual) == 3:
        symbol, target, predicate = "validate_inputs", "_sdk_validate", False
    result = "bool" if predicate else "Vec<u8>"
    extract = ("match n { 0 => Some(false), 1 => Some(true), _ => None }"
               if predicate else """
        if n == 0 { return Some(Vec::new()); }
        if n < 0 || ptr.is_null() { return None; }
        Some(std::slice::from_raw_parts(ptr, n as usize).to_vec())""")
    setup = "\n        ".join(args)
    failure = _delegate_events.POCKET_FAILURE if fn.name == "process" else """
        if n < -2 && !ptr.is_null() {
            let raw = std::slice::from_raw_parts(ptr, (-2 - n) as usize);
            let text = std::str::from_utf8(&raw[1..]).ok()?.to_owned();
            return reject(match raw[0] {
                0 => ContractError::Deser(text),
                1 => ContractError::InvalidUpdate,
                2 => ContractError::InvalidUpdateWithInfo { reason: text },
                3 => ContractError::InvalidState,
                4 => ContractError::InvalidDelta,
                5 => ContractError::Other(text),
                _ => return None,
            });
        }"""
    return f"""
fn {symbol}({', '.join(signature)}) -> Option<{result}> {{
    // The VM copies each input. Copy the result before the next VM reset.
    unsafe {{
        if fp_start(SRC.as_ptr()) == 0 {{ return None; }}
        {setup}
        let mut ptr = std::ptr::null();
        let n = fp_call(b"{target}\\0".as_ptr(), {len(args)},
                        {int(predicate)}, &mut ptr);
        {failure}
        {extract}
    }}
}}
"""


def translate(source: str, kind: str) -> str:
    if len(source.encode()) > 2 ** 20:
        raise ValueError("Supply at most 1 MiB of Python source")
    tree = ast.parse(source)
    _freeze.check_names(_hints.runtime(source))
    marker = _hooks.take_marker(tree, kind)
    signatures = _batch.signatures(tree, kind)
    dynamic = kind == "contract" and _validation.enabled(tree)
    if dynamic:
        signatures = dict(signatures, validate=("state", "related"))
    found = {}
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef) and fn.name in signatures:
            if fn.name in found:
                raise ValueError(f"Duplicate hook {fn.name}")
            if _hooks.rust_stub(fn):
                raise ValueError("Select static or embedded for a Rust hook")
            if (kind == "delegate"
                    and len(fn.args.args + fn.args.posonlyargs) >= 3):
                from . import _pocket_host
                if sum(isinstance(f, ast.FunctionDef) and f.name == "process"
                       for f in tree.body) > 1:
                    raise ValueError("Duplicate hook process")
                return _pocket_host.translate(fn) + _RUNTIME
            found[fn.name] = _entry(fn, signatures[fn.name])
    missing = signatures.keys() - found.keys() - _hooks.RELATED.keys()
    if missing:
        raise ValueError("Missing hooks: " + ", ".join(sorted(missing)))
    batch = "update_batch" in found
    if kind == "contract":
        if dynamic and {"related_keys", "validate_related"} & found.keys():
            raise ValueError("Use one related validation interface")
        wrapper = _hooks.contract(
            found, update=_batch.UPDATE if batch else "",
            validation=_validation.BODY if dynamic else "", marker=marker)
        if dynamic:
            wrapper += _validation.HELPERS
    else:
        wrapper = _hooks.DELEGATE
    shim = f'r#"{_batch.SHIM}"#, ' if batch else ""
    if dynamic:
        shim += f'r#"{_validation.SHIM}"#, '
    if kind == "contract":
        setup = "\nfrom freenet.guest import _protect as _sdk_protect\n"
        for name in found:
            target = "_sdk_batch" if name == "update_batch" else name
            if dynamic and name == "validate":
                target = "_sdk_validate"
            setup += f"{target} = _sdk_protect({target})\n"
        shim += f'r#"{setup}"#, '
    else:
        setup = """
from freenet.guest import _delegate_call
_sdk_process = process
def process(*args):
    return _delegate_call(_sdk_process, *args)
"""
        shim += f'r#"{setup}"#, '
    runtime = _RUNTIME + (
        f'static SRC: &str = concat!(include_str!("../{kind}.py"), '
        f'{shim}"\\0");\n')
    return wrapper + runtime + "".join(found.values())


def create(directory: str | Path, source: str, kind: str = "contract") -> Path:
    from . import wasm
    code = translate(source, kind)
    path = wasm.create(directory, kind)
    (path / f"{kind}.py").write_text(source, encoding="utf-8")
    (path / ".freenet-backend").write_text("pocketpy\n", encoding="utf-8")
    (path / "src/lib.rs").write_text(code, encoding="utf-8")
    return path


def prepare(directory: str | Path, *, root: Path | None = None,
            work: Path | None = None):
    path = Path(directory)
    kinds = [k for k in _hooks.SIGNATURES if (path / f"{k}.py").is_file()]
    if len(kinds) != 1:
        raise ValueError("Supply either contract.py or delegate.py")
    kind = kinds[0]
    source = (path / f"{kind}.py").read_text(encoding="utf-8")
    from . import _contract_host, _pocket_build
    original = source
    source = _hints.runtime(original)
    code = _serde_build.entry(translate(source, kind), kind, source,
                              force=source != original)
    dependencies, names = _contract_host.select(source, kind)
    bridge = _bridge(dependencies, root or path)
    if _serde_build.NATIVE in bridge:
        code += _serde_build.CHECK
    if _json_build.NATIVE in bridge:
        code += _json_build.CHECK
    code, bridge = _contract_host.bind(names, code, bridge)
    if kind == "delegate":
        from . import _pocket_host
        bridge += _pocket_host.BRIDGE
    target = path / "src/lib.rs"
    if not target.is_file() or target.read_text(encoding="utf-8") != code:
        target.write_text(code, encoding="utf-8")
    return _pocket_build.objects(work or path / "target/pocketpy", bridge)
