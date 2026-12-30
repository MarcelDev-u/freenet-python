"""Compare declared hooks with the Rust 0.12.4 manifest reader."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet.manifest import DelegateManifest, inspect_manifest
from tests.test_manifest import HEADER, section
from tests.test_rust_compat import CRATE


CASES = [
    b'{"manifest_version":1,"future":{"capabilities":1,"capabilities":2}}',
    br'{"manifest_version":1,"future":"\ud800","other":1e500}',
    b'{"manifest_version":1,"lifecycle":[{"installed":null},false,'
    b'{"node_started":null},"future"],"capabilities":[{"background":null}]}',
    b'{"manifest_version":1,"wakeups":[["seq",123],null,["extra",1,2],'
    b'{"tag":"negative","every_secs":-0},{"tag":"zero","every_secs":0},'
    b'{"tag":"a","tag":"b","every_secs":1,"lifecycle":0,"lifecycle":[]}]}',
    b'[1]', b'[1,["installed"],["background"],[["x",120]]]',
    b'[]', b'[1,[],[],[],[]]',
    b'{"manifest_version":1,"wakeups":[],"wakeups":[]}',
    b'{"manifest_version":1,"lifecycle":[1e500]}',
    br'{"manifest_version":1,"wakeups":[{"tag":"\ud800","tag":"ok"}]}',
]


class ManifestInputTests(unittest.TestCase):
    def test_depth(self):
        for field in (b"lifecycle", b"capabilities", b"wakeups", b"future"):
            prefix = b'{"manifest_version":1,"' + field + b'":'
            valid = prefix + b"[" * 126 + b"]" * 126 + b"}"
            DelegateManifest.from_bytes(valid)
            raw = prefix + b"[" * 127 + b"]" * 127 + b"}"
            if field == b"future":
                DelegateManifest.from_bytes(raw)
            else:
                with self.assertRaises(ValueError):
                    DelegateManifest.from_bytes(raw)

    def test_entries(self):
        for raw in CASES[:2]:
            self.assertEqual(DelegateManifest.from_bytes(raw),
                             DelegateManifest())
        hooks = inspect_manifest(HEADER + section(CASES[2]))
        self.assertEqual(hooks.lifecycle, ("installed", "unknown",
                                           "node_started", "unknown"))
        self.assertTrue(hooks.wants_capability("background"))
        info = DelegateManifest.from_bytes(CASES[3])
        self.assertEqual(info.wakeups, (("seq", 123), ("zero", 0), ("b", 1)))
        self.assertEqual(DelegateManifest.from_bytes(CASES[4]),
                         DelegateManifest())
        self.assertEqual(DelegateManifest.from_bytes(CASES[5]).wakeups,
                         (("x", 120),))
        for raw in CASES[6:]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                DelegateManifest.from_bytes(raw)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-compat", "sdk-manifest-reader"))
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("manifest.rs"),
                            root / "src/main.rs")
            output = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, input=b"\n".join(CASES))
        for raw, line in zip(CASES, output.splitlines(), strict=True):
            with self.subTest(raw=raw):
                if line == b"null":
                    with self.assertRaises(ValueError):
                        DelegateManifest.from_bytes(raw)
                else:
                    spec = DelegateManifest.from_bytes(raw)
                    self.assertEqual(json.loads(spec.to_bytes()),
                                     json.loads(line))
