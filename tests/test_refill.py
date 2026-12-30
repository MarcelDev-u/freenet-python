"""Supply bounded contract inputs to the Rust streaming reader."""

from io import BytesIO
import os
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm
from freenet.memory import ContractInput, Memory


class ShortReader(BytesIO):
    def read(self, size=-1):
        return super().read(min(3, size))


class RefillTests(unittest.TestCase):
    def buffer(self, capacity):
        data = bytearray(64 + capacity)
        pack_into("<qI4xqq", data, 8, 64, capacity, 40, 44)
        return Memory(lambda: data).buffer(8)

    def test_partial(self):
        buf = self.buffer(5)
        self.assertEqual(buf.write_some(b"abc"), 3)
        self.assertEqual(buf.read(1), b"a")
        self.assertEqual(buf.write_some(b"def"), 2)
        with self.assertRaises(BufferError):
            buf.write_some(b"f")
        self.assertEqual(buf.write_some(b""), 0)
        self.assertEqual(buf.peek(4), b"bcde")
        with self.assertRaises(ValueError):
            buf.peek(5)
        self.assertEqual(buf.read(), b"bcde")

    def test_short_reads(self):
        for size in (0, 1, 3, 4, 5, 6, 7, 8, 15, 16, 17):
            with self.subTest(size=size):
                data = bytes(range(size))
                source = ShortReader(data + b"tail")
                buf = self.buffer(7)
                feed = ContractInput(buf, source, size)
                self.assertEqual(buf.read(4), pack("<I", size))
                result = buf.read()
                while feed.remaining:
                    n = feed.refill()
                    result += buf.read(n)
                self.assertEqual(result, data)
                self.assertEqual(feed.refill(), 0)
                self.assertEqual(source.tell(), size)

    def test_invalid(self):
        for size in (-1, 2**32, True):
            with self.assertRaises(ValueError):
                ContractInput(self.buffer(4), BytesIO(), size)
        with self.assertRaises(ValueError):
            ContractInput(self.buffer(3), BytesIO(), 0)
        buf = self.buffer(5)
        stream = ContractInput(buf, BytesIO(b"a"), 2)
        with self.assertRaises(ValueError):
            stream.refill()
        with self.assertRaises(ValueError):
            ContractInput(buf, BytesIO(), 0)
        self.assertEqual(buf.read(), pack("<I", 2) + b"a")
        before = buf.info
        with self.assertRaises(EOFError):
            stream.refill()
        self.assertEqual(buf.info, before)
        self.assertEqual(stream.remaining, 1)

    @unittest.skipUnless(os.getenv("FREENET_TEST_WASMTIME") == "1",
                         "needs Wasmtime, Cargo and Zig")
    def test_guest(self):
        import wasmtime as wt
        from tests.test_hook_independence import SOURCE

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.py"
            path.write_text(SOURCE)
            code = wasm.build_file(path, backend="pocketpy")
        store = wt.Store()
        module = wt.Module(store.engine, code)
        inputs = {}
        calls = []

        def refill(instance, pointer):
            count = inputs[pointer].refill()
            calls.append(count)
            return count

        imports = []
        for item in module.imports:
            self.assertEqual(item.name, "__frnt__fill_buffer")
            imports.append(wt.Func(store, item.type, refill))
        api = wt.Instance(store, module, imports).exports(store)
        memory = Memory(lambda: api["memory"].get_buffer_ptr(store))

        def send(data, capacity):
            ptr = api["__frnt__initiate_buffer"](store, capacity)
            inputs[ptr] = ContractInput(memory.buffer(ptr), BytesIO(data),
                                        len(data))
            return ptr

        for size in (0, 1, 12, 13, 14, 29, 30, 31, 65537):
            with self.subTest(size=size):
                calls.clear()
                data = bytes(i % 251 for i in range(size))
                args = send(b"params", 4), send(data, 17)
                api["memory"].grow(store, 1)
                ret = api["summarize_state"](store, *args)
                self.assertEqual(memory.contract_result(ret),
                                 (3, pack("<IQ", 0, size) + data))
                self.assertEqual(calls[:2], [4, 2])
                self.assertEqual(sum(calls[2:]), max(size - 13, 0))
                self.assertTrue(all(not v.remaining for v in inputs.values()))
