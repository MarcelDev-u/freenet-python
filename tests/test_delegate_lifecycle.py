"""Call a compiled delegate without waiting for the node scheduler."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ApplicationMessage, RequestUserInput, bincode, wasm


SOURCE = """
@background(installed=True, node_started=True, wakeups={"refresh": 120})
def process(data, params, ctx, event):
    if event == b"application":
        ctx.ask(12, data, b"yes", b"no")
        return None
    if event == b"user" and ctx.request_id() == 12:
        return data
    if event == b"node_started" and ctx.down_since_ms() == 123:
        return b"restart"
    return event + data
"""

RUN = """
const fs = require("node:fs");
const code = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const hooks = {};
for (const x of WebAssembly.Module.imports(code)) {
    hooks[x.module] ??= {};
    hooks[x.module][x.name] = () => { throw Error(x.name); };
}
if (process.env.TEST_CONTEXT_SIZE) {
    const size = Number(process.env.TEST_CONTEXT_SIZE);
    const limit = Number(process.env.TEST_CONTEXT_LIMIT);
    hooks.freenet_delegate_ctx.__frnt__delegate__ctx_read = (ptr, n) => {
        if (n !== limit) throw Error("Unexpected read length " + n);
        if (size < 0) return size;
        const count = Math.min(size, n);
        const dst = new Uint8Array(api.memory.buffer, Number(ptr), count);
        for (let i = 0; i < count; ++i) dst[i] = i & 255;
        return count;
    };
}
if (process.argv[2]) {
    const length = Number(process.argv[2]);
    hooks.freenet_delegate_contracts.__frnt__delegate__get_contract_state_len =
        () => BigInt(length);
    hooks.freenet_delegate_secrets.__frnt__delegate__get_secret_len =
        () => length;
}
if (process.argv[3]) {
    const status = Number(process.argv[3]);
    hooks.freenet_delegate_management.__frnt__delegate__create_delegate =
        (...args) => {
            if (status === 0) {
                const mem = Buffer.from(api.memory.buffer);
                const key = Number(args[6]), hash = Number(args[7]);
                mem.fill(1, key, key + 32);
                mem.fill(2, hash, hash + 32);
            }
            return status;
        };
}
const {exports: api} = new WebAssembly.Instance(code, hooks);
function input(data) {
    const ref = api.__frnt__initiate_buffer(Math.max(1, data.length));
    const mem = Buffer.from(api.memory.buffer);
    data.copy(mem, mem.readUInt32LE(Number(ref)));
    mem.writeUInt32LE(data.length, mem.readUInt32LE(Number(ref) + 24));
    return ref;
}
const empty = () => input(Buffer.alloc(0));
const msg = input(fs.readFileSync(0));
const ret = Number(api.process(empty(), empty(), msg));
const mem = Buffer.from(api.memory.buffer);
const start = mem.readUInt32LE(ret);
process.stdout.write(mem.subarray(start, start + mem.readUInt32LE(ret + 8)));
"""


class LifecycleTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1" and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            project = wasm.create(Path(tmp) / "d", "delegate",
                                  backend="pocketpy", source=SOURCE)
            target = Path(tmp) / "guest.wasm"
            target.write_bytes(wasm.build(project))

            def call(payload):
                data = subprocess.check_output(
                    ["node", "-e", RUN, str(target)], input=payload)
                result = bincode._Reply(data)
                self.assertEqual(result.u32(), 0)
                message, = result.many(result.message)
                self.assertFalse(result.data)
                return message

            # Inbound tags 10 and 9 select lifecycle and wakeup events.
            cases = [(pack("<II", 10, 0), b"installed"),
                     (pack("<IIBQ", 10, 1, 1, 123), b"restart"),
                     (pack("<IQ", 9, 7) + b"refresh", b"wakeuprefresh")]
            for payload, expected in cases:
                self.assertEqual(call(payload),
                                 ApplicationMessage(expected, processed=True))

            prompt = call(bincode._inbound(b"Choose"))
            self.assertEqual(prompt, RequestUserInput(
                12, b'"Choose"', (b"yes", b"no")))
            reply = call(bincode._inbound(prompt.reply(b"yes")))
            self.assertEqual(reply, ApplicationMessage(b"yes", processed=True))

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1" and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_unsigned_time(self):
        source = """
def process(data, params, ctx, event):
    last = ctx.down_since_ms()
    raw = ctx.down_since_bytes()
    if last < 0:
        return event + b"-" + raw
    return event + b"+" + raw
"""
        with TemporaryDirectory() as tmp:
            entry = Path(tmp) / "delegate.py"
            entry.write_text(source)
            target = entry.with_suffix(".wasm")
            for backend in ("static", "embedded", "pocketpy"):
                target.write_bytes(wasm.build_file(
                    entry, kind="delegate", backend=backend))
                for ms in (None, 0, 2**63 - 1, 2**63, 2**64 - 1):
                    raw = b"" if ms is None else pack("<Q", ms)
                    payload = pack("<IIB", 10, 1, ms is not None) + raw
                    result = subprocess.check_output(
                        ["node", "-e", RUN, str(target)], input=payload)
                    reply = bincode._Reply(result)
                    self.assertEqual(reply.u32(), 0)
                    message, = reply.many(reply.message)
                    sign = b"-" if ms is None or ms >= 2**63 else b"+"
                    self.assertEqual(message.payload,
                                     b"node_started" + sign + raw)
