"""Check the portable browser runner without starting Firefox."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tests import live_browser as runner


class BrowserRunner(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    @patch("tests.live_browser.wasm.build")
    def test_shared_build_cache(self, build):
        runner.build_fixture(self.root, "delegate", runner.DELEGATE)
        project = self.root / "delegate"
        build.assert_called_once_with(project)
        self.assertIn('name = "browser_delegate"',
                      (project / "Cargo.toml").read_text())

    def test_isolated_node(self):
        command = runner.node_command("freenet", self.root, 12345)
        self.assertEqual(command[:6], ["freenet", "local", "--ws-api-address",
                                       "127.0.0.1", "--ws-api-port", "12345"])
        self.assertIn("--disable-auto-update", command)
        self.assertIn("--telemetry-enabled=false", command)
        for folder in ("config", "data", "log"):
            self.assertTrue((self.root / folder).is_dir())
            self.assertIn(self.root / folder, command)

    def test_bundle(self):
        wheel = self.root / "freenet_async-1-py3-none-any.whl"
        with self.assertRaisesRegex(ValueError, "base58"):
            list(runner.assets(self.root, wheel))
        for name in ("base58", "flatbuffers"):
            (self.root / f"{name}-1-py3-none-any.whl").touch()
        files = list(runner.assets(self.root, wheel))
        for name, path in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        (self.root / "private.txt").touch()
        html = runner.page(files, {"status": "1" * 32},
                           bytes(32))
        self.assertIn(wheel.name, html)
        self.assertNotIn("authToken", html)
        bundle = runner.pack(files, html)
        self.assertEqual(bundle[:8], bytes(8))
        self.assertEqual(int.from_bytes(bundle[8:16], "big"), len(bundle) - 16)
        raw = io.BytesIO(bundle[16:])
        with tarfile.open(fileobj=raw, mode="r:xz") as archive:
            self.assertEqual(archive.extractfile("index.html").read(),
                             html.encode())
            self.assertIn("pyodide.asm.wasm", archive.getnames())
            self.assertIn(wheel.name, archive.getnames())
            self.assertNotIn("private.txt", archive.getnames())

    async def test_report_errors(self):
        browser = Mock()
        browser.poll.return_value = None
        state = Mock()
        state.read = AsyncMock(return_value=b"failed: runtime")
        with redirect_stdout(io.StringIO()), self.assertRaises(RuntimeError):
            await runner.wait_result(browser, state)
        browser.poll.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "Firefox stopped"):
            await runner.wait_result(browser, state)
        state.read.assert_awaited_once()
