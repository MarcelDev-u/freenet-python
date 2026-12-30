"""Use the node SDK to parse and print JSON scalars inside WASM."""

CHECK = """
extern "C" { fn sdk_json_out(ptr: *const u8, size: usize); }

// Check JSON number syntax when the value exceeds the f64 range.
fn number_syntax(mut rest: &[u8]) -> Option<Vec<u8>> {
    fn digits(input: &[u8]) -> Option<&[u8]> {
        let n = input.iter().take_while(|b| b.is_ascii_digit()).count();
        (n > 0).then_some(&input[n..])
    }

    rest = rest.strip_prefix(b"-").unwrap_or(rest);
    rest = match rest.strip_prefix(b"0") {
        Some(tail) => tail,
        None => digits(rest)?,
    };
    if let Some(tail) = rest.strip_prefix(b".") {
        rest = digits(tail)?;
    }
    if let [b'e' | b'E', tail @ ..] = rest {
        rest = digits(match tail {
            [b'+' | b'-', unsigned @ ..] => unsigned,
            _ => tail,
        })?;
    }
    rest.is_empty().then(Vec::new)
}

fn json_atom(input: &[u8], op: i64) -> Option<Vec<u8>> {
    use freenet_stdlib::prelude::serde_json::{from_slice, to_vec};
    match op {
        0 => Some(from_slice::<String>(input).ok()?.into_bytes()),
        1 => to_vec(std::str::from_utf8(input).ok()?).ok(),
        2 => Some(from_slice::<u128>(input).ok()?.to_le_bytes().to_vec()),
        3 => Some(from_slice::<i128>(input).ok()?.to_le_bytes().to_vec()),
        4 => Some(from_slice::<f64>(input).ok()?.to_le_bytes().to_vec()),
        5 => {
            let x = f64::from_le_bytes(input.try_into().ok()?);
            if !x.is_finite() { return None; }
            to_vec(&x).ok()
        }
        6 => number_syntax(input),
        _ => None,
    }
}

#[no_mangle]
unsafe extern "C" fn sdk_json(ptr: *const u8, n: usize, op: i64) -> i32 {
    let input = if n == 0 { &[] } else { std::slice::from_raw_parts(ptr, n) };
    if let Some(output) = json_atom(input, op) {
        sdk_json_out(output.as_ptr(), output.len());
        return 1;
    }
    0
}
"""

NATIVE = """
extern int sdk_json(const unsigned char *, unsigned, int64_t);
void sdk_json_out(const unsigned char *ptr, unsigned size) {
    unsigned char *out = py_newbytes(py_retval(), size);
    if (size) memcpy(out, ptr, size);
}

static bool codec_atom(int argc, py_StackRef argv) {
    if (argc != 2 || !py_istype(py_arg(0), tp_bytes) || !py_isint(py_arg(1)))
        return TypeError("Expected bytes and operation");
    int n;
    unsigned char *data = py_tobytes(py_arg(0), &n);
    if (!sdk_json(data, n, py_toint(py_arg(1))))
        return ValueError("Invalid JSON scalar");
    return true;
}
"""

SETUP = """
    py_bindfunc(codec, "atom", codec_atom);
"""
