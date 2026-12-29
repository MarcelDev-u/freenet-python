"""Check the embedded compiler and the expression interpreter."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import embedded


CONTRACT = """
def validate(state: bytes) -> bool:
    return len(state) == 1


def update(state, data, delta: bool):
    return max(state, data)


def summarize(state):
    return state


def get_delta(state, summary):
    return b"" if summary == state else state
"""
DELEGATE = """
def process(msg, params):
    return params + msg if len(msg) > 0 else b"empty"
"""


class ProjectTests(unittest.TestCase):
    def test_create_and_refresh(self):
        with TemporaryDirectory() as directory:
            path = embedded.create(Path(directory) / "max", CONTRACT)
            self.assertEqual((path / "contract.py").read_text(), CONTRACT)
            self.assertEqual((path / ".freenet-backend").read_text().strip(),
                             "embedded")
            src = path / "src"
            vm = (src / "lib.rs").read_bytes()
            program = (src / "update.bin").read_bytes()
            source = CONTRACT.replace("max", "min")
            (path / "contract.py").write_text(source)
            embedded.prepare(path)
            self.assertEqual((src / "lib.rs").read_bytes(), vm)
            self.assertNotEqual((src / "update.bin").read_bytes(), program)
            (path / "delegate.py").write_text(DELEGATE)
            with self.assertRaises(ValueError):
                embedded.prepare(path)

    def test_reject_unsupported_source(self):
        for bad in [
            "import os\n" + DELEGATE,
            DELEGATE * 2,
            "@decorator\n" + DELEGATE.lstrip(),
            "def process(msg): return print(msg)",
            "def process(msg): return len(msg)",
            "def process(msg): return msg + 1",
            "def process(msg): return 1 if msg else msg",
            "def process(msg): return bytes([msg])",
            "def process(msg: str): return msg",
            "def process(msg): return " + "msg+" * 35 + "msg",
            "def process(msg): return bytes([" + "0," * 600 + "])",
            "# " + "x" * 65536,
        ]:
            with self.subTest(source=bad[:70]), TemporaryDirectory() as tmp:
                path = Path(tmp) / "bad"
                with self.assertRaises(ValueError):
                    embedded.create(path, bad, "delegate")
                self.assertFalse(path.exists())

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1",
                         "Set FREENET_TEST_RUST=1 to run rustc")
    def test_vm(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            cases = []
            for i, (expr, expected) in enumerate((
                ('bytes([msg[-1], (msg[0] + 1) & 255])', 'Some(vec![0, 0])'),
                ('b"ok" if msg[0] == 255 or msg[9] > 0 else msg',
                 'Some(vec![111, 107])'),
                ('bytes([msg[0] + 1])', 'None'),
                ('bytes([msg[9]])', 'None'),
                ('bytes([9223372036854775807 + 1])', 'None'),
            )):
                source = f"def process(msg): return {expr}"
                binary = embedded._compile(source, "delegate")["process"]
                (directory / f"{i}.bin").write_bytes(binary)
                cases.append(f'assert_eq!(run(include_bytes!("{i}.bin"), '
                             f'&args).and_then(Value::bytes), {expected});')
            body = embedded._VM + """
fn main() {
    let args = [Data(Cow::Borrowed(&[255, 0]))];
    assert!(run(b"FP\\x01\\x05", &args).is_none());
""" + "\n".join(cases) + "\n}"
            (directory / "vm.rs").write_text(body)
            subprocess.run(["rustc", "--edition=2021", "vm.rs"],
                           cwd=tmp, check=True)
            subprocess.run([directory / "vm"], cwd=tmp, check=True)
