"""Check delegate metadata and the node scheduling limits."""

import json
import unittest

from freenet import wasm


HEADER = b"\0asm\1\0\0\0"


def section(data):
    body = b"\x10freenet-manifest" + data
    size = len(body)
    return b"\0" + bytes([128 | (size & 127), size >> 7]) + body


class ManifestTests(unittest.TestCase):
    def test_schedule(self):
        tags = [("", 60), ("å" * 33, 60), ("x", 1), ("x", 200),
                ("y", 700000), ("z", 500), ("a", 61), ("b", 200)]
        data = dict(manifest_version=4, lifecycle=["installed", "future"],
                    capabilities=["background", "background", 1],
                    wakeups=[dict(tag=t, every_secs=n) for t, n in tags])
        blob = section(json.dumps(data).encode())
        info = wasm.inspect_manifest(HEADER + blob)
        self.assertEqual(info.known_capabilities(), ("background",))
        self.assertTrue(info.wants_lifecycle("installed"))
        self.assertFalse(info.wants_capability("unknown"))
        self.assertTrue(info.wants_wakeups())
        self.assertEqual(info.effective_wakeups(),
                         {"x": 60, "y": 604800, "z": 500, "a": 61})

    def test_missing(self):
        self.assertIsNone(wasm.inspect_manifest(HEADER + b"\1\0"))
        data = b'{"manifest_version":1,"wakeups":[false],"lifecycle":null}'
        info = wasm.inspect_manifest(HEADER + section(data))
        self.assertFalse(info.wants_wakeups())
        self.assertEqual(info.lifecycle, ())

    def test_bad_sections(self):
        valid = section(b'{"manifest_version":1}')
        for extra in (valid * 2, valid[:-1], b"\0\1\2", b"\0\x80",
                      b"\1\x80\x80\x80\x80\x10", section(bytes(4097)),
                      section(b'{"manifest_version":0}'), section(b"{}"),
                      section(b'{"manifest_version":1,"manifest_version":2}')):
            with self.subTest(extra=extra[:20]), self.assertRaises(ValueError):
                wasm.inspect_manifest(HEADER + extra)

    def test_write(self):
        for spec in (wasm.DelegateManifest(), wasm.DelegateManifest(
                capabilities=("background",), wakeups=(("żółć", 61),))):
            raw = spec.to_bytes()
            self.assertEqual(wasm.DelegateManifest.from_bytes(raw), spec)
            module = spec.attach(HEADER)
            self.assertEqual(wasm.inspect_manifest(module), spec)
            with self.assertRaises(ValueError):
                spec.attach(module)
        self.assertNotIn(b"wakeups", wasm.DelegateManifest().to_bytes())

    def test_limits(self):
        with self.assertRaises(ValueError):
            wasm.DelegateManifest.from_bytes(b" " * 4097)
        with self.assertRaises(ValueError):
            wasm.DelegateManifest(wakeups=(("x" * 4096, 9),)).to_bytes()
        with self.assertRaises(ValueError):
            wasm.DelegateManifest(wakeups=(("x", True),))
        with self.assertRaises(ValueError):
            wasm.DelegateManifest(capabilities=("typo",))
