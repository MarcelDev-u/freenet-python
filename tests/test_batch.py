"""Test complete update batches and both dependency modes."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import pocketpy, wasm
from freenet.guest import Update, _BatchReader, _run_batch, requires


CONTRACT = """
from freenet.guest import requires

def validate(state):
    return state != b'invalid'

def update_batch(state, updates, parameters):
    if not updates:
        return state
    if updates[0].delta == b'fetch':
        for item in updates:
            if item.related_to == parameters and item.state is not None:
                return state + item.state
        return requires(parameters)
    if updates[0].delta == b'modes':
        other = b'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
        return requires(parameters, other, (other, True), parameters)
    if len(updates) == 1:
        return updates[0].delta
    result = state
    for item in updates:
        for field in (item.related_to, item.state, item.delta):
            if field is None:
                result += b'-'
            else:
                result += b'+' + field
    return result

def summarize(state): return state

def get_delta(state, summary): return state
"""

KEY = b"k" * 32
CASES = [(None, b"", None), (None, None, b""), (None, b"s", b"d"),
         (KEY, b"x", None), (KEY, None, b"y"), (KEY, b"", b"z")]


def batch(items):
    data = pack("<Q", len(items))
    for key, state, delta in items:
        tag = 1 if state is None else 0 if delta is None else 2
        data += pack("<I", tag + (3 if key else 0)) + (key or b"")
        for value in (state, delta):
            if value is not None:
                data += pack("<Q", len(value)) + value
    return data


# Run the pinned Rust entry point without a node that can merge updates.
_RUN = """
const fs = require("node:fs");
const code = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const {exports: api} = new WebAssembly.Instance(code, {
    freenet_contract_io: {__frnt__fill_buffer: () => 0}
});
function input(hex) {
    const data = Buffer.concat([Buffer.alloc(4), Buffer.from(hex, "hex")]);
    data.writeUInt32LE(data.length - 4);
    const ref = api.__frnt__initiate_buffer(data.length);
    const mem = Buffer.from(api.memory.buffer);
    data.copy(mem, mem.readUInt32LE(Number(ref)));
    mem.writeUInt32LE(data.length, mem.readUInt32LE(Number(ref) + 24));
    return ref;
}
const ret = Number(api.ENTRY(...process.argv.slice(2).map(input)));
const mem = Buffer.from(api.memory.buffer);
if (mem.readUInt32LE(ret + 8) !== KIND) throw Error("Unexpected result");
const start = mem.readUInt32LE(ret);
process.stdout.write(mem.subarray(start, start + mem.readUInt32LE(ret + 12)));
"""


def runner(entry, kind):
    return _RUN.replace("ENTRY", entry).replace("KIND", str(kind))


RUN = runner("update_state", 2)


class BatchTests(unittest.TestCase):
    def test_six_variants(self):
        items = _BatchReader(batch(CASES)).read()
        self.assertEqual([(i.related_to, i.state, i.delta) for i in items],
                         CASES)
        self.assertEqual(_BatchReader(batch([])).read(), ())
        with self.assertRaises(ValueError):
            Update(KEY)

    def test_duplicate_requests(self):
        second = bytes(32)
        merged = requires(KEY, second, (KEY, True), (KEY, False))
        self.assertEqual(merged.requests, ((KEY, True), (second, False)))
        with self.assertRaises(TypeError):
            requires((KEY, True), (KEY, 0))

    def test_bad_input(self):
        raw = batch(CASES)
        for data in (raw[:-1], raw + b"x", b"", bytes([255]) * 8,
                     pack("<QI", 1, 6) + bytes(8)):
            with self.assertRaises(ValueError):
                _BatchReader(data).read()
        for keys in ((), (b"x",), ((KEY, 1),)):
            with self.assertRaises((ValueError, TypeError)):
                requires(*keys)
        with self.assertRaises(TypeError):
            _run_batch(lambda s, u: None, b"", batch([]))

    def test_hooks(self):
        default = CONTRACT.replace("updates, parameters", "updates")
        self.assertIn("update_batch(", pocketpy.translate(default, "contract"))
        for suffix in ("def update(a,b,c): pass", "def update_batch(x): pass",
                       "def update_related(a,b,c,d): pass"):
            with self.assertRaises(ValueError):
                pocketpy.translate(CONTRACT + suffix, "contract")
        result = requires(KEY, subscribe=True)
        self.assertEqual(result.requests, ((KEY, True),))

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_rust_entry_point(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "contract.py"
            file.write_text(CONTRACT)
            module = file.with_suffix(".wasm")
            module.write_bytes(wasm.build_file(file, backend="auto"))

            def call(items):
                args = ["node", "-e", RUN, str(module), KEY.hex(), "30",
                        batch(items).hex()]
                return subprocess.check_output(args)

            def state(data):
                return pack("<IBQ", 0, 1, len(data)) + data + bytes(8)

            self.assertEqual(call([]), state(b"0"))
            expected = (b"0-+---+-+s+d+" + KEY + b"+x-+" + KEY + b"-+y+"
                        + KEY + b"++z")
            self.assertEqual(call(CASES), state(expected))
            modes = pack("<IBQ", 0, 0, 2) + KEY + bytes(4)
            self.assertEqual(call([(None, None, b"modes")]),
                             modes + b"b" * 32 + pack("<I", 1))
            self.assertEqual(call([(None, None, b"invalid")])[:4],
                             pack("<I", 1))
