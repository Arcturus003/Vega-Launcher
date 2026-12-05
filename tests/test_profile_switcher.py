import unittest

from profile_store import sort_profiles_by_recent


class TestSortProfilesByRecent(unittest.TestCase):
    def test_sort_profiles_by_recent(self):
        profiles = {"a": {}, "b": {"last_played": 10}, "c": {"last_played": 30}, "d": {}}
        self.assertEqual(sort_profiles_by_recent(profiles), ["c", "b", "a", "d"])


if __name__ == "__main__":
    unittest.main()
