# Desc: Phylax D1 — one-time clean-up after the rename from Nova D1.
# File: /Packages/PhylaxD1/phylaxmigrate.py
#
# The package was called NovaD1 (/Packages/NovaD1) and is PhylaxD1
# (/Packages/PhylaxD1). There are two ways a device arrives here:
#
#   * `pkg upgrade`. The index keeps a NovaD1 entry that points at the PhylaxD1
#     archive, so pkgmgr removes NovaD1 (keeping its registry keys and autostart
#     lines, as on any upgrade) and installs PhylaxD1. Nothing is left over.
#   * an older NovaD1's own updater (`novad1 selfupdate`, or the update row in
#     its GUI). That installs the PhylaxD1 archive BESIDE NovaD1, because the
#     names differ. programs.lp is read last-entry-wins, so after the restart
#     PhylaxD1's `novad1`, `d1` and `novagui` lines are the ones that run — and
#     the old directory and its lines are left behind. This removes them.
#
# The registry needs nothing from here: novacore copies Apps.NovaD1_* forward on
# its first read. The data under /Vela/nova (and /sd/nova) never moved.
#
# Deliberately NOT pkgmgr.uninstall('NovaD1'): it stops every service whose name
# matches one of the package's commands (novad1, d1, novagui — the ones PhylaxD1
# is running right now) and drops every programs.lp line CONTAINING 'novad1',
# which includes PhylaxD1's own `novad1:` alias. This removes only lines whose
# path is inside the old directory, and leaves services, autostart lines and
# registry keys alone.
#
# Host-tested in test_migrate.py; on a device it is DEVICE-UNCONFIRMED.
#
# MicroPython-safe: no f-strings, positional str.split(), .format() only.

import sys

PACKAGES = '/Packages'
PROGRAMS_LP = '/Core/Launchpad/programs.lp'
OLD_NAME = 'novad1'            # pkg.name, compared case-insensitively

_done = False


def _uos():
    try:
        import uos
        return uos
    except ImportError:
        import os
        return os


def _is_dir(u, path):
    try:
        return (u.stat(path)[0] & 0x4000) != 0
    except OSError:
        return False


def _rmtree(u, path):
    for name in u.listdir(path):
        p = path + '/' + name
        if _is_dir(u, p):
            _rmtree(u, p)
        else:
            u.remove(p)
    try:
        u.rmdir(path)
    except AttributeError:
        import os
        os.rmdir(path)


def _cfg_name(path):
    try:
        with open(path + '/package.cfg') as f:
            for ln in f.read().split('\n'):
                if ln.startswith('pkg.name') and ':' in ln:
                    return ln.split(':', 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return ''


def leftover_dirs(packages=PACKAGES):
    """Every directory under `packages` whose package.cfg names the old package.

    By name, not by path: the filesystem is case-sensitive and older installs did
    not always agree on the folder's case, so /Packages/NovaD1 and /Packages/novad1
    are both found — and a folder that is not the old package is never touched."""
    u = _uos()
    out = []
    try:
        names = u.listdir(packages)
    except OSError:
        return out
    for n in names:
        p = packages + '/' + n
        if _is_dir(u, p) and _cfg_name(p).lower() == OLD_NAME:
            out.append(p)
    return out


def strip_programs(dirs, programs=PROGRAMS_LP):
    """Drop the programs.lp lines whose module path is inside one of `dirs`.

    A line is `name:/path/to/module.py:function`. Only an exact directory match
    counts (`/Packages/NovaD1/` is not a prefix of `/Packages/NovaD1x/...`), and
    comments, blank lines and every other package's lines are kept as they are.
    Returns how many lines went."""
    try:
        with open(programs) as f:
            lines = f.read().split('\n')
    except OSError:
        return 0
    prefixes = [d.rstrip('/') + '/' for d in dirs]
    kept = []
    gone = 0
    for ln in lines:
        s = ln.strip()
        path = ''
        if s and not s.startswith('#') and ':' in s:
            path = s.split(':', 2)[1].strip()
        if path and any(path.startswith(pre) for pre in prefixes):
            gone += 1
            continue
        kept.append(ln)
    if gone:
        with open(programs, 'w') as f:
            f.write('\n'.join(kept))
    return gone


def _reload_commands(programs):
    """Re-read programs.lp into the running shell's command table, so a command
    the old lines used to point at resolves to PhylaxD1's without a restart.
    PhylaxD1 registers every name NovaD1 did, so nothing is left dangling."""
    lp = sys.modules.get('Core.launchpad') or sys.modules.get('launchpad')
    if lp is not None and hasattr(lp, '_load_lp'):
        try:
            lp._load_lp(programs)
        except Exception:
            pass


def cleanup(packages=PACKAGES, programs=PROGRAMS_LP):
    """Remove a NovaD1 left beside PhylaxD1. Returns the directories removed.

    Only when PhylaxD1 itself is installed: run from a copy that is not (a test,
    the PC mock) it does nothing to the filesystem it finds."""
    u = _uos()
    if not _is_dir(u, packages + '/PhylaxD1'):
        return []
    dirs = leftover_dirs(packages)
    if not dirs:
        return []
    strip_programs(dirs, programs)
    for d in dirs:
        try:
            _rmtree(u, d)
        except OSError:
            pass
        if d in sys.path:
            sys.path.remove(d)
    _reload_commands(programs)
    return dirs


def run():
    """Once per boot, from each entry point (the command and the GUI service)."""
    global _done
    if _done:
        return []
    _done = True
    try:
        import novacore
        novacore.migrate_registry()
    except Exception:
        pass
    try:
        return cleanup()
    except Exception:
        return []
