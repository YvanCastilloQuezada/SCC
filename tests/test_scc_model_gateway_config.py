from __future__ import annotations

import unittest

from scc_core.errors import ValidationError
from scc_core.model_gateway_config import ModelGatewayConfig


class ModelGatewayConfigTests(unittest.TestCase):
    def test_loads_required_and_optional_environment(self):
        config = ModelGatewayConfig.from_env({
            "SCC_MODEL_BASE_URL": "http://127.0.0.1:8080/v1",
            "SCC_MODEL_NAME": "local-model",
            "SCC_MODEL_TIMEOUT_SECONDS": "12.5",
            "SCC_MODEL_MAX_TOKENS": "4096",
        })
        self.assertEqual(config.base_url, "http://127.0.0.1:8080/v1")
        self.assertEqual(config.model, "local-model")
        self.assertEqual(config.timeout_seconds, 12.5)
        self.assertEqual(config.max_tokens, 4096)
        self.assertIsNone(config.api_key)

    def test_requires_base_url_and_model(self):
        with self.assertRaisesRegex(ValidationError, "SCC_MODEL_BASE_URL"):
            ModelGatewayConfig.from_env({"SCC_MODEL_NAME": "x"})
        with self.assertRaisesRegex(ValidationError, "SCC_MODEL_NAME"):
            ModelGatewayConfig.from_env({"SCC_MODEL_BASE_URL": "http://localhost/v1"})

    def test_rejects_invalid_numeric_configuration(self):
        with self.assertRaisesRegex(ValidationError, "numeric"):
            ModelGatewayConfig.from_env({
                "SCC_MODEL_BASE_URL": "http://localhost/v1",
                "SCC_MODEL_NAME": "x",
                "SCC_MODEL_TIMEOUT_SECONDS": "slow",
            })

    def test_api_key_is_not_exposed_by_repr(self):
        config = ModelGatewayConfig.from_env({
            "SCC_MODEL_BASE_URL": "http://localhost/v1",
            "SCC_MODEL_NAME": "x",
            "SCC_MODEL_API_KEY": "secret-value",
        })
        self.assertNotIn("secret-value", repr(config))


if __name__ == "__main__":
    unittest.main()
