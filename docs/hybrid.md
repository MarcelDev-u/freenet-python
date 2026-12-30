# Implement a Python contract hook in Rust

Use a Rust hook when one operation needs a WASM-compatible crate or
logic outside the Python subset. Both Python backends support this.
Start with a trusted project. Replace the body of a hook with a single
ellipsis. Supply one Rust file for the hook. You can also use
[C or C++](native-hooks.md) for a freestanding implementation.

```python
def update(state, data, delta):
    ...
```

Save the implementation in `src/update.rs` next to the generated
`lib.rs`. This example combines equal-length bit sets.

```rust
pub(super) fn update(
    state: &[u8], data: &[u8], _: bool, _: &[u8],
) -> Option<Vec<u8>> {
    if data.len() != state.len() { return None; }
    Some(state.iter().zip(data).map(|(a, b)| a | b).collect())
}
```

Use the hook name for the file and function. Use the same argument
order as the Python hook. Pass byte arguments as `&[u8]` and the delta
flag as `bool`. Always include the final parameters argument as `&[u8]`.
Return `Option<bool>` for validation or `Option<Vec<u8>>` for other
hooks. Return `None` if the operation fails.

Add any required WASM-compatible dependencies to Cargo.toml. Each
build preserves these files. The builder checks that the file exists.
Cargo checks the function signature. An ellipsis in a two-argument
`process` hook selects `src/process.rs` for a simple delegate. For the
full delegate interface use the Rust backend.

The Rust hook runs as compiled code, including in an embedded project.
The Python interpreter's expression limits do not apply to Rust code.
The node's WASM limits still apply.
