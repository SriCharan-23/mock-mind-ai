import unittest
from unittest.mock import patch

import app


class SupabaseClientInitTests(unittest.TestCase):
    def test_returns_none_when_client_initialization_fails(self):
        with patch("app.create_client", side_effect=AttributeError("boom")):
            self.assertIsNone(app._initialize_supabase_client("https://example.supabase.co", "fake-key"))

    def test_uses_default_client_initialization_when_available(self):
        with patch("app.create_client", return_value="client") as create_client_mock:
            self.assertEqual(
                app._initialize_supabase_client("https://example.supabase.co", "fake-key"),
                "client",
            )
            create_client_mock.assert_called_once_with("https://example.supabase.co", "fake-key")


if __name__ == "__main__":
    unittest.main()
