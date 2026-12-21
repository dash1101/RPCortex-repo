# Desc: Phylax D1 wrapper — turns RPCortex into the Phylax D1 multi-tool
# File: /Packages/PhylaxD1/phylaxd1.py
# Version: 0.4.0  (rotating-shelf UI, live clock, IRQ encoder, WiFi app, homepage cfg)
# Author: dash1101
#
# The Phylax D1 is RPCortex Vela running headless with this wrapper on top
# (NovaLabs/docs/novad1-dev-plan.md). The UI is built on a portable 1-bit canvas
# rendered to an SH1106/SSD1306 OLED (or a PC mock), driven by an EC11 encoder +
# 3 buttons, and is designed to run as a BACKGROUND SERVICE so the serial shell
# stays free. Everything is config-driven + shell-controllable.
#
#   phylaxd1 scan    — I2C-probe for known modules
#   phylaxd1 setup   — enable headless boot (autonomy) + register the GUI
#   phylaxd1 status  — show what's configured
#   phylaxd1 gui     — launch the Phylax GUI (on-device; needs the OLED)
#
# MicroPython-safe: no f-strings, positional str.split(), .format() only.

import sys

# Sibling modules (novacanvas/display/novagui/...) live beside this file.
if '/Packages/PhylaxD1' not in sys.path:
    sys.path.append('/Packages/PhylaxD1')

_I2C_KNOWN = {
    0x3c: ('display', 'OLED (SH1106/SSD1306)'),
    0x3d: ('display', 'OLED (alt address)'),
    0x68: ('rtc', 'DS3231 RTC'),
    0x24: ('nfc', 'PN532 NFC/RFID'),
    0x48: ('nfc', 'PN532 NFC/RFID (alt)'),
}

# Pin defaults live in phylaxboard's board profiles, not here. 3 buttons total
# (encoder SW + 2); on the ESP32-S3 btn2=16 keeps GPIO15 free for the SD CS.
_INPUT_NAMES = ('enc_a', 'enc_b', 'enc_sw', 'btn1', 'btn2')

# Splash + boot-check play ONCE per boot (module globals persist across service
# respawns in the same session, reset on a real reboot — exactly what we want).


def _w(s):
    sys.stdout.write(s)


def _out():
    try:
        from RPCortex import info, ok, warn, error, multi
        return info, ok, warn, error, multi
    except Exception:
        def p(m, **k): _w(str(m) + '\r\n')
        return p, p, p, p, p


from novacore import reg as _reg
import phylaxboard
# The GUI runner lives in novaservice so the autostarted GUI does not pull this
# whole command module into RAM. Imported here only so `d1 gui` / `d1 service` /
# `d1 web` keep behaving exactly as before.
from novaservice import (_nlog, _save_err, _clear_err, _open_i2c, _scan_i2c,
                         _detect_modules, _input_pins, _build_ui,
                         _boot_or_recover, _seed_scripts, set_web,
                         _gui_service, _i2c_pins, _state_provider)  # noqa


def _ensure_dir(p):
    import uos
    try:
        uos.mkdir(p)
    except OSError:
        pass


def _nova_base():
    """Phylax D1's data root: the SD card if mounted, else flash under the OS root."""
    try:
        import sdmgr
        if sdmgr.is_mounted():
            _ensure_dir('/sd/nova')
            return '/sd/nova'
    except Exception:
        pass
    _ensure_dir('/Vela/nova')
    return '/Vela/nova'


def scripts_dir():
    """Where Phylax D1 scripts live (SD if present). Created on demand."""
    d = _nova_base() + '/scripts'
    _ensure_dir(d)
    return d
















# --- subcommands ------------------------------------------------------------
_PKG_TMP = '/Vela/nova/update.pkg'
_INDEX_URL = ('https://raw.githubusercontent.com/dash1101/RPCortex-repo'
              '/main/repo/index.json')


def _selfupdate(info, ok, warn, error, multi, rest=''):
    """Update the Phylax D1 package in place, without a maintenance reboot.

    The old path was `safeboot pkg upgrade`, which reboots into a serviceless
    shell purely to have enough RAM. That is slow and it loses whatever you were
    doing. It is also solving the wrong problem: the memory pressure comes from
    doing the DOWNLOAD and the EXTRACTION at the same time. A TLS handshake needs
    one unbroken ~16.7 KB block, and extraction wants room too.

    So this splits them. The archive streams to flash first, 512 bytes at a time,
    while everything is still running — then the socket closes and every byte of
    TLS buffer is returned before a single file is extracted. The install itself
    touches no network at all.

    -y skips the confirmation. --force reinstalls the same version.
    """
    import gc
    flags = (rest or '').split()
    assume_yes = '-y' in flags or '--yes' in flags
    force = '--force' in flags or '-f' in flags

    cur = _installed_ver()
    info('Installed: {}'.format(cur))

    # --- 1. what is available -------------------------------------------------
    try:
        import net
        import json
        import utime
        _mkdirs(_PKG_TMP)
        tmp = _PKG_TMP + '.json'
        net.wget(_INDEX_URL + '?t=' + str(utime.ticks_ms()), dest=tmp, verbose=False)
        gc.collect()
        with open(tmp, 'r') as f:
            idx = json.load(f)
        _rm(tmp)
    except Exception as e:
        error('Could not reach the package index: {}'.format(_short(e)))
        return False

    entry = _index_entry(idx)
    if entry is None:
        error('PhylaxD1 is not in the package index.')
        return False

    avail = entry.get('ver', '?')
    if not force and not _ver_newer(avail, cur):
        ok('Already up to date ({}).'.format(cur), p='PhylaxD1')
        return True
    info('Available : {}'.format(avail))
    if not assume_yes:
        try:
            from RPCortex import inpt
            if str(inpt('Update now? [y/N] ')).strip().lower() not in ('y', 'yes'):
                info('Cancelled.')
                return False
        except Exception:
            pass

    # --- 2. download to flash, while everything is still running -------------
    url = entry.get('url')
    if not url:
        error('The index entry has no download URL.')
        return False
    info('Downloading...')
    try:
        gc.collect()
        _status, written = net.wget(url, dest=_PKG_TMP, verbose=False)
    except Exception as e:
        _rm(_PKG_TMP)
        error('Download failed: {}'.format(_short(e)))
        return False
    if not written:
        _rm(_PKG_TMP)
        error('Download produced an empty file.')
        return False
    info('Downloaded {} KB.'.format(written // 1024))

    # --- 3. hand the RAM back BEFORE extracting ------------------------------
    # The socket is closed, so the TLS buffers are garbage. Collecting here is
    # what makes the extraction step cheap; it is the whole point of the split.
    gc.collect()
    gc.collect()
    try:
        import sys as _s
        lp = _s.modules.get('Core.launchpad') or _s.modules.get('launchpad')
        if lp is not None and hasattr(lp, 'free_heap'):
            lp.free_heap()
    except Exception:
        pass

    # --- 4. install from the local file (no network involved) ----------------
    info('Installing...')
    try:
        import pkgmgr
        good = pkgmgr.install(_PKG_TMP, force=True)
    except Exception as e:
        error('Install failed: {}'.format(_short(e)))
        _rm(_PKG_TMP)
        return False
    _rm(_PKG_TMP)
    if not good:
        error('Install failed — the previous version is still in place.')
        return False

    ok('Updated to {}.'.format(avail), p='PhylaxD1')
    info('Rebooting to load it...')
    _reboot_soon()
    return True


def _index_entry(idx):
    """This package's entry in the index: PhylaxD1, else NovaD1, the old name,
    which the index keeps as a redirect to the same archive."""
    fallback = None
    for p in idx.get('packages', ()):
        nm = str(p.get('name', '')).lower()
        if nm == 'phylaxd1':
            return p
        if nm == 'novad1' and fallback is None:
            fallback = p
    return fallback


def _installed_ver(name='PhylaxD1'):
    try:
        with open('/Packages/{}/package.cfg'.format(name)) as f:
            for ln in f.read().split('\n'):
                if ln.startswith('pkg.ver'):
                    return ln.split(':', 1)[1].strip()
    except Exception:
        pass
    return '?'


def _vparts(v):
    out = []
    for part in str(v or '').lstrip('vV').split('.'):
        n = ''
        for ch in part:
            if ch.isdigit():
                n += ch
            else:
                break
        out.append(int(n) if n else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:3])


def _ver_newer(available, installed):
    """Numeric comparison. A plain != also fires for an OLDER index, offering a
    downgrade as though it were an update."""
    if not available or available == '?':
        return False
    if not installed or installed == '?':
        return True
    return _vparts(available) > _vparts(installed)


def _mkdirs(path):
    import uos
    cur = ''
    for seg in path.strip('/').split('/')[:-1]:
        cur = cur + '/' + seg
        try:
            uos.mkdir(cur)
        except Exception:
            pass


def _rm(path):
    try:
        import uos
        uos.remove(path)
    except Exception:
        pass


def _short(e):
    t = str(e)
    return (t[:44] + '...') if len(t) > 44 else (t or e.__class__.__name__)


def _reboot_soon():
    """Reset through the shell so it happens from sync context — machine.reset()
    called from inside asyncio.run drops to the bare REPL instead of rebooting."""
    try:
        import sys as _s
        lp = _s.modules.get('Core.launchpad') or _s.modules.get('launchpad')
        if lp is not None and hasattr(lp, 'reboot_now'):
            lp.reboot_now()
            return
    except Exception:
        pass
    try:
        import machine
        machine.reset()
    except Exception:
        pass


def _radar_cmd(info, ok, warn, error, multi, rest):
    """The observer's table from the shell — same data the Radar app shows."""
    import novawatch
    parts = (rest or '').strip().split(None, 2)
    sub = parts[0].lower() if parts else 'list'

    if sub in ('name', 'tag') and len(parts) >= 2:
        label = parts[2] if len(parts) > 2 else parts[1]
        ok('Watching {} as "{}"'.format(parts[1], label)
           if novawatch.tag(parts[1], label) else 'Could not save.')
        return
    if sub in ('forget', 'untag') and len(parts) >= 2:
        novawatch.untag(parts[1])
        ok('No longer watching {}.'.format(parts[1]))
        return
    if sub == 'clear':
        novawatch.clear()
        ok('Observer table cleared.')
        return
    if sub == 'who':
        rows = novawatch.presence()
        if not rows:
            info('Nothing named yet. Use: phylaxd1 radar name <mac> <label>')
            return
        for label, mac, here, rssi in rows:
            multi('  {:<14} {:<18} {}'.format(
                label, mac, ('here, {} dBm'.format(rssi) if here and rssi is not None
                             else ('here' if here else 'away'))))
        return

    devs = novawatch.devices()
    if not devs:
        info('Nothing heard yet. The observer runs with the GUI '
             '(novagui --bg) and needs a few seconds.')
        return
    known = novawatch.known()
    multi('  {:<18} {:>5}  {:<14} {}'.format('MAC', 'dBm', 'VENDOR', 'WHAT'))
    for d in devs:
        what = d.get('name') or ''
        if d.get('random') and not what:
            what = '(randomised)'
        multi('  {}{:<17} {:>5}  {:<14} {}'.format(
            '*' if d['mac'] in known else ' ',
            d['mac'], d.get('rssi', 0),
            (d.get('vendor') or '-')[:14],
            '{} {}'.format(d.get('class') or '', what).strip()))
    info('{} device(s); * = watched. BLE sees everything advertising; '
         'WiFi sees access points only.'.format(len(devs)))


def _scan(info, ok, warn, error, multi):
    info("=== Phylax D1 — hardware scan ===", p="PhylaxD1")
    sda, scl = _i2c_pins()
    multi("  I2C: SDA={} SCL={}  (Apps.PhylaxD1_SDA / _SCL)".format(sda, scl))
    addrs, err = _scan_i2c()
    if err:
        warn("I2C: " + err)
        return
    if not addrs:
        warn("No I2C devices found. Check wiring / pins.")
        return
    has_oled = False
    for a in addrs:
        ent = _I2C_KNOWN.get(a)
        name = ent[1] if ent else 'unknown device'
        multi("  {} 0x{:02x}  {}".format('OK ' if ent else '?  ', a, name))
        if a in (0x3c, 0x3d):
            has_oled = True
    multi("")
    if has_oled:
        ok("Display detected — ready for the Phylax GUI.", p="PhylaxD1")
    else:
        warn("No OLED at 0x3c/0x3d — the Phylax GUI needs the display.")
    multi("  (SPI/UART modules — CC1101, SX1276, GPS — probed per-app in Stage 3.)")


def _setup(info, ok, warn, error, multi):
    info("=== Phylax D1 — setup (headless boot) ===", p="PhylaxD1")
    try:
        import regedit
    except Exception:
        error("Registry unavailable — run on-device.")
        return
    user = _reg('Settings.Active_User', 'root')
    try:
        regedit.save('Settings.Autonomous', user)
        ok("Autonomy on — boots straight to the Phylax D1 as '{}'.".format(user), p="PhylaxD1")
    except Exception as e:
        error("Could not enable autonomy: {}".format(e))
        return
    # Turn OFF the OS boot autoconnect — it blocks boot ~15s when no AP is found
    # (UI won't come up). Nova connects in the BACKGROUND instead (novawifi).
    try:
        regedit.save('Settings.Network_Autoconnect', 'false')
        ok("OS WiFi autoconnect off — Phylax D1 connects in the background.", p="PhylaxD1")
    except Exception:
        pass
    # Register the GUI as a BACKGROUND service so the shell stays free.
    try:
        path = '/Vela/Registry/services.cfg'
        # 'novagui --bg', NOT 'phylaxd1 gui --bg'. Autostarting through the phylaxd1
        # command loads this whole 44 KB module on every boot just to reach the
        # GUI runner; novagui is a thin entry point in novaservice that does not.
        line = 'novagui --bg'
        existing = ''
        try:
            with open(path) as f:
                existing = f.read()
        except OSError:
            pass
        # Migrate an older install's autostart line, written before the light
        # entry point existed (and, for 'novad1 gui --bg', before the rename).
        stale = [s for s in ('novad1 gui --bg', 'phylaxd1 gui --bg', 'd1 gui --bg')
                 if s in existing]
        if stale:
            try:
                for s in stale:
                    existing = existing.replace(s, line)
                with open(path, 'w') as f:
                    f.write(existing)
                ok("Switched the GUI autostart to the light entry point.",
                   p="PhylaxD1")
            except Exception:
                pass
        if line not in existing:
            with open(path, 'a') as f:
                if existing and not existing.endswith('\n'):
                    f.write('\n')
                f.write(line + '\n')
            ok("Registered the Phylax GUI as a background service.", p="PhylaxD1")
        else:
            multi("  Phylax GUI already registered as a service.")
    except Exception as e:
        warn("Could not register service: {}".format(e))
    # Report the hardware config setup landed on. Previously setup enabled headless
    # boot and stopped, so the first sign of a wrong board or panel was a blank
    # screen after a reboot with nothing pointing at why.
    multi("")
    bid = phylaxboard.board()
    multi("  Board   : {} ({})".format(bid, phylaxboard.profile(bid).get('name', bid)))
    multi("  Display : {}".format(_reg('Apps.PhylaxD1_Display', 'sh1106')))
    sda, scl = _i2c_pins()
    multi("  I2C     : SDA={} SCL={}".format(sda, scl))
    problems = phylaxboard.check(bid)
    if problems:
        warn("Pinmap problems — fix before rebooting:", p="PhylaxD1")
        for p in problems:
            multi("    - {}".format(p))
    mods = _detect_modules()
    present = [k for k in mods if mods[k]]
    if present:
        ok("Found on I2C: {}".format(', '.join(present)), p="PhylaxD1")
    else:
        warn("Nothing answered on I2C — check wiring, or 'd1 pins' if SDA/SCL differ.",
             p="PhylaxD1")
    multi("")
    multi("  Wrong board or panel?   d1 pins board <id>   d1 display <kind>")
    multi("  Different wiring?       d1 pins  (then: d1 pins set <name> <gpio>)")
    multi("")
    multi("  Reboot to start. The UI runs in the background; the shell stays free.")
    multi("  Undo with: autonomy off   (and: service remove novagui --bg)")


_PIN_HELP = {
    'sda': 'I2C data (OLED, RTC, PN532)', 'scl': 'I2C clock',
    'enc_a': 'encoder A', 'enc_b': 'encoder B', 'enc_sw': 'encoder button',
    'btn1': 'button 1', 'btn2': 'button 2',
    'spi_sck': 'SPI clock (radios/SD)', 'spi_mosi': 'SPI out', 'spi_miso': 'SPI in',
    'sd_cs': 'microSD chip select', 'sd_sck': 'SD clock (split bus)',
    'sd_mosi': 'SD out (split bus)', 'sd_miso': 'SD in (split bus)',
    'cc_cs': 'CC1101 chip select', 'cc_gdo0': 'CC1101 data/GDO0',
    'sx_cs': 'SX1276 chip select', 'sx_rst': 'SX1276 reset',
    'ir_tx': 'IR LED', 'ir_rx': 'IR receiver',
    'gps_tx': 'GPS TX', 'gps_rx': 'GPS RX',
    'buzzer': 'buzzer (PWM)', 'vibe': 'vibration motor', 'led': 'status LED',
    'dht': 'DHT11/22 sensor', 'ibutton': 'iButton / 1-Wire',
    'battery': 'battery ADC (leave unset if unwired)',
    'vbus': 'USB-power sense (optional)',
    'killsw': 'stealth kill switch (active-low, optional)',
}


def _wrapnote(text, width=68):
    """Wrap a profile note so long lines don't run off an 80-column terminal."""
    out = []
    line = ''
    for word in (text or '').split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = (line + ' ' + word) if line else word
    if line:
        out.append(line)
    return out


def _pins(info, ok, warn, error, multi, rest=''):
    """Show and edit the pinmap without touching the registry by hand."""
    parts = (rest or '').split()
    sub = parts[0].lower() if parts else 'list'

    if sub in ('help', '-h', '--help', '?'):
        info("Phylax D1 — pins", p="PhylaxD1")
        multi("  d1 pins                    Show every pin, its value and where it came from")
        multi("  d1 pins set <name> <gpio>  Set a pin  (e.g. d1 pins set ir_tx 12)")
        multi("  d1 pins clear <name>       Undo, back to the board default")
        multi("  d1 pins board              List board profiles")
        multi("  d1 pins board <id>         Switch board  (e.g. d1 pins board rp2350)")
        multi("  d1 pins check              Validate the pinmap for this board")
        return

    if sub == 'board':
        if len(parts) > 1:
            want = parts[1].lower()
            if not phylaxboard.set_board(want):
                if want in ('auto', 'detect'):
                    error("Could not identify this board. Set it explicitly: "
                          "d1 pins board <id>")
                else:
                    error("Unknown board '{}'. Try: d1 pins board".format(want))
                return
            ok("Board set to '{}'. Reboot, or restart the GUI, to apply."
               .format(phylaxboard.board()), p="PhylaxD1")
            _pins(info, ok, warn, error, multi, 'check')
            return
        cur = phylaxboard.board()
        det = phylaxboard.detect()
        info("Phylax D1 — board profiles", p="PhylaxD1")
        for bid in phylaxboard.boards():
            prof = phylaxboard.profile(bid)
            used, res = phylaxboard.usable_pins(bid)
            tags = [prof.get('status', '?')]
            if bid == det:
                tags.append('detected')
            multi("  {} {:<11} {:<26} {} pins used  [{}]".format(
                '*' if bid == cur else ' ', bid, prof.get('name', bid), used,
                ', '.join(tags)))
            if prof.get('notes'):
                for ln in _wrapnote(prof['notes']):
                    multi("      {}".format(ln))
        multi("")
        multi("  '*' is active{}.".format(
            "  |  detected: " + det if det else "  |  board not auto-detected"))
        multi("  Switch with: d1 pins board <id>     (or 'auto' to use the detected one)")
        return

    if sub == 'check':
        bid = phylaxboard.board()
        problems = phylaxboard.check(bid)
        if not problems:
            ok("Pinmap for '{}' looks consistent.".format(bid), p="PhylaxD1")
        else:
            warn("Pinmap problems on '{}':".format(bid), p="PhylaxD1")
            for p in problems:
                multi("  - {}".format(p))
        return

    if sub == 'set':
        if len(parts) < 3:
            error("Usage: d1 pins set <name> <gpio>")
            return
        name = parts[1].lower()
        if name not in phylaxboard.names():
            error("Unknown pin '{}'. Run 'd1 pins' for the list.".format(name))
            return
        # Read the value in effect BEFORE writing — reporting the board default here
        # would lie about a pin that was already overridden.
        prev = phylaxboard.pin(name)
        if not phylaxboard.set_pin(name, parts[2]):
            error("'{}' is not a valid pin number.".format(parts[2]))
            return
        ok("{} = {}  (was {})".format(name, phylaxboard.pin(name),
                                      'unset' if prev is None else prev), p="PhylaxD1")
        multi("  Undo with: d1 pins clear {}".format(name))
        return

    if sub in ('clear', 'unset', 'reset'):
        if len(parts) < 2:
            error("Usage: d1 pins clear <name>")
            return
        name = parts[1].lower()
        phylaxboard.clear_pin(name)
        v = phylaxboard.pin(name)
        ok("{} back to the board default: {}".format(name, 'unset' if v is None else v),
           p="PhylaxD1")
        return

    if sub != 'list':
        warn("Unknown option '{}'. Try: d1 pins help".format(sub))
        return

    # Default view: every pin, its value, and whether it came from the board profile
    # or an override. Being explicit about the source is the whole point — otherwise
    # there is no way to tell a default from something you set months ago.
    bid = phylaxboard.board()
    prof = phylaxboard.profile(bid)
    info("Phylax D1 — pins on '{}' ({})".format(bid, prof.get('name', bid)), p="PhylaxD1")
    multi("  NAME       GPIO  SOURCE    WHAT")
    over = 0
    for name in phylaxboard.names(bid):
        v = phylaxboard.pin(name)
        src = phylaxboard.source(name)
        if src == 'override':
            over += 1
        multi("  {:<10} {:>4}  {:<8}  {}".format(
            name, '-' if v is None else v, src, _PIN_HELP.get(name, '')))
    multi("")
    multi("  {} pin(s) overridden; the rest come from the board profile."
          .format(over) if over else "  All pins are board defaults.")
    multi("  Change one with: d1 pins set <name> <gpio>")
    problems = phylaxboard.check(bid)
    if problems:
        multi("")
        warn("{} problem(s) found — run 'd1 pins check'".format(len(problems)), p="PhylaxD1")


def _display_cmd(info, ok, warn, error, multi, rest=''):
    """Pick the OLED panel. 'auto' stays SH1106 — the panels share an I2C address
    and cannot be told apart reliably, so this is a choice, never a guess."""
    import display
    want = (rest or '').strip().lower()
    cur = _reg('Apps.PhylaxD1_Display', 'sh1106')
    kinds = [k for k in display.KINDS if k != 'mock']
    if not want:
        info("Phylax D1 — display", p="PhylaxD1")
        for k in kinds:
            multi("  {} {}".format('*' if k == cur else ' ', k))
        multi("")
        multi("  '*' is active. Set with: d1 display <kind>")
        multi("  sh1106  1.3\" 128x64 (shipping)   ssd1306  0.96\" 128x64")
        multi("  ssd1309 2.42\" 128x64")
        return
    if want not in kinds:
        error("Unknown panel '{}'. One of: {}".format(want, ', '.join(kinds)))
        return
    try:
        import regedit
        regedit.save('Apps.PhylaxD1_Display', want)
        ok("Display set to '{}'. Restart the GUI to apply.".format(want), p="PhylaxD1")
    except Exception as e:
        error("Could not save: {}".format(e))


def _pin(info, ok, warn, error, multi, rest=''):
    """Show / set / CLEAR the UI lock PIN. Clearing previously meant reinstalling
    the package, because the only way in was the on-screen 'Set PIN' entry."""
    parts = (rest or '').split()
    sub = parts[0].lower() if parts else 'status'
    cur = _reg('Apps.PhylaxD1_PIN', '')

    if sub in ('clear', 'off', 'remove', 'reset'):
        try:
            import regedit
            regedit.save('Apps.PhylaxD1_PIN', '')       # clear BOTH lock kinds, so
            regedit.save('Apps.PhylaxD1_Pass', '')      # this always unlocks the UI
            regedit.save('Apps.PhylaxD1_Lock_Kind', 'pin')
            ok("UI lock cleared (PIN and password).", p="PhylaxD1")
        except Exception as e:
            error("Could not clear the lock: {}".format(e))
        return
    if sub in ('pass', 'password'):
        if len(parts) < 2:
            error("Usage: d1 pin password <text>   (or: d1 pin clear)")
            return
        try:
            import regedit
            regedit.save('Apps.PhylaxD1_Pass', parts[1])
            regedit.save('Apps.PhylaxD1_Lock_Kind', 'password')
            ok("UI password set.", p="PhylaxD1")
        except Exception as e:
            error("Could not set the password: {}".format(e))
        return
    if sub == 'set':
        if len(parts) < 2 or not parts[1].isdigit() or len(parts[1]) != 6:
            error("Usage: d1 pin set <6 digits>   (or: d1 pin password <text>)")
            return
        try:
            import regedit
            regedit.save('Apps.PhylaxD1_PIN', parts[1])
            ok("UI PIN set.", p="PhylaxD1")
        except Exception as e:
            error("Could not set the PIN: {}".format(e))
        return
    info("Phylax D1 — UI lock PIN", p="PhylaxD1")
    kind = _reg('Apps.PhylaxD1_Lock_Kind', 'pin')
    pw = _reg('Apps.PhylaxD1_Pass', '')
    multi("  Lock type: {}".format(kind))
    multi("  PIN      : {}".format('set' if cur else 'not set'))
    multi("  Password : {}".format('set' if pw else 'not set'))
    multi("  d1 pin set <6 digits> | password <text> | clear")


def _wardrive(info, ok, warn, error, multi, rest=''):
    """One-shot wardriving scan from the shell: scan WiFi, tag with GPS if a fix is
    available, append new APs to the WiGLE CSV. The GUI Wardrive app does continuous
    logging; this is a quick manual pass / status check."""
    import novawardrive as wd
    parts = (rest or '').split()
    sub = parts[0].lower() if parts else 'scan'

    base, on_sd = wd.log_dir()
    if sub == 'status':
        info("Wardrive", p="PhylaxD1")
        multi("  Log dir : {}  ({})".format(base, 'SD card' if on_sd else 'onboard flash'))
        okw, why = wd.can_write(on_sd)
        multi("  Writable: {}{}".format('yes' if okw else 'NO', '  - ' + why if why else ''))
        if not on_sd:
            multi("  Tip: an SD card is recommended for wardriving (many writes).")
        return

    okw, why = wd.can_write(on_sd)
    if not okw:
        error(why or "Storage full — cannot log.")
        return
    if why:
        warn(why, p="PhylaxD1")

    info("Scanning WiFi...", p="PhylaxD1")
    aps = wd.scan_now()
    if not aps:
        warn("No networks found (or WiFi unavailable).", p="PhylaxD1")
        return
    # GPS is optional for a shell one-shot; log without coords.
    ts = ''
    try:
        import utime
        t = utime.localtime()
        ts = '{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}'.format(t[0], t[1], t[2], t[3], t[4], t[5])
    except Exception:
        pass
    try:
        import uos
        try:
            uos.mkdir(base)
        except OSError:
            pass
        path = base + '/wardrive.csv'
        newfile = not _file_there(path)
        f = open(path, 'a')
        if newfile:
            f.write(wd.wigle_header())
        sess = wd.Session()
        rows = sess.add(aps, ts)
        for r in rows:
            f.write(r)
        f.close()
        ok("Logged {} networks -> {}".format(len(rows), path), p="PhylaxD1")
    except Exception as e:
        error("Log failed: {}".format(e))


def _file_there(path):
    try:
        import uos
        uos.stat(path)
        return True
    except OSError:
        return False


def _fav(info, ok, warn, error, multi, rest=''):
    """Manage the home favorites bar — pinned apps launch from the top of the home."""
    parts = (rest or '').split()
    sub = parts[0].lower() if parts else 'list'
    favs = [k.strip() for k in _reg('Apps.PhylaxD1_Favorites', '').split(',') if k.strip()]

    def _save():
        try:
            import regedit
            regedit.save('Apps.PhylaxD1_Favorites', ','.join(favs))
        except Exception:
            pass
        try:
            import novagui                     # rebuild the home live, no reboot
            if hasattr(novagui, '_mark_home_dirty'):
                novagui._mark_home_dirty()
        except Exception:
            pass

    if sub in ('list', ''):
        info("Home favorites", p="PhylaxD1")
        multi("  Pinned: {}".format(', '.join(favs) if favs else '(none)'))
        multi("  d1 fav add <appkey> | remove <appkey>   (see keys: d1 apps)")
        return
    if sub == 'add':
        if len(parts) < 2:
            error("Usage: d1 fav add <appkey>")
            return
        k = parts[1]
        if k in favs:
            multi("  '{}' is already pinned.".format(k))
            return
        favs.append(k)
        _save()
        ok("Pinned '{}' to the home.".format(k), p="PhylaxD1")
        return
    if sub in ('remove', 'rm', 'del', 'unpin'):
        if len(parts) < 2:
            error("Usage: d1 fav remove <appkey>")
            return
        k = parts[1]
        if k not in favs:
            multi("  '{}' isn't pinned.".format(k))
            return
        favs.remove(k)
        _save()
        ok("Unpinned '{}'.".format(k), p="PhylaxD1")
        return
    warn("Usage: d1 fav list | add <appkey> | remove <appkey>")


def _stealth(info, ok, warn, error, multi, rest=''):
    """Incognito / kill switch: take every radio down instantly, or restore."""
    import novastealth
    parts = (rest or '').strip().lower().split()
    sub = parts[0] if parts else 'status'

    if sub in ('mac', 'randommac'):
        val = parts[1] if len(parts) > 1 else ''
        if val in ('on', 'off'):
            try:
                import regedit
                regedit.save('Apps.PhylaxD1_RandomMAC', 'on' if val == 'on' else 'off')
                ok("Anti-fingerprint MAC randomisation {}.".format(val), p="PhylaxD1")
            except Exception as e:
                error("Could not save: {}".format(e))
        else:
            multi("  Random MAC: {}".format('on' if novastealth.mac_random_enabled() else 'off'))
            multi("  incognito mac on | off")
        return

    if sub in ('on', 'kill', 'panic'):
        down = novastealth.kill_all()
        ok("INCOGNITO ON — silenced: {}".format(
            ', '.join(down) if down else '(no active radios found)'), p="PhylaxD1")
        multi("  The device is dark — nothing transmits or listens on any band.")
        multi("  Leave with: incognito off")
        return

    if sub in ('off', 'restore'):
        novastealth.restore()
        ok("Incognito off — radios may be re-enabled as needed.", p="PhylaxD1")
        return

    if sub == 'toggle':
        now = novastealth.toggle()
        ok("Incognito {}.".format('ON — radios killed' if now else 'off'), p="PhylaxD1")
        return

    if sub == 'status':
        info("=== Phylax D1 — stealth ===", p="PhylaxD1")
        multi("  Incognito : {}".format(
            'ON — radios killed' if novastealth.active() else 'off'))
        multi("  Random MAC: {}".format(
            'on' if novastealth.mac_random_enabled() else 'off'))
        pin = novastealth.switch_pin()
        multi("  Kill switch pin: {}".format(pin if pin is not None else 'not set'))
        multi("")
        multi("  incognito on      kill ALL radios now (WiFi/BLE/LoRa/sub-GHz/NFC)")
        multi("  incognito off     leave stealth")
        multi("  incognito toggle  flip it")
        multi("  incognito mac on  randomise MACs to resist fingerprinting")
        multi("  Wire a switch:  d1 pins set killsw <gpio>  (active-low)")
        return

    warn("Usage: incognito on | off | toggle | status | mac on|off")


def _status(info, ok, warn, error, multi):
    info("=== Phylax D1 — status ===", p="PhylaxD1")
    bid = phylaxboard.board()
    multi("  Board: {} ({})".format(bid, phylaxboard.profile(bid).get('name', bid)))
    multi("  Headless boot: {}".format(_reg('Settings.Autonomous', 'off')))
    sda, scl = _i2c_pins()
    multi("  I2C: SDA={} SCL={}   Display: {}".format(sda, scl, _reg('Apps.PhylaxD1_Display', 'sh1106')))
    p = _input_pins()
    multi("  Encoder A/B/SW: {}/{}/{}   Buttons: {}/{}".format(
        p['enc_a'], p['enc_b'], p['enc_sw'], p['btn1'], p['btn2']))
    over = [n for n in phylaxboard.names(bid) if phylaxboard.source(n) == 'override']
    multi("  Pin overrides: {}".format(', '.join(sorted(over)) if over else 'none'))
    # Be honest: display/rtc/nfc are actually PROBED on I2C; subghz/ir/lora/gps are
    # config flags (default on), NOT hardware-detected. Reporting them together as
    # "Detected" claimed radios that weren't even wired.
    addrs, scan_err = _scan_i2c()
    probed = []
    if addrs:
        seen = set()
        for a in addrs:
            ent = _I2C_KNOWN.get(a)
            if ent and ent[0] not in seen:
                probed.append(ent[0]); seen.add(ent[0])
    multi("  Detected on I2C : {}".format(
        ', '.join(probed) if probed else (scan_err or 'none')))
    enabled = [n for n in ('ir', 'subghz', 'lora', 'gps')
               if _reg('Apps.PhylaxD1_MOD_' + n, 'on') != 'off']
    multi("  Enabled (unprobed): {}   [config flags — not a hardware check]".format(
        ', '.join(enabled) if enabled else 'none'))
    home = _reg('Apps.PhylaxD1_Home')
    multi("  Home apps: {}".format(home if home else 'all (default)'))
    problems = phylaxboard.check(bid)
    if problems:
        warn("{} pinmap problem(s) — run 'd1 pins check'".format(len(problems)), p="PhylaxD1")
    multi("  Setup guide: novalabs.app/d1   (or 'd1 pins' / 'd1 help' here)")


def _apps(info, ok, warn, error, multi, rest=''):
    """Homepage config: choose which apps show on the shelf (Apps.PhylaxD1_Home)."""
    import novagui
    novagui._load_cat_overrides()
    allapps = [(k, l) for k, l, _f in novagui._all_apps()]
    raw = _reg('Apps.PhylaxD1_Home')
    enabled = [k.strip() for k in raw.split(',') if k.strip()] if raw else None
    parts = rest.split(None, 1)
    act = parts[0].lower() if parts else 'list'
    key = parts[1].strip() if len(parts) > 1 else ''
    cur = enabled if enabled is not None else [k for k, _l in allapps]
    valid = {k for k, _l in allapps}
    if act in ('show', 'add', 'hide', 'remove', 'rm'):
        if key not in valid:
            error("Unknown app '{}'. See: phylaxd1 apps".format(key)); return
        if act in ('show', 'add'):
            if key not in cur:
                cur.append(key)
        else:
            cur = [k for k in cur if k != key] or cur
        try:
            import regedit
            regedit.save('Apps.PhylaxD1_Home', ','.join(cur))
        except Exception as e:
            error("Could not save: {}".format(e)); return
        ok("Home apps updated. Re-open the GUI to see it.", p="PhylaxD1")
        return
    if act == 'reset':
        try:
            import regedit
            regedit.save('Apps.PhylaxD1_Home', '')
        except Exception:
            pass
        ok("Home reset to all apps.", p="PhylaxD1"); return
    if act == 'cat':
        cp = key.split(None, 1)
        appkey = cp[0].strip() if cp and cp[0].strip() else ''
        catname = cp[1].strip() if len(cp) > 1 else ''
        if not appkey:
            error("Usage: phylaxd1 apps cat <key> <Wireless|Sensors|Tools|System|auto>")
            return
        if appkey not in valid and not appkey.startswith('script_'):
            error("Unknown app '{}'. See: phylaxd1 apps".format(appkey)); return
        canon = {c.lower(): c for c in novagui._CATEGORIES}
        if catname.lower() in ('auto', 'default', 'clear', ''):
            novagui._set_cat_override(appkey, None)
            ok("'{}' folder reset to its default.".format(appkey), p="PhylaxD1")
        elif catname.lower() in canon:
            novagui._set_cat_override(appkey, canon[catname.lower()])
            ok("'{}' moved to {}.".format(appkey, canon[catname.lower()]), p="PhylaxD1")
        else:
            error("Folder must be Wireless, Sensors, Tools, System, or auto.")
        return
    info("=== Phylax D1 — home apps ===", p="PhylaxD1")
    for k, l in allapps:
        on = (enabled is None) or (k in enabled)
        multi("  [{}] {:10} {:8} {}".format('x' if on else ' ', k, novagui._app_category(k), l))
    multi("")
    multi("  phylaxd1 apps show <key> | hide <key> | cat <key> <folder> | reset")
















def _web(info, ok, warn, error, multi, rest=''):
    r = rest.strip().lower()
    if r in ('on', 'start'):
        try:
            import regedit
            regedit.save('Apps.PhylaxD1_Web', 'on')
        except Exception:
            pass
        set_web(True)
        import novaweb
        ok("Web panel on — open http://{}/ from your phone.".format(novaweb._ip()), p="PhylaxD1")
    elif r in ('off', 'stop'):
        try:
            import regedit
            regedit.save('Apps.PhylaxD1_Web', 'off')
        except Exception:
            pass
        set_web(False)
        ok("Web panel off.", p="PhylaxD1")
    else:
        import novaweb
        multi("  Web panel: {}".format(_reg('Apps.PhylaxD1_Web', 'off')))
        multi("  URL: http://{}:{}/".format(novaweb._ip(), _reg('Apps.PhylaxD1_Web_Port', 80)))
        multi("  PIN: {}".format('set' if _reg('Apps.PhylaxD1_Web_PIN', '') else 'none (LAN open)'))
        multi("  phylaxd1 web on | off (PIN: reg set Apps.PhylaxD1_Web_PIN <pin>)")


def _notify(info, ok, warn, error, multi, rest=''):
    text = rest.strip()
    if not text:
        warn("Usage: phylaxd1 notify <text>")
        return
    try:
        import novanotify
        if novanotify.notify(text):
            ok("Notification pushed to the Phylax UI.", p="PhylaxD1")
        else:
            warn("Notifications are off (settings: Notify).")
    except Exception as e:
        error("notify failed: {}".format(e))


def _perf(info, ok, warn, error, multi):
    info("=== Phylax D1 — perf ===", p="PhylaxD1")
    import gc
    multi("  free RAM: {} KB".format(gc.mem_free() // 1024))
    try:
        import novagui
        p = novagui.perf_stats()
        if p:
            multi("  GUI render: {} us (peak since last: {} us)".format(
                p['render_us'], p['render_max_us']))
            multi("  renders: {}   screen-dimmed: {}".format(p['shows'], p['dimmed']))
            # Screen-timeout diagnostics (why isn't it shutting off?):
            lvl = {0: '0 active', 1: '1 dimmed', 2: '2 off'}.get(p.get('level'), p.get('level'))
            multi("  screen level: {}   idle: {} s".format(lvl, p.get('idle_s')))
            multi("  timers(s): dim={} off={} lock={}".format(
                p.get('dim_s'), p.get('off_s'), p.get('lock_s')))
            multi("  -> sit idle and re-run: if idle resets to ~0 each time, phantom")
            multi("     input is keeping it awake; if off=0 the timer is disabled.")
        else:
            multi("  GUI not running (open the Phylax GUI to measure).")
    except Exception as e:
        warn("perf: {}".format(e))
    multi("  (A render that blocks > ~15ms stutters the shell. Spin the encoder /")
    multi("   open an app, then re-run to read the peak.)")


def _fire(info, ok, warn, error, multi, arg):
    """Fire a saved code by category+name — one entry point for the shell, scripts,
    and the web panel (run a code without opening its GUI app)."""
    parts = arg.split(None, 1)
    if len(parts) < 2:
        multi("  Usage: phylaxd1 fire <cat> <name>")
        multi("    cat: ir | subghz | lora    e.g. phylaxd1 fire ir tv.ir")
        return
    cat = parts[0].strip().lower()
    name = parts[1].strip()
    import novastore
    txt = novastore.read_code(cat, name)
    if txt is None:
        error("No such code: {}/{}".format(cat, name), p="PhylaxD1")
        return
    fired = False
    try:
        if cat == 'ir':
            import novair
            sigs = novair.parse_flipper(txt)
            for sig in sigs:
                _n, fr, du, times = sig
                novair.replay(times, fr, du)
            fired = bool(sigs)
        elif cat == 'subghz':
            import novacc
            if not novacc.present():
                error("Sub-GHz radio (CC1101) not detected — check the module.", p="PhylaxD1")
                return
            fired = novacc.fire_text(txt)
        elif cat == 'lora':
            import novamsg
            if not novamsg.present():
                error("LoRa radio (SX1276) not detected — check the module.", p="PhylaxD1")
                return
            novamsg.send(txt.strip())
            fired = True
        else:
            error("Can't fire category '{}' (ir|subghz|lora).".format(cat), p="PhylaxD1")
            return
    except Exception as e:
        error("fire error: {}".format(e), p="PhylaxD1")
        return
    if fired:
        ok("Fired {}/{}".format(cat, name), p="PhylaxD1")
    else:
        warn("Nothing fired (empty/unsupported code).", p="PhylaxD1")


def _ble(info, ok, warn, error, multi, arg):
    """BLE: scan nearby devices, or ping your phone with a pairing popup. Jamming
    isn't possible on this radio (and is illegal); this is bounded own-device use."""
    import novable
    if not novable.available():
        error("BLE not available on this board.", p="PhylaxD1")
        return
    parts = arg.split()
    sub = parts[0].lower() if parts else 'scan'
    if sub == 'scan':
        info("=== BLE scan (5s) ===", p="PhylaxD1")
        devs = novable.scan(5000)
        if not devs:
            multi("  (none found)")
        for d in devs[:25]:
            multi("  {:>4} dBm  {}  {}".format(d['rssi'], d['mac'], (d['name'] or '')[:16]))
        multi("  {} device(s).".format(len(devs)))
    elif sub == 'ping':
        platform = parts[1].lower() if len(parts) > 1 else 'apple'
        model = parts[2].lower() if len(parts) > 2 else None
        info("Pinging {} ~8s — watch YOUR phone for the popup...".format(platform), p="PhylaxD1")
        m = novable.ping(platform, model, 8)
        if m:
            ok("Ping sent (model '{}'). Point it at your own phone.".format(m), p="PhylaxD1")
        else:
            warn("Ping failed.", p="PhylaxD1")
    elif sub == 'stop':
        novable.stop()
        ok("BLE advertising stopped.", p="PhylaxD1")
    else:
        multi("  Usage: phylaxd1 ble scan | ping [apple|android] [model] | stop")


def _store(info, ok, warn, error, multi, arg):
    """Browse + install Nova apps from the online store (repo/novad1-apps). The
    shell/scripting route to the same catalogue the App Store screen uses — so the
    store isn't GUI-only. Installed apps land on the home, auto-categorised."""
    import novaappstore
    parts = arg.split(None, 1)
    sub = parts[0].strip().lower() if parts and parts[0].strip() else 'list'
    if sub in ('list', 'ls'):
        info("Fetching the app store (WiFi + HTTPS)...", p="PhylaxD1")
        apps = novaappstore.fetch_index()
        if apps is None:
            error("Couldn't reach the store. Check WiFi is connected.", p="PhylaxD1")
            return
        installed = novaappstore.installed_names()
        info("=== Phylax D1 app store ({} apps) ===".format(len(apps)), p="PhylaxD1")
        for a in apps:
            mark = '  [installed]' if (a.get('dir', '') + '.txt') in installed else ''
            multi("  {:<13} {:<9} {}{}".format(
                (a.get('name') or '?')[:13], (a.get('category') or '')[:9],
                (a.get('desc') or '')[:30], mark))
        multi("  phylaxd1 store install <name>")
    elif sub == 'install':
        name = parts[1].strip() if len(parts) > 1 else ''
        if not name:
            error("Usage: phylaxd1 store install <name>", p="PhylaxD1")
            return
        apps = novaappstore.fetch_index()
        if apps is None:
            error("Couldn't reach the store. Check WiFi is connected.", p="PhylaxD1")
            return
        low = name.lower()
        app = None
        for a in apps:
            if (a.get('name') or '').lower() == low or (a.get('dir') or '').lower() == low:
                app = a
                break
        if not app:
            error("No app '{}'. Run 'phylaxd1 store' to see the list.".format(name), p="PhylaxD1")
            return
        info("Installing {}...".format(app.get('name')), p="PhylaxD1")
        entry = novaappstore.install(app)
        if entry:
            ok("Installed '{}'. It's on the home now.".format(app.get('name')), p="PhylaxD1")
        else:
            error("Install failed (download or save error).", p="PhylaxD1")
    else:
        multi("  phylaxd1 store [list] | install <name>")


def _logs(info, ok, warn, error, multi, rest=''):
    import novalog
    r = rest.strip().lower()
    if r == 'clear':
        novalog.clear()
        ok("Phylax log cleared.", p="PhylaxD1")
        return
    n = int(r) if r.isdigit() else 40
    lines = novalog.tail(n)
    info("=== Phylax D1 — event log (last {}) ===".format(n), p="PhylaxD1")
    if not lines:
        multi("  (empty)")
    for l in lines:
        multi("  " + l)


_SVC_NAME = 'phylaxd1'


def _svc(info, ok, warn, error, multi, rest=''):
    """Manage the Phylax GUI background service: start / stop / restart / refresh.
    'refresh' restarts it so it re-reads the pin config (I2C + inputs) — apply a
    'd1 pins set' change without a full reboot."""
    lp = sys.modules.get('Core.launchpad') or sys.modules.get('launchpad')
    if lp is None or not hasattr(lp, 'register_service'):
        error("Service engine unavailable — the async shell isn't active.")
        return
    running = lp.service_running(_SVC_NAME) if hasattr(lp, 'service_running') else False
    sub = (rest or '').strip().lower()

    if sub in ('', 'status'):
        multi("  Phylax GUI service: {}".format('running' if running else 'stopped'))
        multi("  d1 service start | stop | restart | status")
        multi("  d1 refresh   reload pins (restart the service)")
        return
    if sub == 'stop':
        lp.unregister_service(_SVC_NAME)
        ok("Phylax GUI service stopped.", p="PhylaxD1")
        return
    if sub == 'start':
        if running:
            multi("  Phylax GUI service already running.")
            return
        lp.register_service(_SVC_NAME, _gui_service)
        ok("Phylax GUI service started.", p="PhylaxD1")
        return
    if sub in ('restart', 'refresh', 'reload'):
        lp.unregister_service(_SVC_NAME)          # cancel the running instance
        lp.register_service(_SVC_NAME, _gui_service)   # respawn — re-reads pins
        ok("Phylax GUI service {} — pins reloaded.".format(
            'restarted' if sub == 'restart' else 'refreshed'), p="PhylaxD1")
        return
    warn("Usage: d1 service start | stop | restart | status   (or: d1 refresh)")


def _gui(info, ok, warn, error, multi, bg=False):
    if bg:
        try:
            lp = sys.modules.get('Core.launchpad') or sys.modules.get('launchpad')
            if lp and hasattr(lp, 'register_service'):
                lp.register_service('phylaxd1', _gui_service)
                ok("Phylax GUI started in the background (auto-relaunch on crash).", p="PhylaxD1")
                return
            warn("Async shell not active; running foreground instead.")
        except Exception as e:
            warn("Background start failed ({}); running foreground.".format(e))
    ui, err = _build_ui()
    if err:
        warn("Phylax GUI: " + err)
        multi("  (Concept UI renders on the PC mock; on-panel needs the SH1106.)")
        return
    import novagui
    _boot_or_recover(ui, novagui)
    info("Phylax GUI — BACK from home exits.", p="PhylaxD1")
    ui.run()


def phylaxd1(args=None):
    """`phylaxd1 <sub>`. Also registered as `novad1` (the name before the rename)
    and `d1`, all three the same function, so old scripts and habits keep working."""
    try:
        import phylaxmigrate
        phylaxmigrate.run()           # once per boot: registry copy, old dir clean-up
    except Exception:
        pass
    info, ok, warn, error, multi = _out()
    parts = (args or '').strip().split(None, 1)
    cmd = parts[0].lower() if parts else 'help'
    rest = parts[1].strip().lower() if len(parts) > 1 else ''

    if cmd in ('help', '-h', '--help', '?'):
        info("Phylax D1 — RPCortex multi-tool wrapper", p="PhylaxD1")
        multi("  phylaxd1 setup     Headless boot + register the GUI as a service")
        multi("  phylaxd1 scan      Probe the I2C bus for Phylax D1 modules")
        multi("  phylaxd1 status    Show what's configured")
        multi("  phylaxd1 pins      Show/edit the pinmap (pins set <name> <gpio>)")
        multi("  phylaxd1 display <k> Panel: sh1106 | ssd1306 | ssd1309")
        multi("  incognito on|off   Kill ALL radios instantly (stealth mode)")
        multi("  phylaxd1 wardrive  WiFi survey -> WiGLE CSV (scan|status)")
        multi("  phylaxd1 pin ...    UI lock PIN: set <6 digits> | clear")
        multi("  phylaxd1 fav ...    Pin apps to the home favorites bar")
        multi("  phylaxd1 service ... GUI service: start|stop|restart|status")
        multi("  phylaxd1 refresh   Reload pins (restart the GUI service)")
        multi("  phylaxd1 apps ...  Choose which apps show on the home")
        multi("  phylaxd1 style g|m Home layout: gallery (icons) or menu (list)")
        multi("  phylaxd1 logs [n]  Show the Phylax event log (or 'clear')")
        multi("  phylaxd1 notify <t>  Push a notification to the Phylax UI")
        multi("  phylaxd1 fire <cat> <name>  Fire a saved code (ir|subghz|lora)")
        multi("  phylaxd1 ble scan|ping [apple|android]  Scan / ping your phone")
        multi("  phylaxd1 store     Browse + install apps (store install <name>)")
        multi("  phylaxd1 web on|off  Phone control panel over WiFi")
        multi("  phylaxd1 selfupdate  Update the app in place (download, then install)")
        multi("  phylaxd1 radar     What the background observer has heard")
        multi("     radar name <mac> <label>   watch for it; radar forget <mac>")
        multi("  phylaxd1 wifiprobe Check if this firmware can capture 802.11 (pcap)")
        multi("  phylaxd1 gui [--bg]  Launch the Phylax GUI (--bg = background service)")
        multi("")
        multi("  Wiring is per-board: 'phylaxd1 pins' lists every pin and where its")
        multi("  value came from. No registry editing needed.")
        multi("  'd1' and 'novad1' (the name before Phylax D1) run the same commands.")
        return
    if cmd == 'scan':
        _scan(info, ok, warn, error, multi)
    elif cmd in ('radar', 'watch'):
        _radar_cmd(info, ok, warn, error, multi, rest)
    elif cmd in ('selfupdate', 'upgrade'):
        _selfupdate(info, ok, warn, error, multi, rest)
    elif cmd == 'setup':
        _setup(info, ok, warn, error, multi)
    elif cmd == 'status':
        _status(info, ok, warn, error, multi)
    elif cmd == 'pins':
        rest_cs = (args or '').strip().split(None, 1)
        _pins(info, ok, warn, error, multi, rest_cs[1] if len(rest_cs) > 1 else '')
    elif cmd in ('display', 'screen'):
        _display_cmd(info, ok, warn, error, multi, rest)
    elif cmd in ('incognito', 'stealth', 'panic'):
        _stealth(info, ok, warn, error, multi, rest)
    elif cmd in ('service', 'svc'):
        _svc(info, ok, warn, error, multi, rest)
    elif cmd in ('fav', 'favorite', 'favorites'):
        rest_cs = (args or '').strip().split(None, 1)
        _fav(info, ok, warn, error, multi, rest_cs[1] if len(rest_cs) > 1 else '')
    elif cmd in ('wardrive', 'wardriving'):
        _wardrive(info, ok, warn, error, multi, rest)
    elif cmd in ('pin', 'lock'):
        _pin(info, ok, warn, error, multi, rest)
    elif cmd in ('refresh', 'reload'):
        _svc(info, ok, warn, error, multi, 'refresh')
    elif cmd == 'apps':
        # keep original case for keys
        rest_cs = (args or '').strip().split(None, 1)
        _apps(info, ok, warn, error, multi, rest_cs[1] if len(rest_cs) > 1 else '')
    elif cmd == 'logs':
        rest_cs = (args or '').strip().split(None, 1)
        _logs(info, ok, warn, error, multi, rest_cs[1] if len(rest_cs) > 1 else '')
    elif cmd == 'notify':
        rest_cs = (args or '').strip().split(None, 1)
        _notify(info, ok, warn, error, multi, rest_cs[1] if len(rest_cs) > 1 else '')
    elif cmd == 'perf':
        _perf(info, ok, warn, error, multi)
    elif cmd in ('wifiprobe', 'pcap'):
        _wifiprobe(info, ok, warn, error, multi)
    elif cmd == 'fire':
        rest_cs = (args or '').strip().split(None, 1)
        _fire(info, ok, warn, error, multi, rest_cs[1] if len(rest_cs) > 1 else '')
    elif cmd == 'ble':
        _ble(info, ok, warn, error, multi, rest)
    elif cmd == 'store':
        rest_cs = (args or '').strip().split(None, 1)
        _store(info, ok, warn, error, multi, rest_cs[1] if len(rest_cs) > 1 else '')
    elif cmd == 'web':
        _web(info, ok, warn, error, multi, rest)
    elif cmd == 'style':
        st = ('folders' if rest.startswith('f') else 'menu' if rest.startswith('m')
              else 'gallery' if rest.startswith('g') else None)
        if st is None:
            multi("  Home style: {}".format(_reg('Apps.PhylaxD1_HomeStyle', 'folders')))
            multi("  phylaxd1 style folders | gallery | menu")
        else:
            try:
                import regedit
                regedit.save('Apps.PhylaxD1_HomeStyle', st)
                ok("Home style set to '{}'. Re-open the GUI.".format(st), p="PhylaxD1")
            except Exception as e:
                error("Could not save: {}".format(e))
    elif cmd == 'gui':
        _gui(info, ok, warn, error, multi, bg=('--bg' in rest or 'bg' == rest))
    else:
        warn("Unknown subcommand '{}'. Try: phylaxd1 help".format(cmd))


def _wifiprobe(info, ok, warn, error, multi):
    """Probe whether this firmware can capture 802.11 frames (-> .pcap). The
    make-or-break question for WiFi pcap: stock MicroPython has no promiscuous
    API; real sniffing needs a custom firmware with an esp_wifi C binding. This
    reports exactly what THIS board exposes so we know which path we're on."""
    info("=== Phylax D1 — WiFi capture capability probe ===", p="PhylaxD1")
    import sys
    try:
        import os
        u = os.uname()
        multi("  firmware : {} {}".format(getattr(u, 'sysname', '?'), getattr(u, 'release', '?')))
        multi("  machine  : {}".format(getattr(u, 'machine', '?')))
    except Exception as e:
        multi("  firmware : (uname unavailable: {})".format(e))
    multi("  platform : {}".format(sys.platform))
    found = []
    try:
        import network
        for n in dir(network.WLAN):
            ln = n.lower()
            if 'promisc' in ln or 'monitor' in ln or 'sniff' in ln:
                found.append('WLAN.' + n)
    except Exception as e:
        multi("  network  : (unavailable: {})".format(e))
    have_espnow = False
    try:
        import espnow  # noqa
        have_espnow = True
    except Exception:
        have_espnow = False
    free_kb = 0
    try:
        import gc
        free_kb = gc.mem_free() // 1024
    except Exception:
        pass
    multi("  WLAN sniff API : {}".format(', '.join(found) if found else 'NONE'))
    multi("  espnow (L2)    : {}".format('present' if have_espnow else 'absent'))
    multi("  free RAM       : {} KB  (PSRAM shows as MBs)".format(free_kb))
    multi("")
    if found:
        ok("Capture hook present -> real .pcap is possible! Note these API names.", p="PhylaxD1")
    else:
        warn("No promiscuous/monitor API in this firmware.", p="PhylaxD1")
        multi("  Real 802.11 sniffing needs a CUSTOM Phylax D1 firmware with an esp_wifi")
        multi("  promiscuous C module (ESP-IDF build). The .pcap WRITER (novapcap) is")
        multi("  already in place for when that lands. Meanwhile a scan-based WiFi")
        multi("  SURVEY (APs / channel / RSSI -> CSV) is the achievable recon now.")


if __name__ == '__main__':
    phylaxd1('scan')
