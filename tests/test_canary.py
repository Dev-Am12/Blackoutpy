"""Temporary canary test to prove CI can fail."""

import unittest


class CanaryTests(unittest.TestCase):
    """Temporary failing test removed in the follow-up commit."""

    def test_canary_fails(self):
        """Fail unconditionally so CI proves it can go red."""
        self.fail("canary: CI must be able to go red")


if __name__ == "__main__":
    unittest.main()
