"""Connect a PocketPy delegate to the node for one event."""

from __future__ import annotations

import ast

from . import _delegate_events as events, _delegate_host


BRIDGE = """
static void *active;
typedef int (*Handler)(void *, int64_t, int, py_Ref);
static Handler dispatch;

static bool invoke(int argc, py_StackRef argv) {
    if (!active || argc < 2 || !py_isint(py_arg(0)))
        return RuntimeError("Invalid host call");
    py_newnone(py_retval());
    if (!dispatch(active, py_toint(py_arg(0)), argc-1, argv+1))
        return RuntimeError("Delegate host call failed");
    return true;
}
int fp_arg(py_Ref argv, int i, const unsigned char **out) {
    if (!py_istype(py_arg(i),tp_bytes)) return -1;
    int n;
    *out = py_tobytes(py_arg(i), &n);
    return n;
}
void fp_int(int64_t n) { py_newint(py_retval(),n); }
void fp_bool(int b) { py_newbool(py_retval(),b); }
void fp_creation(int64_t status, const unsigned char *ptr, int n) {
    py_newtuple(py_retval(), 2);
    py_newint(py_tuple_getitem(py_retval(), 0), status);
    unsigned char *data = py_newbytes(py_tuple_getitem(py_retval(), 1), n);
    if (n) memcpy(data, ptr, n);
}
void fp_result(const unsigned char *ptr, int n) {
    unsigned char *data = py_newbytes(py_retval(),n);
    if (n) memcpy(data,ptr,n);
}
int fp_event(void *frame, Handler call, const unsigned char **out) {
    py_Ref f = py_getglobal(py_name("_run_event"));
    if (!f) return -1;
    py_newnativefunc(py_getreg(2), invoke);
    dispatch = call;
    active = frame;
    bool ok = py_call(f,4,py_r0());
    active = NULL;
    if (!ok) return -1;
    if (py_isnone(py_retval())) return -2;
    if (py_istype(py_retval(),tp_tuple) && py_tuple_len(py_retval()) == 1) {
        py_Ref error = py_tuple_getitem(py_retval(), 0);
        if (!py_istype(error, tp_bytes)) return -1;
        int n;
        *out = py_tobytes(error, &n);
        return -2 - n;
    }
    if (!py_istype(py_retval(),tp_bytes)) return -1;
    int n;
    *out = py_tobytes(py_retval(), &n);
    return n;
}
"""

_GUEST = """
def background(**opts):
    def identity(f):
        return f
    return identity

def _run_event(msg, params, call, event):
    from freenet.guest import _delegate_call
    return _delegate_call(process, msg, params, _Context(call)EVENT)

class _Context:
    def __init__(self, call):
        self.call = call

    def read_into(self, buffer):
        if not isinstance(buffer, list):
            raise TypeError("Supply a list for context bytes")
        data = self.read_prefix(len(buffer))
        for i in range(len(data)):
            buffer[i] = data[i]
        return len(data)
"""

_ACTIONS = """
    def ask(self, ident, prompt, *choices):
        self.call(ident, b'ask', prompt, *choices)
    def ask_json(self, ident, prompt, *choices):
        self.call(ident, b'ask_json', prompt, *choices)
    def context_updated(self, data):
        self.call(0, b'context_updated', data)
    def _send(self, action, args, context=None, processed=False):
        if context is None: context = b''
        if type(processed) is not bool:
            raise TypeError("Supply a Boolean processed flag")
        self.call(int(processed), action, context, *args)
    def reply(self, data, context=None, processed=True):
        self._send(b'reply', (data,), context, processed)
    def put_contract(self, code, params, state, related=None, **options):
        pairs = []
        if related is not None:
            for key, value in related.items():
                pairs.append(key)
                pairs.append(b'' if value is None else b'+' + value)
        args = [code, params, state] + pairs
        self._send(b'put_contract', args, **options)
"""

_RUN = r"""
    unsafe {
        if fp_start(SRC.as_ptr()) == 0 { return None; }
        fp_bytes(0, _input.data.as_ptr(), _input.data.len());
        fp_bytes(1, _params.as_ptr(), _params.len());
        fp_bytes(3, _input.kind.as_ptr(), _input.kind.len());
        let mut handle = |number: i64, args: &[&[u8]]| {
            match *args {
                METHODS
                _ => return None,
            }
            Some(())
        };
        let mut frame: &mut Handler = &mut handle;
        let mut ptr = std::ptr::null();
        let raw = std::ptr::from_mut(&mut frame).cast();
        let n = fp_event(raw, dispatch, &mut ptr);
        FAILURE
        let data = match n {
            NO_REPLY
            0 => Vec::new(),
            n if n > 0 && !ptr.is_null() =>
                std::slice::from_raw_parts(ptr, n as usize).to_vec(),
            _ => return None,
        };
        output.push(ApplicationMessage::new(data)CONTEXT.processed(true).into());
    }
    Some(output)
}

type Handler<'a> = dyn FnMut(i64, &[&[u8]]) -> Option<()> + 'a;

extern "C" {
    fn fp_event(frame: *mut u8,
        call: unsafe extern "C" fn(*mut u8, i64, i32, *mut u8) -> i32,
        out: *mut *const u8) -> i32;
    fn fp_arg(argv: *mut u8, i: i32, out: *mut *const u8) -> i32;
    fn fp_int(n: i64);
    fn fp_bool(b: i32);
    fn fp_creation(status: i64, ptr: *const u8, size: usize);
    fn fp_result(ptr: *const u8, size: usize);
}

// The bridge holds the frame only during the synchronous call to py_call.
// Copy arguments before a result allocation can trigger guest collection.
unsafe extern "C" fn dispatch(frame: *mut u8, number: i64,
                              argc: i32, argv: *mut u8) -> i32 {
    let mut args = Vec::new();
    for i in 0..argc {
        let mut ptr = std::ptr::null();
        match fp_arg(argv, i, &mut ptr) {
            0 => args.push(Vec::new()),
            n if n > 0 && !ptr.is_null() => {
                let arg = std::slice::from_raw_parts(ptr, n as usize);
                args.push(arg.to_vec());
            }
            _ => return 0,
        }
    }
    let refs: Vec<_> = args.iter().map(Vec::as_slice).collect();
    (*frame.cast::<&mut Handler>())(number, &refs).is_some() as i32
}
"""

_SPECIAL = """
[b"ask", text, ref choices @ ..] => {
    let items = choices.iter().map(|x| ClientResponse::new(x.to_vec()));
    output.push(ask(number, text, items.collect())?);
}
[b"ask_json", text, ref choices @ ..] => {
    let items = choices.iter().map(|x| ClientResponse::new(x.to_vec()));
    output.push(ask_json(number, text, items.collect())?);
}
[b"context_updated", data] => output.push(context_updated(data)?),
[b"put_contract", context, code, params, state, ref pairs @ ..] => {
    let mut related = Vec::new();
    for pair in pairs.chunks(2) {
        let value = match *pair.get(1)? {
            [] => None,
            [b'+', data @ ..] => Some(data.to_vec().into()),
            _ => return None,
        };
        related.push((contract_id(pair[0])?, value));
    }
    PUT_MESSAGE
}
"""


def _methods(callbacks: bool) -> tuple[str, str]:
    calls = _delegate_host._CALLS.copy()
    actions = events.ACTIONS.copy()
    del actions["put_contract"]
    if callbacks:
        calls.update(events.ACCESSORS)
    guest = _GUEST.replace("EVENT", ", event" if callbacks else "")
    arms = []
    results = {"creation": "fp_creation(value.0, value.1.as_ptr(), "
                           "value.1.len())",
               "bytes": "fp_result(value.as_ptr(), value.len())",
               "int": "fp_int(value)", "bool": "fp_bool(value as i32)"}
    for name, (kind, count, template) in calls.items():
        if name in {"random_bytes", "read_prefix"}:
            guest += (f"    def {name}(self, n):\n"
                      f"        return self.call(n, b'{name}')\n")
            count = 0
            expr = template.format("number")
        else:
            guest += (f"    def {name}(self, *args):\n"
                      f"        return self.call(0, b'{name}', *args)\n")
            expr = template.format(*("abcd"[:count]))
        args = "".join(f", {c}" for c in "abcd"[:count])
        if name in _delegate_host._OPTIONAL:
            # The bridge sets the result to None before each call.
            body = f"if let Some(value) = {expr} {{ {results[kind]}; }}"
        else:
            body = f"let value = {expr}; {results[kind]};"
        arms.append(f'[b"{name}"{args}] => {{ {body} }}')
    if callbacks:
        guest += _ACTIONS
        put = events.emit("put_contract(code, params, state, related)?",
                          "context", "number != 0")
        arms.append(_SPECIAL.replace("PUT_MESSAGE", put))
        for name in sorted(events.MESSAGES - {"put_contract"}):
            if name != "reply":
                guest += (f"    def {name}(self, *args, **options):\n"
                          f"        self._send(b'{name}', args, **options)\n")
            if name in actions:
                count, template = actions[name]
                sizes: tuple[int, ...] = (count,)
            else:
                count = 3 if name == "update_related" else 2
                sizes = (count, count + 1)
            for size in sizes:
                names = list("abcd"[:size])
                expr = (template.format(*names) if name in actions
                        else events.update(count == 3, names))
                args = "".join(f", {c}" for c in names)
                body = events.emit(expr, "context", "number != 0")
                arms.append(f'[b"{name}", context{args}] => {body}')
    return guest, "\n".join(arms)


def validate(fn: ast.FunctionDef) -> bool:
    args = fn.args
    actual = args.posonlyargs + args.args
    callbacks = len(actual) == 4
    if (len(actual) not in (3, 4) or args.kwonlyargs or args.vararg
            or args.kwarg or args.defaults
            or (not callbacks and fn.decorator_list)):
        raise ValueError("Check the arguments to process")
    methods = set(_delegate_host._CALLS) | {"read_into"}
    if callbacks:
        methods.update(events.METHODS, events.ACCESSORS)
    for node in ast.walk(fn):
        if (isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == actual[2].arg
                and node.attr not in methods):
            raise ValueError(f"Unknown delegate method {node.attr}")
    return callbacks


def translate(fn: ast.FunctionDef) -> str:
    callbacks = validate(fn)
    guest, arms = _methods(callbacks)
    run = _RUN.replace("METHODS", arms).replace(
        "NO_REPLY", "-2 => return Some(output)," if callbacks else "")
    context = ("" if callbacks else
               ".with_context(_inbound.get_context()?.clone())")
    run = run.replace("CONTEXT", context)
    run = run.replace("FAILURE", events.POCKET_FAILURE)
    if not callbacks:
        run = 'if _input.kind != b"application" { return Some(output); }' + run
    return ("#![allow(unused_parens, dead_code)]\n"
            + events.ADAPTER + events.manifest(fn.decorator_list)
            + events.ENTRY + run
            + f'static SRC: &str = concat!(r#"{guest}"#, '
            + 'include_str!("../delegate.py"), "\\0");\n')
