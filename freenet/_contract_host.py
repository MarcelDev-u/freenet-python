"""Link only the host functions that a PocketPy contract requests."""

import ast
import warnings


_BINDINGS = {
    "log": ("""
extern void host_log(const char *, int);
static bool call_log(int argc, py_StackRef argv) {
    if (argc != 1 || !py_isstr(py_arg(0)))
        return TypeError("log expects one string");
    int n;
    const char *text = py_tostrn(py_arg(0), &n);
    host_log(text, n);
    py_newnone(py_retval());
    return true;
}
""", """
#[no_mangle]
unsafe extern "C" fn host_log(text: *const u8, n: usize) {
    // PocketPy keeps the string alive for this call.
    let bytes = std::slice::from_raw_parts(text, n);
    if let Ok(msg) = std::str::from_utf8(bytes) {
        freenet_stdlib::log::info(msg);
    }
}
"""),
    "unsafe_utc_millis": ("""
extern int64_t host_time(void);
static bool call_unsafe_utc_millis(int argc, py_StackRef argv) {
    if (argc) return TypeError("unsafe_utc_millis takes no arguments");
    py_newint(py_retval(), host_time());
    return true;
}
""", """
#[no_mangle]
extern "C" fn host_time() -> i64 {
    freenet_stdlib::time::now().timestamp_millis()
}
"""),
    "unsafe_utc_nanos": ("""
extern int host_nanos(int64_t *);
static bool call_unsafe_utc_nanos(int argc, py_StackRef argv) {
    if (argc) return TypeError("unsafe_utc_nanos takes no arguments");
    int64_t value;
    if (!host_nanos(&value)) return ValueError("UTC time out of range");
    py_newint(py_retval(), value);
    return true;
}
""", """
#[no_mangle]
extern "C" fn host_nanos(out: &mut i64) -> i32 {
    match freenet_stdlib::time::now().timestamp_nanos_opt() {
        Some(n) => { *out = n; 1 }
        None => 0,
    }
}
"""),
    "unsafe_random_bytes": ("""
extern void host_random(unsigned char *, unsigned);
static bool call_unsafe_random_bytes(int argc, py_StackRef argv) {
    if (argc != 1 || !py_isint(py_arg(0)))
        return TypeError("unsafe_random_bytes expects one integer");
    int64_t n = py_toint(py_arg(0));
    // PocketPy 2.2.1 stores the full allocation size in a signed int.
    // On wasm32 PyObject takes 8 bytes and c11_bytes takes 4.
    const int headers = 8 + 4;
    if (n < 0 || n > INT32_MAX - headers)
        return ValueError("Invalid byte count");
    // py_newbytes assumes its allocator succeeds. Probe the same heap
    // and release the block for immediate reuse by the VM.
    void *block = py_malloc((size_t)n + headers);
    if (!block) return ValueError("Insufficient memory for random bytes");
    py_free(block);
    unsigned char *out = py_newbytes(py_retval(), (int)n);
    if (n) host_random(out, (unsigned)n);
    return true;
}
""", """
#[no_mangle]
unsafe extern "C" fn host_random(out: *mut u8, n: u32) {
    // PocketPy owns n uninitialized bytes. Bound the scratch buffer
    // retained by rand_bytes and the temporary Vec it returns.
    let mut offset = 0;
    while offset < n {
        let chunk = (n - offset).min(65536);
        let bytes = freenet_stdlib::rand::rand_bytes(chunk);
        std::ptr::copy_nonoverlapping(
            bytes.as_ptr(), out.add(offset as usize), bytes.len());
        offset += chunk;
    }
}
"""),
}


def select(source: str, kind: str) -> tuple[str, list[str]]:
    """Exclude direct host imports from the Python dependency scan."""
    if "freenet_contract" not in source:
        return source, []
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(item.name == "freenet_contract" for item in node.names):
                raise ValueError("Use named imports from freenet_contract")
        if (isinstance(node, ast.ImportFrom) and not node.level
                and node.module == "freenet_contract"):
            if kind != "contract" or node not in tree.body:
                raise ValueError("Import host functions at contract top level")
            names.update(item.name for item in node.names)
    if not names:
        return source, []
    unknown = names.difference(_BINDINGS)
    if unknown:
        raise ValueError(f"Unknown contract host imports: {sorted(unknown)}")
    if names - {"log"}:
        warnings.warn("Contract time and random data are nondeterministic. "
                      "Use them only for diagnostics. Core deprecates the "
                      "contract clock.", RuntimeWarning, stacklevel=2)
    tree.body = [node for node in tree.body if not (
        isinstance(node, ast.ImportFrom) and not node.level
        and node.module == "freenet_contract")]
    return ast.unparse(tree), sorted(names)


def bind(names: list[str], code: str, bridge: str) -> tuple[str, str]:
    if not names:
        return code, bridge
    calls = []
    init = ['py_Ref host = py_newmodule("freenet_contract");']
    for name in names:
        native, rust = _BINDINGS[name]
        calls.append(native)
        code += rust
        init.append(f'py_bindfunc(host, "{name}", call_{name});')
    bridge = bridge.replace("/* CONTRACT_CALLS */", "".join(calls))
    bridge = bridge.replace("/* CONTRACT_SETUP */", "\n    ".join(init))
    return code, bridge
