"""Check explicit PocketPy contract host imports."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import _contract_host, wasm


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
