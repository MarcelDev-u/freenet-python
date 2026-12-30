# Use C or C++ in a Python project

Use a native hook for a function or a source library that can run
without an operating system. Both Python backends support this option.
The result is a single WebAssembly module. Use trusted source files.
Native code can read or damage the module's memory.

Install Cargo and the Rust target `wasm32-unknown-unknown`. Choose a
compiler that targets WebAssembly. The examples below use Zig 0.14.1.

```sh
python -m pip install ziglang==0.14.1
python -m freenet init bits --backend static
```

You can set `FREENET_ZIG` or `FREENET_CLANG` to an executable path.
Set only one. Otherwise, the builder looks for Zig on the search path,
then the Python package `ziglang`, then Clang. A system Clang installation
can lack the WebAssembly target.

## Replace one hook

Keep `validate`, `summarize` and `get_delta` in `bits/contract.py`.
Replace only the update function.

```python
def update(state, data, delta):
    ...
```

Save this code in `bits/src/update.c` or `bits/src/update.cpp`. It
combines two one-byte flag sets. It rejects a longer or shorter delta.

```c
int32_t freenet_update(
    const uint8_t *state, size_t n,
    const uint8_t *data, size_t m,
    int32_t delta,
    const uint8_t *parameters, size_t parameters_len,
    uint8_t *out, size_t capacity
) {
    if (n != 1 || m != 1) return -1;
    if (out) {
        if (capacity < 1) return -1;
        out[0] = state[0] | data[0];
    }
    return 1;
}
```

Run `python -m freenet build bits -o bits.wasm`. The same project works
with `--backend embedded` at creation. Use a project directory for these
hooks. A standalone Python file cannot supply native sources.

## Follow the calling convention

- Name the function `freenet_` followed by the hook name. Use one
  implementation file per ellipsis. Choose `.c`, `.cpp` or
  [`.rs`](hybrid.md). The builder rejects conflicting files.
- Keep the Python argument order. Use a `const uint8_t *` and a `size_t`
  length for each byte string. Use `int32_t` for the delta flag, with
  zero for a state and one for a delta. Always include the parameters
  pair, even if the Python declaration omits it.
- Return `int32_t`. For `validate` and `validate_related`, return one to
  accept the state. Any other result rejects it. Omit the output pair.
- For byte results, add `uint8_t *out, size_t capacity`. The first call
  gets a null pointer and zero capacity. Return the required byte count.
  Return zero for empty bytes or a negative number for failure.
  The builder's wrapper rejects results above 50 MiB. For a positive
  length, the second call must fill the buffer and return the same
  length. Never write past capacity or retain a pointer between calls.
- Use `freenet_process` with message and parameter pairs for a simple
  delegate. The three-argument Python host interface is separate.

The compiler supplies the declarations and includes `stdint.h` and
`stddef.h`. The hook uses C linkage, including in C++. Put additional
`.c` and `.cpp` files directly in `src/native/`. The builder compiles
these files whenever it finds an active C or C++ hook. Include local
headers with relative paths. Use `extern "C"` to share a helper across
C and C++. Build only one copy of a project at a time.

Use freestanding C11 or C++17. The build does not provide libc, the C++
standard library, exceptions, RTTI, dynamic loading or Python extensions.
Use deterministic code. The node's WebAssembly resource limits apply.
The builder compiles fresh objects in a temporary directory, links
them with the generated Rust wrapper and removes them after the build.
Removing a required helper makes the next link fail.

## Test the hooks

Run `FREENET_TEST_NATIVE=1 python -m unittest tests.test_native_hooks`.
For a live check, start a disposable local Core node. This command
publishes test contracts, registers delegates and then removes the
delegates. The contracts stay in the test store.

```sh
FREENET_TEST_URL=ws://127.0.0.1:7509/v1/contract/command \
  python -m tests.live_native_hooks
```
