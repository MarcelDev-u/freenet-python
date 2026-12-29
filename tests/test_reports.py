"""Check the report types against native Rust fixtures."""

import json
from pathlib import Path
import unittest

from freenet import Diagnostics, NativeError, Node, NodeError
from freenet.node import _Reader
from freenet.reports import (
    ContractState, HostingStats, NeighborHostingInfo, NetworkDebug,
    NetworkInfo, NodeDiagnosticsResponse, NodeInfo, SubscriptionInfo,
)


class ReportTests(unittest.TestCase):
    def test_dictionary_keys(self):
        data = json.loads(Path(__file__).with_name("node.json").read_text())
        _, debug, report, hosting = [
            _Reader(bytes.fromhex(value)).report(tag)
            for tag, value in enumerate(data)
        ]
        for value, schema in (
            (debug, NetworkDebug),
            (debug["subscriptions"][0], SubscriptionInfo),
            (report, NodeDiagnosticsResponse),
            (report["node_info"], NodeInfo),
            (report["network_info"], NetworkInfo),
            (report["contract_states"]["k"], ContractState),
            (hosting, NeighborHostingInfo),
            (hosting["stats"], HostingStats),
        ):
            self.assertEqual(value.keys(), schema.__required_keys__)

    def test_public_api(self):
        self.assertTrue(issubclass(NativeError, NodeError))
        self.assertTrue(Diagnostics.full().metrics)
        self.assertIs(Node.diagnostics.__annotations__["return"],
                      NodeDiagnosticsResponse)
