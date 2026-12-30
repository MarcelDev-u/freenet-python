"""Supply the same UTC value to the three delegate backends."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode, wasm
from tests.test_delegate_lifecycle import RUN


CLOCK = """
#[no_mangle]
pub extern "C" fn stamp() -> *const chrono::DateTime<chrono::Utc> {
    let stamp = chrono::DateTime::from_timestamp(1700000000, 123456789)
        .unwrap();
    assert_eq!(stamp.timestamp_nanos_opt(), Some(1700000000123456789));
    Box::into_raw(Box::new(stamp))
}

#[no_mangle]
pub extern "C" fn size() -> usize {
    std::mem::size_of::<chrono::DateTime<chrono::Utc>>()
}
"""

HOOK = """
const clock = new WebAssembly.Module(fs.readFileSync(process.env.STAMP));
const oracle = new WebAssembly.Instance(clock, {}).exports;
hooks.freenet_time.__frnt__time__utc_now = (id, ptr) => {
    const p = oracle.stamp();
    const src = new Uint8Array(oracle.memory.buffer, p, oracle.size());
    new Uint8Array(api.memory.buffer, Number(ptr), src.length).set(src);
};
"""

GUEST = """
def process(data, params, ctx):
    stamp = ctx.now_ns()
    if stamp == 1700000000123456789:
        return b"exact"
    return b"wrong"
"""


class ClockTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_precision(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rust = wasm.create(root / "clock", "delegate")
            manifest = rust / "Cargo.toml"
            dep = 'chrono = {version="0.4", default-features=false}'
            manifest.write_text(manifest.read_text().replace(
                "[dependencies]", "[dependencies]\n" + dep))
            (rust / "src/lib.rs").write_text(CLOCK)
            oracle = root / "stamp.wasm"
            oracle.write_bytes(wasm.build(rust))
            js = RUN.replace("const {exports: api}", HOOK
                             + "const {exports: api}")
            for name in ("static", "embedded", "pocketpy"):
                project = wasm.create(root / name, "delegate", backend=name,
                                      source=GUEST)
                target = root / "guest.wasm"
                target.write_bytes(wasm.build(project))
                raw = subprocess.check_output(
                    ["node", "-e", js, str(target)],
                    input=bincode._inbound(b"probe"),
                    env=dict(os.environ, STAMP=str(oracle)))
                result = bincode._Reply(raw)
                self.assertEqual(result.u32(), 0)
                message, = result.many(result.message)
                self.assertEqual(message.payload, b"exact", name)
