"""Compare message flags, keys and contexts before node delivery."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import embedded, static, wasm
from tests.test_delegate_lifecycle import RUN
from tests.test_rust_compat import CRATE


SOURCE = """
def process(data, params, ctx, event):
    sender = ctx.sender_key()
    target = ctx.target_key()
    caller = ctx.caller_key()
    done = ctx.event_processed()
    token = ctx.event_context()
    if event == b'application':
        ctx.send_delegate(data, b'bad', context=b'x')
        return None
    ctx.reply(sender + target + caller, context=token, processed=False)
    ctx.get_contract(data, context=b'g', processed=done)
    ctx.put_contract(b'code', b'p', data, processed=True, context=b'p')
    ctx.update_contract(data, b'u', context=b'u', processed=True)
    ctx.delta_contract(data, b'd', context=b'd')
    ctx.subscribe(data, context=b's', processed=True)
    ctx.unsubscribe(data, context=b'x', processed=True)
    ctx.send_delegate(target, data, context=b'm', processed=done)
    return None
"""


class MessageTests(unittest.TestCase):
    def test_bad_options(self):
        for call in ("ctx.get_contract(data, processed=1)",
                     "ctx.reply(data, data, context=data)",
                     "ctx.ask(1, data, context=data)",
                     "ctx.subscribe(data, context=False)",
                     "ctx.context_updated(data, processed=True)"):
            source = "def process(data, params, ctx, event):\n    " + call
            for compile_source in (static.translate, embedded._compile):
                with self.assertRaises(ValueError):
                    compile_source(source + "\n    return None", "delegate")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_frames(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(CRATE.replace(
                "sdk-compat", "sdk-message-options"))
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("message_options.rs"),
                            root / "src/main.rs")
            subprocess.run(["cargo", "run", "--quiet"], cwd=root, check=True)
            source = root / "delegate.py"
            source.write_text(SOURCE)
            for backend in ("static", "embedded", "pocketpy"):
                module = root / "guest.wasm"
                module.write_bytes(wasm.build_file(source, backend=backend,
                                                   kind="delegate"))
                for case in ("sent", "pending", "bad"):
                    with self.subTest(backend=backend, case=case):
                        actual = subprocess.check_output(
                            ["node", "-e", RUN, str(module)],
                            input=(root / case).read_bytes())
                        expected = (root / (case + ".out")).read_bytes()
                        self.assertEqual(actual, expected)
