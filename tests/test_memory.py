"""Check WASM offsets against a guest and malformed memory images."""

import os
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm
from freenet.memory import BufferInfo, InsufficientMemory, Memory
from freenet.memory import contract_input


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.data = bytearray(80)
        pack_into("<qI4xqq", self.data, 8, 64, 16, 40, 44)
        self.mem = Memory(lambda: self.data)
        self.buf = self.mem.buffer(8)

    def test_pointers(self):
        for name, offset in (("pointer", 8), ("read_pointer", 40),
                             ("write_pointer", 44)):
            self.assertEqual(getattr(self.buf, name), offset)
            with self.assertRaises(AttributeError):
                setattr(self.buf, name, 0)
        self.data = self.data.copy()
        pack_into("<qq", self.data, 24, 48, 52)
        self.assertEqual(self.buf.read_pointer, 48)
        self.assertEqual(self.buf.write_pointer, 52)
        self.buf.write(b"abc")
        self.buf.read(1)
        self.assertEqual(self.mem.read(48, 8), pack("<II", 1, 3))

    def test_insufficient(self):
        for written in range(17):
            self.buf.reset()
            self.buf.write(bytes(written))
            self.buf.read(written // 2)
            before = bytes(self.data)
            for size in range(17 - written, 19):
                with self.assertRaises(InsufficientMemory) as caught:
                    self.buf.write(bytes(size))
                error = caught.exception
                self.assertIsInstance(error, ValueError)
                self.assertEqual(error.req, size)
                self.assertEqual(error.free,
                                 16 if size > 16 else 16 - written)
                self.assertEqual(self.data, before)
        with self.assertRaises(BufferError):
            self.buf.write_some(b"x")
        self.buf.write(b"")

    def test_positions(self):
        self.buf.write(b"abc")
        self.assertEqual(self.buf.read(1), b"a")
        self.buf.write(b"d")
        self.assertEqual(self.buf.info, BufferInfo(64, 16, 1, 4))
        before = bytes(self.data)
        with self.assertRaises(ValueError):
            self.buf.read(4)
        with self.assertRaises(ValueError):
            self.buf.write(bytes(13))
        self.assertEqual(self.data, before)
        self.assertEqual(self.buf.read(), b"bcd")
        self.assertEqual(self.buf.read(), b"")
        self.buf.reset()
        self.buf.write(bytes(16))
        self.assertEqual(self.buf.read(), bytes(16))

    def test_ranges(self):
        for start, n in [(-1, 1), (80, 1), (81, 0), (1, -1), (2**32, 1)]:
            with self.assertRaises(ValueError):
                self.mem.read(start, n)
        with self.assertRaises(ValueError):
            self.mem.write(79, b"aa")
        with self.assertRaises(TypeError):
            self.mem.read(True, 0)
        self.assertEqual(self.mem.read(80, 0), b"")

    def test_invalid_layout(self):
        for offset, value in [(8, 65), (12, 1), (16, 17), (24, 41),
                              (24, 44), (24, 8), (32, 64), (32, 80),
                              (40, 1), (44, 17)]:
            original = self.data[:]
            pack_into("<I", self.data, offset, value)
            before = bytes(self.data)
            with self.assertRaises(ValueError):
                self.buf.write(b"x")
            for name in ("pointer", "read_pointer", "write_pointer"):
                with self.assertRaises(ValueError):
                    getattr(self.buf, name)
            self.assertEqual(self.data, before)
            self.data = original
        with self.assertRaises(ValueError):
            self.mem.buffer(56).reset()

    def test_results(self):
        self.mem.write(64, b"ok")
        self.mem.write(8, pack("<qI", 64, 2))
        self.assertEqual(self.mem.delegate_result(8), b"ok")
        for start, tag, n in [(64, 5, 2), (64, 0, 17), (8, 0, 1),
                              (-1, 0, 2), (0, 0, 0)]:
            self.mem.write(8, pack("<qiI", start, tag, n))
            with self.assertRaises(ValueError):
                self.mem.contract_result(8)

    @unittest.skipUnless(os.getenv("FREENET_TEST_WASMTIME") == "1",
                         "needs Wasmtime, Cargo and Zig")
    def test_contract(self):
        import wasmtime as wt
        from tests.test_hook_independence import SOURCE

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.py"
            path.write_text(SOURCE)
            code = wasm.build_file(path, backend="pocketpy")
        store = wt.Store()
        module = wt.Module(store.engine, code)
        imports = [wt.Func(store, item.type, lambda *args: 0)
                   for item in module.imports]
        api = wt.Instance(store, module, imports).exports(store)
        memory = api["memory"]
        mem = Memory(lambda: memory.get_buffer_ptr(store))

        def send(data):
            frame = contract_input(data)
            ptr = api["__frnt__initiate_buffer"](store, len(frame))
            buf = mem.buffer(ptr)
            memory.grow(store, 1)
            buf.write(frame)
            self.assertEqual(buf.pointer, ptr)
            self.assertEqual(mem.read(buf.read_pointer, 4), bytes(4))
            self.assertEqual(mem.read(buf.write_pointer, 4),
                             pack("<I", len(frame)))
            return buf.pointer

        ret = api["summarize_state"](store, send(b""), send(b"abc"))
        self.assertEqual(mem.contract_result(ret),
                         (3, pack("<IQ", 0, 3) + b"abc"))

    @unittest.skipUnless(os.getenv("FREENET_TEST_WASMTIME") == "1",
                         "needs Wasmtime, Cargo and Zig")
    def test_delegate(self):
        import shutil
        import wasmtime as wt
        from freenet import ApplicationMessage, delegate_abi as abi
        from tests.test_guest_serde import build
        from tests.test_json_record import BODY, DATA, EXPECTED

        source = BODY + """
def process(data, params, ctx, event):
    ctx.reply(change(data), context=ctx.event_context())
    return None
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(Path(__file__).with_name("json_record.py"),
                            root / "json_record.py")
            code = Path(build(root, source, "delegate")).read_bytes()

        store = wt.Store()
        module = wt.Module(store.engine, code)

        def unexpected(*args):
            self.fail("Unexpected delegate host call")

        imports = [wt.Func(store, item.type, unexpected)
                   for item in module.imports]
        api = wt.Instance(store, module, imports).exports(store)
        mem = Memory(lambda: api["memory"].get_buffer_ptr(store))

        def send(data):
            ptr = api["__frnt__initiate_buffer"](store, len(data))
            mem.buffer(ptr).write(data)
            return ptr

        message = ApplicationMessage(DATA, b"a\x00b")
        origin = abi.encode_origin(None)
        result = api["process"](store, send(b""), send(origin),
                                send(abi.encode_inbound(message)))
        reply = abi.decode_result(mem.delegate_result(result))
        expected = ApplicationMessage(EXPECTED, message.context, True)
        self.assertEqual(reply, (expected,))
