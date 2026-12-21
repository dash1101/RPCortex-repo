# The rename from Nova D1 to Phylax D1: what a device that had NovaD1 installed
# must still have afterwards.
#
#   * novacore.migrate_registry copies Apps.NovaD1_* to Apps.PhylaxD1_*: only where
#     the new key is absent, never deleting, once per device, in ONE write.
#   * reg() runs it before the first read, so no setting is read before it moves.
#   * phylaxboard.pin() takes a full key under either prefix (invariant 2), and the
#     opt-in pins still have no default under either (invariant 1).
#   * phylaxmigrate.cleanup removes a NovaD1 left beside PhylaxD1 by exact path,
#     keeping PhylaxD1's own `novad1` alias and every other package's lines.
#   * the WiGLE export header carries the new brand and keeps its shape.
#
# The device side (registry.cfg on flash, /Packages, the live command table) is
# DEVICE-UNCONFIRMED; this proves the logic against the same data shapes.
import copy
import os
import shutil
import sys
import tempfile
import types
import _shims
_shims.install()
from _shims import T
import novacore
import phylaxboard
import phylaxmigrate
import novawardrive

t = T('test_migrate')


class FakeRegedit:
    """registry.cfg as regedit holds it: {section: {key: value}}, with a write
    counter. _read_disk hands back a copy, as a fresh parse would."""
    def __init__(self, cfg):
        self.disk = copy.deepcopy(cfg)
        self.writes = 0

    def _read_disk(self):
        return copy.deepcopy(self.disk)

    def load_config(self):
        return self._read_disk()

    def save_config(self, cfg):
        self.writes += 1
        self.disk = copy.deepcopy(cfg)

    def read(self, key):
        sec, k = key.split('.', 1)
        return self.disk.get(sec, {}).get(k)

    def save(self, key, value):
        sec, k = key.split('.', 1)
        self.disk.setdefault(sec, {})[k] = value
        self.writes += 1


def fresh():
    novacore._migrated = False


# --- registry copy-forward ------------------------------------------------------
old_cfg = {
    'Settings': {'Active_User': 'dash'},
    'Apps': {'NovaD1_PIN_sda': '8', 'NovaD1_Board': 'pico2w', 'NovaD1_Display': 'ssd1309',
             'NovaD1_Home': 'clock,ir', 'PhylaxD1_Display': 'sh1106', 'Other_Key': 'x'},
}
fresh()
r = FakeRegedit(old_cfg)
n = novacore.migrate_registry(r)
a = r.disk['Apps']
t.eq(n, 3, 'copies the three NovaD1 keys that have no new counterpart')
t.eq(a.get('PhylaxD1_PIN_sda'), '8', 'a pin override is carried forward')
t.eq(a.get('PhylaxD1_Board'), 'pico2w', 'the board profile is carried forward')
t.eq(a.get('PhylaxD1_Home'), 'clock,ir', 'the home layout is carried forward')
t.eq(a.get('PhylaxD1_Display'), 'sh1106', 'a key already set under the new name is NOT overwritten')
for k, v in old_cfg['Apps'].items():
    t.eq(a.get(k), v, 'old key {} is still there, unchanged'.format(k))
t.eq(r.disk['Settings'], old_cfg['Settings'], 'other sections are untouched')
t.eq(a.get('Other_Key'), 'x', 'other Apps keys are untouched')
t.eq(a.get(novacore.MIGRATED_KEY.split('.', 1)[1]), '1', 'the marker is set')
t.eq(r.writes, 1, 'the whole copy is ONE registry write')

# Once per process...
r.disk['Apps']['NovaD1_Late'] = 'y'
t.eq(novacore.migrate_registry(r), 0, 'a second call in the same boot does nothing')
t.eq(r.writes, 1, 'and writes nothing')
# ...and once per device: the marker stops the next boot.
fresh()
t.eq(novacore.migrate_registry(r), 0, 'the next boot sees the marker and copies nothing')
t.eq(r.writes, 1, 'and writes nothing')
t.ok('PhylaxD1_Late' not in r.disk['Apps'], 'a key written by the old package later is not resurrected')

# A device that never had NovaD1: the marker alone, one write.
fresh()
r2 = FakeRegedit({'Settings': {'Active_User': 'dash'}})
t.eq(novacore.migrate_registry(r2), 0, 'nothing to copy on a new device')
t.eq(r2.writes, 1, 'one write: the marker')
t.eq(r2.disk['Settings'], {'Active_User': 'dash'}, 'and the rest of the registry is kept')

# An unreadable store loses nothing and raises nothing.
fresh()
t.eq(novacore.migrate_registry(types.SimpleNamespace()), 0,
     'a regedit without load_config/save_config: no copy, no exception')

# reg() migrates BEFORE its first read, so the new key reads the old value.
fresh()
r3 = FakeRegedit(old_cfg)
real = sys.modules['regedit']
sys.modules['regedit'] = r3
try:
    t.eq(novacore.reg('Apps.PhylaxD1_Board', 'esp32s3'), 'pico2w',
         'the first reg() read sees the migrated value')
    fresh()
    r4 = FakeRegedit(old_cfg)
    sys.modules['regedit'] = r4
    novacore.save_reg('Apps.PhylaxD1_Contrast', '200')
    t.eq(r4.disk['Apps'].get('PhylaxD1_Board'), 'pico2w',
         'a save_reg() before any read migrates first too')
    t.eq(r4.disk['Apps'].get('PhylaxD1_Contrast'), '200', 'and then saves its own key')
finally:
    sys.modules['regedit'] = real
fresh()
novacore._migrated = True     # the rest of this file uses the flat shim registry

# --- phylaxboard: full keys under both prefixes ---------------------------------
_shims.set_reg({'Apps.PhylaxD1_Board': 'pico2w', 'Apps.PhylaxD1_PIN_spi_sck': '10',
                'Apps.PhylaxD1_SDA': '12'})
t.eq(phylaxboard.pin('spi_sck'), 10, 'short name reads the override')
t.eq(phylaxboard.pin('Apps.PhylaxD1_PIN_spi_sck'), 10, 'full new key reads the override')
t.eq(phylaxboard.pin('Apps.NovaD1_PIN_spi_sck'), 10, 'full OLD key resolves to the same pin')
t.eq(phylaxboard.pin('Apps.NovaD1_SDA'), 12, 'the old legacy I2C key resolves too')
t.eq(phylaxboard.pin('Apps.PhylaxD1_SDA'), 12, 'and the new legacy-shaped one')
t.eq(phylaxboard.source('Apps.NovaD1_PIN_spi_sck'), 'override', 'source() agrees for an old key')
for n_ in phylaxboard.OPT_IN:
    t.eq(phylaxboard.pin(n_), None, '{} has no default (OPT_IN)'.format(n_))
    t.eq(phylaxboard.pin('Apps.NovaD1_PIN_' + n_), None, '{} under the old key has no default either'.format(n_))
    t.eq(phylaxboard.pin('Apps.NovaD1_PIN_' + n_, 26), 26, "{} still takes a caller's fallback".format(n_))
phylaxboard.set_pin('Apps.NovaD1_PIN_buzzer', 9)
t.eq(_shims._REG.get('Apps.PhylaxD1_PIN_buzzer'), '9', 'a write through an old key lands on the new key')
t.ok('Apps.NovaD1_PIN_buzzer' not in _shims._REG, 'and never writes the old one')

# --- leftover NovaD1 beside PhylaxD1 ---------------------------------------------
tmp = tempfile.mkdtemp()
try:
    pk = os.path.join(tmp, 'Packages')
    os.makedirs(pk)

    def mkpkg(folder, name):
        d = os.path.join(pk, folder)
        os.makedirs(os.path.join(d, 'sub'))
        with open(os.path.join(d, 'package.cfg'), 'w') as f:
            f.write('pkg.name: {}\npkg.ver: 1.0\n'.format(name))
        with open(os.path.join(d, 'sub', 'x.py'), 'w') as f:
            f.write('#')
        return d

    old = mkpkg('NovaD1', 'NovaD1')
    new = mkpkg('PhylaxD1', 'PhylaxD1')
    near = mkpkg('NovaD1x', 'NovaD1x')        # a different package whose path shares a prefix
    other = mkpkg('NTP', 'NTP')
    lp = os.path.join(tmp, 'programs.lp')
    lines = [
        '# user commands',
        'novad1:{}/novad1.py:novad1'.format(old),
        'd1:{}/novad1.py:novad1'.format(old),
        'novagui:{}/novaservice.py:novagui'.format(old),
        'ntp:{}/ntp.py:ntp'.format(other),
        'phylaxd1:{}/phylaxd1.py:phylaxd1'.format(new),
        'novad1:{}/phylaxd1.py:phylaxd1'.format(new),
        'd1:{}/phylaxd1.py:phylaxd1'.format(new),
        'novagui:{}/novaservice.py:novagui'.format(new),
        'nx:{}/nx.py:nx'.format(near),
        '',
    ]
    with open(lp, 'w') as f:
        f.write('\n'.join(lines))

    sys.path.append(old)
    gone = phylaxmigrate.cleanup(pk, lp)
    t.eq(gone, [old], 'the old package directory is the one removed')
    t.ok(not os.path.exists(old), 'and it is gone from disk, files and subfolders')
    t.ok(os.path.exists(os.path.join(new, 'sub', 'x.py')), 'PhylaxD1 is untouched')
    t.ok(os.path.exists(near), 'a package whose folder merely starts the same is untouched')
    t.ok(os.path.exists(other), 'other packages are untouched')
    t.ok(old not in sys.path, "the old folder is off sys.path")
    after = open(lp).read().split('\n')
    t.eq(after, [lines[0]] + lines[4:], 'exactly the three old lines went; comments and order kept')
    t.ok('novad1:{}/phylaxd1.py:phylaxd1'.format(new) in after,
         "PhylaxD1's own novad1 alias survives (pkgmgr.uninstall would have taken it)")

    t.eq(phylaxmigrate.cleanup(pk, lp), [], 'a second run finds nothing to do')
    t.eq(open(lp).read().split('\n'), after, 'and leaves programs.lp as it was')

    # A lowercase folder from an older install is found by its package.cfg.
    low = mkpkg('novad1', 'NovaD1')
    with open(lp, 'a') as f:
        f.write('\nd1:{}/novad1.py:novad1'.format(low))
    t.eq(phylaxmigrate.cleanup(pk, lp), [low], 'a differently-cased folder of the old package is found')
    t.ok('{}/'.format(low) not in open(lp).read(), 'and its line removed')

    # Without PhylaxD1 installed it touches nothing at all.
    shutil.rmtree(new)
    keep = mkpkg('NovaD1', 'NovaD1')
    t.eq(phylaxmigrate.cleanup(pk, lp), [], 'no PhylaxD1 here: nothing is removed')
    t.ok(os.path.exists(keep), 'the old package is left alone')
finally:
    shutil.rmtree(tmp)

# --- WiGLE export ---------------------------------------------------------------
h = novawardrive.wigle_header().split('\n')
t.eq(h[0], 'WigleWifi-1.4,appRelease=phylaxd1,model=PhylaxD1,release=1.0,'
           'device=PhylaxD1,display=,board=rp2350,brand=Phylax', 'WiGLE pre-amble names Phylax')
t.eq(len(h[0].split(',')), 8, 'and keeps its eight fields')
t.ok(h[1].startswith('MAC,SSID,AuthMode,FirstSeen,'), 'the column line is unchanged')

sys.exit(t.done())
