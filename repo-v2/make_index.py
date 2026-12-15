#!/usr/bin/env python3
"""
make_index.py — build the RPCortex v2 package index.

A v2 package is a single relocatable ELF object (.app) that the OS loads at
runtime. Its name, version and ABI live in an RpcAppHeader inside the file, so
this reads them straight out of the binary rather than out of a sidecar config.
There is no second place for the version to be wrong.

    ./make_index.py                 rebuild index.json from packages/
    ./make_index.py --check         verify the index matches, change nothing

A WebAssembly app (.wasm) is a package too: one file for every board, run by the
`wasm` package. Its name, version and help line come from its rpc_app section,
it is listed with "arch": "wasm", and it is checked by the firmware tree's
tools/wasmcheck.py (beside pkgcheck.py) instead of pkgcheck.

Descriptions come from meta.json, keyed by package name — the one thing that is
not derivable from the binary.

ONE PACKAGE, A BUILD PER TARGET. packages/<name>.app is the portable armv6m build
(Cortex-M0+, runs on every Pico): it is the entry's own url, sha256 and size, and
the build firmware from before targets installs. packages/armv8m/<name>.app, when
there is one, is the same package built for the RP2350's Cortex-M33 (the firmware
tree's tools/pkgbuild.py makes both). It is listed in the entry's "builds" string,
"armv8m:<sha256>:<size>", and its URL is <directory of url>/armv8m/<file name>.
A board downloads only the build it runs best (os/core/repoindex.cpp,
repo_pick_build). "builds" is a plain string on purpose: older firmware reads every
key/value pair inside an entry as the entry's own, nested ones included, so a
nested "url" or "sha256" would replace the real one there.

The index is written one package per line, not indented: older firmware reads at
most 16383 bytes of it, and this refuses to write one larger than INDEX_LIMIT.
"""

import argparse
import hashlib
import re
import json
import os
import struct
import sys

HERE     = os.path.dirname(os.path.abspath(__file__))
PKG_DIR  = os.path.join(HERE, 'packages')
INDEX    = os.path.join(HERE, 'index.json')
META     = os.path.join(HERE, 'meta.json')

BASE_URL = ('https://raw.githubusercontent.com/dash1101/RPCortex-repo'
            '/main/repo-v2/packages/')

RPC_APP_MAGIC = 0x52504341        # 'RPCA'
HEADER_SECTION = '.rpc_app_header'

# ARM EABI attribute values we accept. ARMv6-M runs on both the RP2040 (M0+) and
# the RP2350 (M33), so packages are built for it and one binary serves every
# board. An ARMv7/v8-M package would hard-fault on an M0+ rather than fail
# cleanly, so it is rejected here instead of at install time on someone's device.
PORTABLE_ARCH = 'v6S-M'

# Per-target builds beside the portable one: directory -> the Tag_CPU_name it must
# carry and the target the header must claim (RpcAppHeader.flags bits 16-19).
TARGET_DIRS = {'armv8m': ('v8-M.MAIN', 1)}

# Older firmware reads 16383 bytes of the index (INDEX_MAX in os/shell/pkgrepo.h);
# what is past that is not there for it. Kept well short so packages can be added.
INDEX_LIMIT = 15000


def _elf_sections(data):
    """Yield (name, offset, size) for every section in a 32-bit little-endian ELF."""
    if data[:4] != b'\x7fELF' or data[4] != 1 or data[5] != 1:
        raise ValueError('not a 32-bit little-endian ELF')
    e_shoff, = struct.unpack_from('<I', data, 0x20)
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from('<HHH', data, 0x2E)
    if not e_shoff or not e_shnum:
        raise ValueError('no section headers')

    def sh(i):
        off = e_shoff + i * e_shentsize
        name, _typ, _flags, _addr, offset, size = struct.unpack_from('<IIIIII', data, off)
        return name, offset, size

    _, strtab_off, strtab_size = sh(e_shstrndx)
    strtab = data[strtab_off:strtab_off + strtab_size]
    for i in range(e_shnum):
        name_off, offset, size = sh(i)
        end = strtab.find(b'\0', name_off)
        yield strtab[name_off:end].decode('utf-8', 'replace'), offset, size


def read_app_header(path):
    """Pull name / version / ABI out of a .app's RpcAppHeader."""
    with open(path, 'rb') as f:
        data = f.read()
    for name, offset, size in _elf_sections(data):
        if name != HEADER_SECTION:
            continue
        if size < 44:
            raise ValueError('%s is too small (%d bytes)' % (HEADER_SECTION, size))
        blob = data[offset:offset + size]
        magic, major, minor = struct.unpack_from('<IHH', blob, 0)
        if magic != RPC_APP_MAGIC:
            raise ValueError('bad magic 0x%08x — not an RPCortex package' % magic)
        app_name = blob[8:32].split(b'\0')[0].decode('utf-8', 'replace')
        version  = blob[32:44].split(b'\0')[0].decode('utf-8', 'replace')
        return app_name, version, major, minor


def read_target_bits(path):
    """The target the header claims (RpcAppHeader.flags bits 16-19; 0 = armv6m)."""
    data = open(path, 'rb').read()
    for name, offset, size in _elf_sections(data):
        if name == HEADER_SECTION and size >= 48:
            flags, = struct.unpack_from('<I', data, offset + 44)
            return (flags >> 16) & 0xF
    return None
    raise ValueError('no %s section — was this built against rpc_app.h?' % HEADER_SECTION)


def read_arch(path):
    """The ARM architecture tag, so a non-portable package can be refused.

    Rather than decode the ULEB128 attribute encoding, this looks for the
    Tag_CPU_name string the toolchain writes into the section. The case of that
    string is not stable — GCC emits "6S-M" for cortex-m0plus but "8-M.MAIN" for
    cortex-m33 — so the comparison is case-insensitive. Getting that wrong is how
    an M33 package reported as "unknown" instead of by name.

    Unknown is still refused: failing closed is the only safe default when the
    consequence of being wrong is a hard fault on someone's device.
    """
    with open(path, 'rb') as f:
        data = f.read()
    for name, offset, size in _elf_sections(data):
        if name != '.ARM.attributes':
            continue
        blob = data[offset:offset + size].upper()
        for cand in (b'6S-M', b'6-M', b'7E-M', b'7-M', b'8-M.MAIN', b'8-M.BASE'):
            if cand in blob:
                return 'v' + cand.decode()
    return 'unknown'


def pkgcheck_all(paths, checker):
    """Every package through the firmware tree's checker (tools/pkgcheck.py): nothing
    reaches past the ABI. Returns the problems, one line per refused package."""
    if not checker or not os.path.exists(checker):
        return ['tools/pkgcheck.py not found (looked at %s); the packages were not checked. '
                'Pass --pkgcheck <path> or keep the RPCortex-v2 checkout beside this one.'
                % (checker or '?')]
    sys.path.insert(0, os.path.dirname(os.path.abspath(checker)))
    import pkgcheck
    abi = pkgcheck.load_abi()
    out = []
    for path in paths:
        found = pkgcheck.check(path, abi)
        errors = [m for sev, _w, m in found if sev == 'error']
        stem = os.path.splitext(os.path.basename(path))[0]
        if errors and stem not in pkgcheck.DELIBERATE:
            out.append('%s: refused by pkgcheck: %s' % (os.path.basename(path), '; '.join(errors[:3])))
    return out


def wasm_checker(checker):
    """tools/wasmcheck.py from the same firmware checkout as pkgcheck, or None."""
    if not checker:
        return None
    path = os.path.join(os.path.dirname(os.path.abspath(checker)), 'wasmcheck.py')
    if not os.path.exists(path):
        return None
    sys.path.insert(0, os.path.dirname(path))
    import wasmcheck
    return wasmcheck


def wasm_entry(path, fname, meta, wasmcheck):
    """(index entry or None, [problems]) for one .wasm."""
    if wasmcheck is None:
        return None, ['%s: tools/wasmcheck.py not found beside pkgcheck.py; not checked' % fname]
    res = wasmcheck.check(path, wasmcheck.load_api())
    if res['errors']:
        return None, ['%s: refused by wasmcheck: %s' % (fname, '; '.join(res['errors'][:3]))]
    app = res['app']
    if fname != app['name'] + '.wasm':
        return None, ['%s: names itself %s; the file must be %s.wasm' % (fname, app['name'], app['name'])]
    blob = open(path, 'rb').read()
    info = meta.get(app['name'], {})
    entry = {
        'name':   app['name'],
        'ver':    app['version'],
        'desc':   info.get('desc', app['help']),
        'kind':   info.get('kind', 'app'),
        'author': info.get('author', 'dash1101'),
        # The rpc import module's version it was checked against, not the
        # native ABI: a WebAssembly app never calls the firmware directly.
        'abi':    'rpc 1.0',
        # Every board runs it, through the wasm package.
        'arch':   'wasm',
        'size':   len(blob),
        'sha256': hashlib.sha256(blob).hexdigest(),
        'url':    BASE_URL + fname,
    }
    probs = compat_fields(app['name'], info, entry)
    if probs:
        return None, probs
    return entry, ['%s: warning: %s' % (fname, w) for w in res['warnings']]


# What a package needs of the firmware, from meta.json, written only when set.
# Plain strings: every v2 firmware skips a key it does not know, so boards from
# before these keys still read the entry (and install it, as before).
#   "minos": "2.0.1130"   the oldest RPCortex it runs on (MAJOR.MINOR or MAJOR.MINOR.BUILD)
#   "needs": "tunnel"     firmware features by their `features` names, comma-separated
#   "replaces": "browse"  packages this one takes the place of; `pkg upgrade` moves a board over
FEATURES = ('wifi', 'bluetooth', 'btclassic', 'btaudio', 'ssh', 'tunnel', 'sd',
            'peripherals', 'tabs', 'drivers')
NEEDS_MAX = 39          # RepoEntry.needs holds 40 bytes; longer and the entry is not offered


def compat_fields(name, info, entry):
    """Copy minos, needs and replaces from meta.json into the entry; problems with them."""
    problems = []
    minos = info.get('minos')
    if minos is not None:
        if not isinstance(minos, str) or not re.fullmatch(r'\d+\.\d+(\.\d+)?', minos):
            problems.append('%s: minos %r is not MAJOR.MINOR or MAJOR.MINOR.BUILD' % (name, minos))
        else:
            entry['minos'] = minos
    replaces = info.get('replaces')
    if replaces is not None:
        # The packages this one takes the place of: `pkg upgrade` installs it on a board
        # that has any of them, then removes those.
        names = [n.strip() for n in replaces.split(',')] if isinstance(replaces, str) else []
        joined = ','.join(names)
        if not names or not all(re.fullmatch(r'[a-z0-9_-]+', n) for n in names):
            problems.append('%s: replaces %r is not a comma-separated list of package names' % (name, replaces))
        elif name in names:
            problems.append('%s: replaces itself' % name)
        elif len(joined) > NEEDS_MAX:
            problems.append('%s: replaces is %d characters; at most %d fit' % (name, len(joined), NEEDS_MAX))
        else:
            entry['replaces'] = joined
    needs = info.get('needs')
    if needs is not None:
        names = [n.strip() for n in needs.split(',')] if isinstance(needs, str) else []
        if not names or not all(names):
            problems.append('%s: needs %r is not a comma-separated list of features' % (name, needs))
        else:
            for n in names:
                if n == 'wifi':
                    # A board without Wi-Fi still has a network, through the bridge
                    # of the computer it is plugged into; packages use fw_http_* either way.
                    problems.append('%s: needs wifi would hide it from boards that reach the '
                                    'network through the bridge; leave it out' % name)
                elif n not in FEATURES:
                    problems.append('%s: needs %r, which is not a feature (%s)' % (name, n, ', '.join(FEATURES)))
            joined = ','.join(names)
            if len(joined) > NEEDS_MAX:
                problems.append('%s: needs is %d characters; at most %d fit' % (name, len(joined), NEEDS_MAX))
            if not problems:
                entry['needs'] = joined
    return problems


def target_builds(name, version, fname, wasmcheck=None):
    """("armv8m:<sha>:<size>,...", [problems]) for the per-target builds of one
    package: each the same name and version as the portable build, its code the
    target's, its header saying so.

    packages/wasm/<name>.wasm, when there is one, is the same package built as a
    WebAssembly app (the firmware tree's tools/pkgwasm.py), for the boards that run
    no ARM code: the ESP32-S3. A board ranks it below any native build, so the
    Picos keep theirs. Checked by tools/wasmcheck.py, and its name and version must
    be the portable build's."""
    out, problems = [], []
    for target, (cpu, bits) in sorted(TARGET_DIRS.items()):
        path = os.path.join(PKG_DIR, target, fname)
        if not os.path.exists(path):
            continue
        try:
            n, v, _major, _minor = read_app_header(path)
        except ValueError as e:
            problems.append('%s/%s: %s' % (target, fname, e))
            continue
        if (n, v) != (name, version):
            problems.append('%s/%s: is %s %s, but the portable build is %s %s'
                            % (target, fname, n, v, name, version))
            continue
        arch, claimed = read_arch(path), read_target_bits(path)
        if arch != cpu or claimed != bits:
            problems.append('%s/%s: built for %s (header target %s), not %s'
                            % (target, fname, arch, claimed, target))
            continue
        blob = open(path, 'rb').read()
        out.append('%s:%s:%d' % (target, hashlib.sha256(blob).hexdigest(), len(blob)))
    wname = os.path.splitext(fname)[0] + '.wasm'
    wpath = os.path.join(PKG_DIR, 'wasm', wname)
    if os.path.exists(wpath):
        if wasmcheck is None:
            problems.append('wasm/%s: tools/wasmcheck.py not found beside pkgcheck.py; not listed' % wname)
        else:
            res = wasmcheck.check(wpath, wasmcheck.load_api())
            app = res.get('app') or {}
            if res['errors']:
                problems.append('wasm/%s: refused by wasmcheck: %s' % (wname, '; '.join(res['errors'][:3])))
            elif (app.get('name'), app.get('version')) != (name, version):
                problems.append('wasm/%s: is %s %s, but the portable build is %s %s'
                                % (wname, app.get('name'), app.get('version'), name, version))
            else:
                blob = open(wpath, 'rb').read()
                out.append('wasm:%s:%d' % (hashlib.sha256(blob).hexdigest(), len(blob)))
    return ','.join(out), problems


def render(index):
    """One package per line: readable in a diff, and a fraction of the indented size."""
    head = {k: v for k, v in index.items() if k != 'packages'}
    lines = [json.dumps(p, separators=(',', ':'), ensure_ascii=False) for p in index['packages']]
    body = json.dumps(head, separators=(',', ':'))[:-1]
    return body + ',"packages":[\n' + ',\n'.join(lines) + '\n]}\n'


def group_entries(groups, packages):
    """Entries for the groups in meta.json's "_groups": a name that installs several packages.

    {"comet": {"desc": "...", "parts": ["comet-web", "comet-search", "comet-ask"]}}

    The entry has no file of its own, but an entry needs a url, so it carries the first
    part's (a firmware from before groups installs that one part and no more). Returns
    the entries and the problems."""
    entries, problems = [], []
    by_name = {p['name']: p for p in packages}
    for gname in sorted(groups):
        g = groups[gname]
        parts = g.get('parts')
        if not isinstance(parts, list) or not parts or not all(isinstance(x, str) for x in parts):
            problems.append('%s: a group needs a list of parts' % gname)
            continue
        missing = [x for x in parts if x not in by_name]
        joined = ','.join(parts)
        if gname in by_name:
            problems.append('%s: a group has the name of a package' % gname)
        elif gname in parts:
            problems.append('%s: a group cannot contain itself' % gname)
        elif missing:
            problems.append('%s: parts not in the repository: %s' % (gname, ', '.join(missing)))
        elif len(joined) > NEEDS_MAX:
            problems.append('%s: parts is %d characters; at most %d fit' % (gname, len(joined), NEEDS_MAX))
        elif not g.get('desc'):
            problems.append('%s: no description in meta.json' % gname)
        else:
            e = dict(by_name[parts[0]])
            e['name'] = gname
            e['desc'] = g['desc']
            e['parts'] = joined
            for k in ('replaces', 'minos', 'needs', 'class'):
                e.pop(k, None)
            entries.append(e)
    return entries, problems


def build(check_only=False, checker=None):
    if not os.path.isdir(PKG_DIR):
        sys.exit('no packages/ directory at %s' % PKG_DIR)

    meta = {}
    if os.path.exists(META):
        with open(META) as f:
            meta = json.load(f)

    packages, problems = [], []
    wasmchecker = wasm_checker(checker)
    for fname in sorted(os.listdir(PKG_DIR)):
        if fname.endswith('.wasm'):
            entry, why = wasm_entry(os.path.join(PKG_DIR, fname), fname, meta, wasmchecker)
            if entry:
                packages.append(entry)
            problems += why
            continue
        if not fname.endswith('.app'):
            continue
        path = os.path.join(PKG_DIR, fname)
        try:
            name, version, major, minor = read_app_header(path)
        except ValueError as e:
            problems.append('%s: %s' % (fname, e))
            continue

        arch = read_arch(path)
        if arch != PORTABLE_ARCH:
            problems.append(
                '%s: built for %s, not %s. An ARMv7/v8-M package hard-faults on '
                'an RP2040 instead of failing cleanly — rebuild it with '
                '-mcpu=cortex-m0plus.' % (fname, arch, PORTABLE_ARCH))
            continue

        blob = open(path, 'rb').read()
        info = meta.get(name, {})
        builds, why = target_builds(name, version, fname, wasmchecker)
        problems += why
        entry = {
            'name':   name,
            'ver':    version,
            'desc':   info.get('desc', ''),
            # Diagnostics and worked examples, marked so they can be told apart
            # from packages someone would actually want. They exist to prove the
            # OS works and are the first thing to drop from a release.
            'kind':   info.get('kind', 'app'),
            'author': info.get('author', 'dash1101'),
            'abi':    '%d.%d' % (major, minor),
            # The offer target, which is NOT the same question as read_arch above.
            # read_arch checks what instructions the binary CONTAINS, and every
            # package here is built for ARMv6-M so it never hard-faults on an M0+.
            # This field is which boards the package is OFFERED to, and defaults to
            # armv6m — an ARMv6-M binary runs on every board, so the permissive
            # value is right for anything portable. A package can narrow it in
            # meta.json: novad1 is position-independent and lives in a flash slot
            # (RP2350-only), so it is offered as armv8m even though its machine is
            # armv6m like the rest. pkgrepo's arch check treats armv6m as running
            # everywhere and armv8m as RP2350-only, which is exactly this split.
            'arch':   info.get('arch', 'armv6m'),
            'size':   len(blob),
            'sha256': hashlib.sha256(blob).hexdigest(),
            'url':    BASE_URL + fname,
        }
        if builds:
            entry['builds'] = builds
        # A driver's class ("display", "sensor"...): `driver list` groups the
        # repository's drivers by it, and showed an empty column without it.
        if info.get('class'):
            entry['class'] = info['class']
        problems += compat_fields(name, info, entry)
        packages.append(entry)
        if not info.get('desc'):
            problems.append('%s: no description in meta.json' % name)

    gentries, gprobs = group_entries(meta.get('_groups', {}), packages)
    packages += gentries
    problems += gprobs

    # Nothing is published that reaches past the ABI: on an RP2040 a package runs
    # with the OS's own privileges, so this check is what stands in for the sandbox.
    checked = [os.path.join(PKG_DIR, f) for f in sorted(os.listdir(PKG_DIR)) if f.endswith('.app')]
    for target in sorted(TARGET_DIRS):
        d = os.path.join(PKG_DIR, target)
        if os.path.isdir(d):
            checked += [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.endswith('.app')]
    refused = pkgcheck_all(checked, checker)
    problems += refused

    index = {
        'name':       'RPCortex Package Repository',
        'format':     3,
        'maintainer': 'dash1101',
        'packages':   packages,
    }
    text = render(index)
    if len(text.encode()) > INDEX_LIMIT:
        problems.append('index.json would be %d bytes; older firmware reads 16383 of it and '
                        'this keeps it under %d' % (len(text.encode()), INDEX_LIMIT))
        refused = refused + ['too big']

    for p in problems:
        print('  ! ' + p, file=sys.stderr)

    if check_only:
        current = open(INDEX).read() if os.path.exists(INDEX) else ''
        if current != text:
            print('index.json is out of date — run make_index.py', file=sys.stderr)
            return 1
        print('index.json is up to date (%d package(s))' % len(packages))
        return 1 if problems else 0

    # A refused package (or no checker to ask) leaves index.json as it was. It used
    # to be written anyway with only the exit status saying no, so a run whose
    # warnings nobody read listed tailnet 0.1 while the checker was refusing it.
    if refused:
        print('index.json NOT written: fix or remove the refused package(s) above', file=sys.stderr)
        return 1
    with open(INDEX, 'w') as f:
        f.write(text)
    print('wrote index.json — %d package(s)' % len(packages))
    for p in packages:
        print('  %-16s %-8s %6d B  %-7s %s' % (p['name'], p['ver'], p['size'], p['arch'],
                                            ' '.join(b.split(':')[0] for b in p.get('builds', '').split(',') if b)))
    print('  %d bytes' % len(text.encode()))
    return 1 if problems else 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--check', action='store_true',
                    help='verify index.json is current; do not write it')
    ap.add_argument('--pkgcheck', default=os.path.join(HERE, '..', '..', 'RPCortex-v2', 'tools',
                                                       'pkgcheck.py'),
                    help='the package checker (default: a RPCortex-v2 checkout beside this repo)')
    a = ap.parse_args()
    sys.exit(build(a.check, a.pkgcheck))
