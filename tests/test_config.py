import importlib
import os
import sys
from unittest import TestCase, mock


class SettingsAuthDefaultTests(TestCase):
    def tearDown(self) -> None:
        sys.modules.pop("server.config", None)

    def test_auth_disabled_by_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            config = importlib.import_module("server.config")
            settings = config.Settings.from_env()
            self.assertFalse(settings.enable_auth)
            self.assertFalse(config.get_settings().enable_auth)

    def test_auth_enabled_when_env_true(self) -> None:
        with mock.patch.dict(os.environ, {"GATEWAY_ENABLE_AUTH": "true"}, clear=True):
            config = importlib.import_module("server.config")
            settings = config.Settings.from_env()
            self.assertTrue(settings.enable_auth)
            self.assertTrue(config.get_settings().enable_auth)
