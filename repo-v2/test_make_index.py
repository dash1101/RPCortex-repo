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


class Groups(unittest.TestCase):
    PKGS = [{'name': 'a-web', 'ver': '2.0', 'url': 'u/a-web.app', 'sha256': 'x', 'size': 1, 'replaces': 'web'},
            {'name': 'a-ask', 'ver': '2.0', 'url': 'u/a-ask.app', 'sha256': 'y', 'size': 2}]

    def test_a_group_carries_its_first_part_and_names_all_of_them(self):
        e, probs = make_index.group_entries({'a': {'desc': 'both', 'parts': ['a-web', 'a-ask']}}, self.PKGS)
        self.assertEqual(probs, [])
        self.assertEqual(len(e), 1)
        self.assertEqual((e[0]['name'], e[0]['parts'], e[0]['url'], e[0]['desc']), ('a', 'a-web,a-ask', 'u/a-web.app', 'both'))
        self.assertNotIn('replaces', e[0])          # the part's, not the group's

    def test_problems(self):
        for g in ({'parts': ['a-web'], 'desc': ''}, {'parts': [], 'desc': 'd'}, {'parts': 'a-web', 'desc': 'd'},
                  {'parts': ['a-web', 'nope'], 'desc': 'd'}, {'parts': ['g'], 'desc': 'd'},
                  {'parts': ['a-web', 'a-ask', 'x' * 30], 'desc': 'd'}):
            e, probs = make_index.group_entries({'g': g}, self.PKGS)
            self.assertEqual(e, [], repr(g))
            self.assertTrue(probs, repr(g))
        e, probs = make_index.group_entries({'a-web': {'parts': ['a-ask'], 'desc': 'd'}}, self.PKGS)
        self.assertEqual(e, [])
        self.assertTrue(any('name of a package' in p for p in probs))


if __name__ == '__main__':
    unittest.main()


FW = os.environ.get('RPCORTEX_DIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'RPCortex-v2'))
BUILT = os.path.join(FW, 'os', 'build_pico', 'apps')


@unittest.skipUnless(os.path.exists(os.path.join(BUILT, 'calc.app')) and
                     os.path.exists(os.path.join(FW, 'os', 'build_pico2_w', 'apps', 'wasm', 'calc.wasm')),
                     'needs a firmware checkout with built packages and their wasm builds')
class WasmBuilds(unittest.TestCase):
    """packages/wasm/<name>.wasm is listed in "builds" as wasm:<sha>:<size>."""

    def setUp(self):
        import hashlib
        import shutil
        import tempfile
        self.hashlib = hashlib
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        os.mkdir(os.path.join(self.dir, 'wasm'))
        shutil.copy(os.path.join(BUILT, 'calc.app'), self.dir)
        self.wasm = os.path.join(FW, 'os', 'build_pico2_w', 'apps', 'wasm', 'calc.wasm')
        self.old = make_index.PKG_DIR
        make_index.PKG_DIR = self.dir
        self.addCleanup(setattr, make_index, 'PKG_DIR', self.old)
        self.checker = make_index.wasm_checker(os.path.join(FW, 'tools', 'pkgcheck.py'))
        self.name, self.ver, _, _ = make_index.read_app_header(os.path.join(self.dir, 'calc.app'))

    def test_listed(self):
        import shutil
        shutil.copy(self.wasm, os.path.join(self.dir, 'wasm', 'calc.wasm'))
        builds, probs = make_index.target_builds(self.name, self.ver, 'calc.app', self.checker)
        blob = open(self.wasm, 'rb').read()
        self.assertEqual(probs, [])
        self.assertIn('wasm:%s:%d' % (self.hashlib.sha256(blob).hexdigest(), len(blob)), builds)

    def test_another_version_is_refused(self):
        import shutil
        shutil.copy(self.wasm, os.path.join(self.dir, 'wasm', 'calc.wasm'))
        builds, probs = make_index.target_builds(self.name, '0.0', 'calc.app', self.checker)
        self.assertNotIn('wasm:', builds)
        self.assertTrue(any('portable build is' in p for p in probs), probs)

    def test_not_a_module_is_refused(self):
        open(os.path.join(self.dir, 'wasm', 'calc.wasm'), 'wb').write(b'not wasm at all')
        builds, probs = make_index.target_builds(self.name, self.ver, 'calc.app', self.checker)
        self.assertNotIn('wasm:', builds)
        self.assertTrue(any('wasmcheck' in p for p in probs), probs)

    def test_none_is_fine(self):
        builds, probs = make_index.target_builds(self.name, self.ver, 'calc.app', self.checker)
        self.assertEqual((builds, probs), ('', []))
