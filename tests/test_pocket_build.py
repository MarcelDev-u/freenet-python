"""Verify the PocketPy source pins, build flags and cache boundaries."""

from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet import _pocket_build as build


SOURCE = b"""
void pk__add_module_stdc();
    pk__add_module_stdc();
    pk__add_module_vmath();
    pk__add_module_array2d();
    pk__add_module_time();
    pk__add_module_random();
    pk__add_module_math();
#ifndef __circle__
"""


class PocketBuildTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, XDG_CACHE_HOME=tmp.name,
                         FREENET_POCKETPY_DIR="")
        env.start()
        self.addCleanup(env.stop)

    def test_source_pin(self):
        with patch.object(build, "urlopen", return_value=BytesIO(b"bad")):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                build._source(self.root, "pocketpy.h")
        self.assertFalse((self.root / "pocketpy.h").exists())
        data = b"header"
        pins = {"pocketpy.h": sha256(data).hexdigest()}
        with patch.dict(build._HASHES, pins), patch.object(
                build, "urlopen", return_value=BytesIO(data)) as get:
            for _ in range(2):
                self.assertEqual(build._source(self.root, "pocketpy.h"), data)
            get.assert_called_once_with(
                "https://github.com/pocketpy/pocketpy/releases/download/"
                "v2.2.1/pocketpy.h", timeout=30)
            (self.root / "pocketpy.h").write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                build._source(self.root, "pocketpy.h")

    def test_offline_override(self):
        os.environ["FREENET_POCKETPY_DIR"] = str(self.root)
        (self.root / "pocketpy.c").write_bytes(b"wrong version")
        with patch.object(build, "urlopen") as download:
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                build._source(self.root / "cache", "pocketpy.c")
            with self.assertRaises(FileNotFoundError):
                build._source(self.root / "cache", "pocketpy.h")
            download.assert_not_called()

    def test_guest(self):
        expected = (b"\nvoid pk__add_module_stdc();\n\n\n\n\n\n"
                    b"    pk__add_module_math();\n#if 0\n")
        self.assertEqual(build._guest(SOURCE), expected)
        with self.assertRaises(ValueError):
            build._guest(SOURCE.replace(b"vmath", b"unrecognized"))
        with self.assertRaises(ValueError):
            build._guest(SOURCE.replace(b"__circle__", b"changed"))

    def test_wrong_version(self):
        with patch.object(build.shutil, "which", return_value="/zig"), \
                patch.object(build.subprocess, "check_output",
                             return_value="0.13.0\n"):
            with self.assertRaisesRegex(ValueError, "0.14.1"):
                build._zig()

    def test_build_cache(self):
        calls = []

        def compile_file(args, cwd, env, check):
            self.assertTrue(check)
            self.assertEqual(args[:4], ["zig", "cc", "-target", "wasm32-wasi"])
            self.assertIn("-Oz", args)
            cache = Path(env["ZIG_GLOBAL_CACHE_DIR"])
            self.assertEqual(cache.parent, cwd)
            source = args[-3]
            calls.append(source)
            if source == "main.c":
                output = cache / "o" / "seed"
                output.mkdir(parents=True)
                for name in build._LIBS:
                    (output / name).write_bytes(b"archive")
            else:
                self.assertIn("-DPK_ENABLE_OS=0", args)
                self.assertIn("-DPK_ENABLE_DETERMINISM=1", args)
                (cwd / args[-1]).write_bytes((cwd / source).read_bytes())

        with patch.object(build, "_zig", return_value="zig"), \
                patch.object(build, "_source", return_value=SOURCE), \
                patch.object(build.subprocess, "run", compile_file):
            one = build.objects(self.root / "a", "first")
            two = build.objects(self.root / "b", "second")
        self.assertEqual(calls, ["main.c", "pocketpy.c", "bridge.c",
                                 "bridge.c"])
        self.assertEqual([p.name for p in one], [
            "bridge.o", "pocketpy.o", "libc.a", "libcompiler_rt.a"])
        self.assertTrue(all(p.is_absolute() and p.is_file() for p in one))
        self.assertEqual(one[1:], two[1:])
        self.assertEqual(one[0].read_bytes(), b"first")
        self.assertEqual(two[0].read_bytes(), b"second")


@unittest.skipUnless(os.getenv("FREENET_TEST_ZIG") == "1",
                     "Set FREENET_TEST_ZIG=1 to build the PocketPy runtime")
class ZigBuildTests(unittest.TestCase):
    def test_guest_objects(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            bridge = '#include "pocketpy.h"\nint marker(void) {return 1;}'
            one = build.objects(directory, bridge)
            original = one[0].read_bytes()
            with patch.object(build, "_build") as compile_runtime:
                two = build.objects(directory, bridge.replace("1", "2"))
                compile_runtime.assert_not_called()
            self.assertTrue(original.startswith(b"\0asm"))
            self.assertNotEqual(original, two[0].read_bytes())
            self.assertTrue(two[1].read_bytes().startswith(b"\0asm"))
            for archive in two[2:]:
                self.assertTrue(archive.read_bytes().startswith(b"!<arch>"))
