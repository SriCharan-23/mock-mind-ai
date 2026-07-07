import unittest

from app import _friendly_auth_error


class FakeAuthError(Exception):
    def __init__(self, message: str):
        super().__init__("Auth API error")
        self.message = message


class FriendlyAuthErrorTests(unittest.TestCase):
    def test_uses_exception_message_when_present(self):
        error = FakeAuthError("Email not confirmed")
        self.assertEqual(
            _friendly_auth_error(error),
            "Please confirm your email before logging in.",
        )

    def test_returns_generic_message_for_unknown_errors(self):
        error = FakeAuthError("unexpected failure")
        self.assertEqual(
            _friendly_auth_error(error),
            "Something went wrong. Please try again.",
        )


if __name__ == "__main__":
    unittest.main()
