from __future__ import annotations

import unittest
import tempfile
from pathlib import Path

from scc_core.cayu_native_integration import (
    build_native_cayu_scc_integration,
)
from scc_core.errors import ValidationError
from scc_core.governed_dispatch import DenyByDefaultExecutionPolicy
from scc_core.store import SQLiteStore


class NativeCayuIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = SQLiteStore(self.root / "scc.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_builds_native_ipc_runtime_without_connecting_or_starting_worker(self):
        socket_path = self.root / "cayu.sock"
        integration = build_native_cayu_scc_integration(
            self.store,
            socket_path=str(socket_path),
        )

        self.assertEqual(integration.runtime.runtime_name, "cayu")
        self.assertEqual(integration.transport.socket_path, str(socket_path))
        self.assertFalse(integration.dispatch.execution_enabled)
        self.assertIsInstance(
            integration.dispatch.policy,
            DenyByDefaultExecutionPolicy,
        )
        self.assertFalse(socket_path.exists())

    def test_requires_absolute_socket_path(self):
        with self.assertRaises(ValidationError):
            build_native_cayu_scc_integration(
                self.store,
                socket_path="relative/cayu.sock",
            )

    def test_requires_socket_configuration(self):
        with self.assertRaises(ValidationError):
            build_native_cayu_scc_integration(
                self.store,
                socket_path="",
            )


if __name__ == "__main__":
    unittest.main()
