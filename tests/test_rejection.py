"""Verify the error discriminant and UTF-8 bytes at the WASM boundary."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import embedded, static, wasm
from tests.test_batch import RUN, batch


SOURCE = """
from freenet.guest import InvalidUpdate, InvalidDelta, Deser, Other
from freenet.guest import InvalidUpdateWithInfo, InvalidState


def validate(state):
    return len(state) == 1


def update(state, data, delta):
    if data == b"e":
        raise InvalidUpdate("")
    if data == b"i":
        raise InvalidUpdateWithInfo("")
    if data == b"s":
        raise InvalidState()
    if data == b"x":
        raise InvalidUpdate("Insufficient balance")
    if data == b"y":
        raise InvalidDelta()
    if data == b"d":
        raise Deser("format")
    if data == b"z":
        raise Other("żółć")
    return data


def summarize(state):
    return state


def get_delta(state, summary):
    return state
"""


class RejectionTests(unittest.TestCase):
    def test_bad_args(self):
        for compile_source in (static.translate, embedded._compile):
            with self.assertRaisesRegex(ValueError, "return"):
                compile_source(SOURCE.replace("    return data", ""),
                               "contract")
            with self.assertRaises(ValueError):
                compile_source(SOURCE.replace("InvalidDelta()",
                                              "InvalidDelta(1)"), "contract")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_errors(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "contract.py"
            file.write_text(SOURCE)
            for backend in ("static", "embedded", "pocketpy"):
                module = file.with_suffix(".wasm")
                module.write_bytes(wasm.build_file(file, backend=backend))
                for key, tag, msg in [(b"x", 2, "Insufficient balance"),
                                      (b"e", 1, None), (b"i", 2, ""),
                                      (b"s", 3, None),
                                      (b"y", 4, None), (b"d", 0, "format"),
                                      (b"z", 5, "żółć")]:
                    raw = batch([(None, None, key)])
                    actual = subprocess.check_output(
                        ["node", "-e", RUN, str(module), "00", "30",
                         raw.hex()])
                    expected = pack("<II", 1, tag)
                    if msg is not None:
                        data = msg.encode()
                        expected += pack("<Q", len(data)) + data
                    self.assertEqual(actual, expected, backend)
