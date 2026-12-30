"""Check explicit PocketPy contract host imports."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import _contract_host, wasm
from tests.test_batch import runner


BODY = """
def validate(state):
    return len(state) > 0


def update(state, data, delta):
    log("PocketPy contract update")
    return data


def summarize(state):
    return b""


def get_delta(state, summary):
    return state
"""
LOG = "from freenet_contract import log\n" + BODY
PROBE = ("from freenet_contract import unsafe_utc_millis, "
         "unsafe_utc_nanos, unsafe_random_bytes\n" + LOG.replace(
             "    return data", """    stamp = unsafe_utc_millis()
    log(str(unsafe_utc_nanos()))
    n = 67108865 if data == b"large" else 65536
    if data == b"overflow":
        n = 2147483636
    nonce = unsafe_random_bytes(-1 if data == b"bad" else n)
    assert len(nonce) == n
    log(str(stamp) + " " + str(len(nonce)))
    return data"""))


def build(source):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "contract.py"
        path.write_text(source)
        return wasm.build_file(path, backend="pocketpy")


class ContractHostTests(unittest.TestCase):
    def test_explicit_imports(self):
        for source in ("import freenet_contract",
                       "from freenet_contract import *",
                       "from freenet_contract import now",
                       "def f(): from freenet_contract import log"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                _contract_host.select(source, "contract")
        with self.assertRaises(ValueError):
            _contract_host.select(LOG, "delegate")
        with self.assertWarnsRegex(RuntimeWarning, "nondeterministic"):
            _, names = _contract_host.select(PROBE, "contract")
        self.assertEqual(names, ["log", "unsafe_random_bytes",
                                 "unsafe_utc_millis", "unsafe_utc_nanos"])

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_linkage(self):
        code = build(LOG)
        self.assertIn(b"__frnt__logger__info", code)
        self.assertNotIn(b"__frnt__time__utc_now", code)
        self.assertNotIn(b"__frnt__rand__rand_bytes", code)
        with self.assertWarns(RuntimeWarning):
            code = build(PROBE)
        self.assertIn(b"__frnt__time__utc_now", code)
        self.assertIn(b"__frnt__rand__rand_bytes", code)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_random_bytes(self):
        source = """
from freenet_contract import unsafe_random_bytes

def validate(state): return True
def update(state, data, delta): return data
def get_delta(state, summary): return state

def summarize(state):
    try:
        block = unsafe_random_bytes(int(state.decode()))
    except ValueError:
        return b"bad"
    if not block:
        return b"empty"
    if len(block) != 67108867:
        return b"size"
    return bytes([block[0], block[65535], block[65536], block[-1]])
"""
        hook = """
    freenet_rand: {__frnt__rand__rand_bytes(id, ptr, n) {
        if (n <= 0 || n > 65536) throw Error("Unexpected block length");
        const dest = new Uint8Array(api.memory.buffer, Number(ptr), n);
        dest[0] = 65;
        dest[n - 1] = n === 3 ? 67 : 66;
    }},
"""
        script = runner("summarize_state", 3).replace(
            "freenet_contract_io:", hook + "freenet_contract_io:")
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "contract.wasm"
            with self.assertWarns(RuntimeWarning):
                target.write_bytes(build(source))
            for n, expected in [(-1, b"bad"), (0, b"empty"),
                                (2147483636, b"bad"), (67108867, b"ABAC")]:
                with self.subTest(n=n):
                    cmd = ["node", "-e", script, str(target), "",
                           str(n).encode().hex()]
                    self.assertEqual(subprocess.check_output(cmd),
                                     pack("<IQ", 0, len(expected)) + expected)
