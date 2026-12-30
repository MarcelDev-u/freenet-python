"""Check both compilers for delegates that access the node."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import embedded, static


SOURCE = """
def process(message, params, ctx):
    if message == b"utility":
        ctx.log(b"test delegate")
        now = ctx.now_ms()
        nanos = ctx.now_ns()
        if now > 0 and nanos > 1000000000000000000:
            return ctx.random_bytes(65537)
        return b""
    if message == b"caller":
        app = ctx.web_app()
        caller = ctx.caller_delegate()
        return app + caller
    if message == b"read":
        secret = ctx.get_secret(b"demo")
        if secret is None:
            return b"missing"
        return secret
    if message == b"delete":
        removed = ctx.remove_secret(b"demo")
        return b"yes" if removed else b"no"
    if message == b"list":
        return ctx.list_secrets(b"de")
    if message == b"size":
        n = ctx.get_secret_len(b"demo")
        if n is not None:
            return bytes([n])
        return b"missing"
    if len(message) == 32:
        if ctx.get_contract_state(message) is None:
            return b"missing"
        return b"present"
    if message == b"state":
        return ctx.get_contract_state(params)
    if message == b"prefix":
        ctx.write(params)
        return ctx.read_prefix(7)
    if message == b"context":
        ctx.write(params)
        n = ctx.len()
        data = ctx.read()
        ctx.clear()
        empty = ctx.is_empty()
        return data if empty and n == len(data) else b"bad"
    if message == b"child":
        return ctx.create_delegate(params, b"child", CIPHER, NONCE)
    ctx.set_secret(b"demo", message)
    return b"ok"
"""


def program(cipher, nonce):
    return SOURCE.replace("CIPHER", repr(cipher)).replace("NONCE", repr(nonce))


class HostTests(unittest.TestCase):
    def test_generate(self):
        for backend in (static, embedded):
            with self.subTest(backend=backend), TemporaryDirectory() as tmp:
                source = program(bytes(32), bytes(24))
                root = backend.create(Path(tmp) / "d", source, "delegate")
                target = root / "src/lib.rs"
                code = target.read_text()
                self.assertIn("ctx: &mut DelegateCtx", code)
                self.assertIn("ctx.create_delegate(", code)
                self.assertIn("ctx.get_contract_state(", code)
                self.assertEqual("struct Vm" in code, backend is embedded)
                path = root / "delegate.py"
                path.write_text("def process(m): return m")
                backend.prepare(root)
                self.assertNotIn("ctx.create_delegate(", target.read_text())
                path.write_text(source)
                backend.prepare(root)
                self.assertEqual(target.read_text(), code)

    def test_invalid_operation(self):
        for backend in (static, embedded):
            for body in ["return ctx.read(m)", "return ctx.unknown()",
                         "return ctx.get_secret(0)", "return ctx.len()",
                         "return m.read()", "return ctx.read() + m",
                         "ctx = m; return m", "ctx.read(); return m"]:
                with self.subTest(backend=backend, body=body):
                    with TemporaryDirectory() as tmp:
                        root = Path(tmp) / "d"
                        source = "def process(m, p, ctx): " + body
                        with self.assertRaises(ValueError):
                            backend.create(root, source, "delegate")
                        self.assertFalse(root.exists())
