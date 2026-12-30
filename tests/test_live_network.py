"""Check isolation and cleanup without starting Core."""

from contextlib import ExitStack
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tests import live_network as network


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    def test_isolation(self):
        peers = network.peers(Path("run"))
        for attr in ("root", "port", "url"):
            self.assertEqual(len({getattr(p, attr) for p in peers}), 3)
        gateway, publisher, reader = peers
        address = f"127.0.0.1:{gateway.port},{'ab' * 32}"
        for peer in peers:
            args = peer.command("node", None if peer == gateway else address)
            self.assertIn("--skip-load-from-network", args)
            self.assertIn("--disable-auto-update", args)
            self.assertIn("--telemetry-enabled=false", args)
            for flag in ("--network-address", "--ws-api-address"):
                self.assertEqual(args[args.index(flag) + 1], "127.0.0.1")
            if peer == gateway:
                self.assertIn("--is-gateway", args)
                self.assertNotIn("--gateway", args)
            else:
                self.assertEqual(args[args.index("--gateway") + 1], address)

    async def test_same_endpoint(self):
        peer = network.Peer(Path("node"), 1234, 5678)
        with self.assertRaisesRegex(ValueError, "distinct"):
            await network.propagate(peer, peer, b"test")

    @patch("tests.live_network.subprocess.Popen")
    @patch("tests.live_network.Node")
    async def test_unexpected_peer(self, node, popen):
        process = popen.return_value
        process.poll.return_value = None
        client = node.return_value.__aenter__.return_value
        client.connected_peers = AsyncMock(return_value=[
            ("unexpected", ("192.0.2.1", 1234)),
        ])
        with TemporaryDirectory() as tmp:
            peer = network.Peer(Path(tmp), 1234, 5678)
            with self.assertRaisesRegex(RuntimeError, "Unexpected peer"):
                with ExitStack() as stack:
                    await network.start(stack, "node", peer, set())
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=3)

    def test_stalled_shutdown(self):
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("node", 3), 0]
        network.stop(process)
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)
