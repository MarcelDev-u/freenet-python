"""Check the first and last bytes across multiple random host calls."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ApplicationMessage, bincode, wasm
from tests.test_delegate_lifecycle import RUN


SOURCE = """
def process(data, params, ctx):
    if data == b"bad":
        return ctx.random_bytes(2147483648)
    block = ctx.random_bytes(67108865)
    if len(block) != 67108865:
        return b"size"
    if block[0] != 65:
        return b"first"
    if block[67108864] != 66:
        return b"last"
    return b"ok"
"""

HOOK = """
let written = 0;
hooks.freenet_rand.__frnt__rand__rand_bytes = (id, ptr, n) => {
    if (written + n > 67108865) throw Error("Excess request");
    const dest = new Uint8Array(api.memory.buffer, Number(ptr), n);
    if (!written) dest[0] = 65;
    written += n;
    if (written === 67108865) dest[n-1] = 66;
};
"""


class RandomTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_large_request(self):
        runner = RUN.replace("const {exports: api}",
                             HOOK + "const {exports: api}")
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "delegate.py"
            src.write_text(SOURCE)
            target = src.with_suffix(".wasm")
            for backend in ("static", "embedded", "pocketpy"):
                with self.subTest(backend=backend):
                    target.write_bytes(wasm.build_file(
                        src, kind="delegate", backend=backend))
                    cmd = ["node", "-e", runner, str(target)]
                    result = bincode._Reply(subprocess.check_output(
                        cmd, input=bincode._inbound(b"read")))
                    self.assertEqual(result.u32(), 0)
                    self.assertEqual(result.many(result.message),
                                     [ApplicationMessage(b"ok", b"", True)])
                    error = subprocess.check_output(
                        cmd, input=bincode._inbound(b"bad"))
                    self.assertEqual(bincode._Reply(error).u32(), 1)
