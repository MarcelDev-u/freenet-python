"""Check the update validation promise against the Rust macro."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import embedded, pocketpy, static, wasm
from freenet.guest import update_validates
from tests.test_batch import RUN, batch


SOURCE = """
from freenet.guest import update_validates

def validate(state):
    return len(state) == 1

@update_validates
def update(state, data, delta):
    return data

def summarize(state):
    return state

def get_delta(state, summary):
    return state
"""

BATCH = SOURCE.replace("update(state, data, delta):\n    return data",
                       "update_batch(state, updates):\n    return state")

MARKER = RUN.split("function input")[0] + """
const name = "__frnt__update_validates";
console.log(name in api ? api[name]() : "absent");
"""


class UpdateTests(unittest.TestCase):
    def test_marker(self):
        def hook():
            return b"x"

        self.assertIs(update_validates(hook), hook)
        for source in SOURCE, BATCH:
            self.assertIn("#[contract(update_validates)]",
                          static.translate(source, "contract"))
            self.assertIn("update_validates",
                          embedded._compile(source, "contract"))
            self.assertIn("#[contract(update_validates)]",
                          pocketpy.translate(source, "contract"))

    def test_related(self):
        backends = static.translate, embedded._compile, pocketpy.translate
        for translate in backends:
            for bad in (SOURCE + "\ndef related_keys(state): return b''",
                        BATCH + "\ndef validate_related(s,k,d): return True",
                        SOURCE.replace("validate(state)",
                                       "validate(state, related, params)")):
                with self.assertRaisesRegex(ValueError, "related"):
                    translate(bad, "contract")
            with self.assertRaisesRegex(ValueError, "update_validates"):
                translate(SOURCE.replace("@update_validates\n", "").replace(
                    "def validate", "@update_validates\ndef validate"),
                    "contract")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_exports(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            module = root / "contract.wasm"

            def marker(code):
                module.write_bytes(code)
                return subprocess.check_output(
                    ["node", "-e", MARKER, str(module)]).strip()

            rust = wasm.create(root / "native")
            lib = rust / "src/lib.rs"
            lib.write_text(lib.read_text().replace(
                "#[contract]", "#[contract(update_validates)]"))
            expected = marker(wasm.build(rust))
            self.assertEqual(expected, b"1")
            file = root / "contract.py"
            for backend in ("static", "embedded", "pocketpy"):
                file.write_text(SOURCE.replace("@update_validates", ""))
                plain = wasm.build_file(file, backend=backend)
                self.assertEqual(marker(plain), b"absent", backend)
                file.write_text(SOURCE)
                code = wasm.build_file(file, backend=backend)
                self.assertEqual(marker(code), expected, backend)
                raw = batch([(None, None, b"bad")])
                actual = subprocess.check_output(
                    ["node", "-e", RUN, str(module), "", "30", raw.hex()])
                self.assertEqual(actual, pack("<II", 1, 1), backend)
