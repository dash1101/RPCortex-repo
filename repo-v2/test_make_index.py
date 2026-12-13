#!/usr/bin/env python3
"""What a package needs of the firmware, as make_index writes it: python3 test_make_index.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_index  # noqa: E402


class CompatFields(unittest.TestCase):
    def run_one(self, info):
        entry = {}
        return entry, make_index.compat_fields('pkg', info, entry)

    def test_nothing_declared_writes_nothing(self):
        entry, probs = self.run_one({})
        self.assertEqual(entry, {})
        self.assertEqual(probs, [])

    def test_minos(self):
        for v in ('2.0', '2.0.1130', '2.1'):
            entry, probs = self.run_one({'minos': v})
            self.assertEqual((entry, probs), ({'minos': v}, []), v)
        for v in ('v2.0.1130', '2.0.1130-beta', '2', '', 2.0):
            entry, probs = self.run_one({'minos': v})
            self.assertEqual(entry, {}, v)
            self.assertTrue(probs, v)

    def test_needs(self):
        entry, probs = self.run_one({'needs': 'tunnel, tabs'})
        self.assertEqual((entry, probs), ({'needs': 'tunnel,tabs'}, []))
        for v in ('teleport', 'tunnel,,tabs', '', ['tunnel']):
            entry, probs = self.run_one({'needs': v})
            self.assertEqual(entry, {}, v)
            self.assertTrue(probs, v)

    def test_wifi_is_refused_because_the_bridge_is_a_network_too(self):
        entry, probs = self.run_one({'needs': 'wifi'})
        self.assertEqual(entry, {})
        self.assertIn('bridge', probs[0])

    def test_needs_that_would_not_fit_on_the_board_is_refused(self):
        entry, probs = self.run_one({'needs': 'bluetooth,btclassic,btaudio,tunnel,peripherals'})
        self.assertEqual(entry, {})
        self.assertTrue(any('at most' in p for p in probs))

    def test_replaces(self):
        entry, probs = self.run_one({'replaces': 'browse, ask,websearch'})
        self.assertEqual((entry, probs), ({'replaces': 'browse,ask,websearch'}, []))
        for v in ('', ',', 'a,,b', 'Browse', 'pkg', 'has space', 5, 'x' * 40):
            entry, probs = self.run_one({'replaces': v})
            self.assertEqual(entry, {}, repr(v))
            self.assertTrue(probs, repr(v))


if __name__ == '__main__':
    unittest.main()
