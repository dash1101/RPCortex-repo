# Desc: Phylax D1 LoRa messaging manager — background RX + send queue + shared inbox.
# File: /Packages/PhylaxD1/novamsg.py
#
# Owns the SX1276 (so the Messages app AND the web panel share ONE radio + ONE
# inbox). Background coroutine: listen, parse novamesh packets, dedup, drop into
# the inbox + fire a notification; drain a send queue (half-duplex: TX then back
# to RX). Pausable so the CC1101/SD tests can use the shared SPI bus.
# Verified: SX1276 inits on hardware (RegVersion 0x12). On-air RX needs a 2nd
# board. MicroPython-safe: no f-strings, .format() only.

_INBOX = []          # list of {ts, src, text, me?}
_OUTQ = []           # pending outgoing (dst, text)
_FWDQ = []           # pending relay: already-formed packet bytes (mesh multi-hop)
_MAX = 30
_paused = False
_started = False
_lora = None
_msgid = 0


def _relay_enabled():
    from novacore import reg
    return str(reg('Apps.PhylaxD1_Mesh_Relay', 'on')).lower() not in ('off', 'false', '0')


def _ts():
    try:
        import utime
        t = utime.localtime()
        return '{:02d}:{:02d}'.format(t[3], t[4])
    except Exception:
        return '--:--'


def inbox():
    return list(_INBOX)


def radio_ok():
    return _lora is not None


def present():
    """True if the LoRa radio is up or can be brought up now (SX1276 detected). Used
    to fail fast with a clear message before trying to transmit."""
    try:
        return _radio() is not None
    except Exception:
        return False


def pause():
    global _paused
    _paused = True


def resume():
    global _paused
    _paused = False


def send(text, dst=None):
    """Queue an outgoing message (broadcast by default). Echoed into the inbox."""
    import novamesh
    _OUTQ.append((novamesh.BROADCAST if dst is None else dst, str(text)[:120]))
    return True


def _init_radio():
    """(Re)create + start the radio. Returns the LoRa or None. Called lazily so the
    manager self-heals after a CC1101/SX1276/SD test deinits the shared SPI bus."""
    try:
        import novalora
        lr = novalora.LoRa()
        if not lr.begin():
            return None
        lr.start_rx()
        return lr
    except Exception:
        return None


async def manager():
    """Background service: own the radio, RX->inbox+notify, drain the send queue.
    Self-heals — if a shared-SPI test tears down the bus, it re-inits the radio."""
    global _lora, _started, _msgid
    if _started:
        return
    _started = True
    import asyncio
    try:
        import novamesh
    except ImportError:
        # The package was removed while this service was still running (pkg remove
        # cancels nothing), so its siblings are gone. Exit quietly instead of
        # letting an ImportError escape as an unretrieved task exception.
        _started = False
        return
    seen = novamesh.Seen()
    me = novamesh.node_id()
    while True:
        try:
            if _paused:
                await asyncio.sleep_ms(300)
                continue
            if _lora is None:                    # (re)initialize on first run / after a
                _lora = _init_radio()            # test deinit'd the shared SPI bus
                if _lora is None:
                    await asyncio.sleep_ms(3000)  # no SX1276 answering — retry slowly
                    continue
            raw = _lora.poll()
            if raw:
                pkt = novamesh.parse_packet(raw)
                if pkt and pkt['src'] != me and seen.first_time(pkt['src'], pkt['id']):
                    deliver, fwd = novamesh.route(pkt, me, _relay_enabled())
                    if fwd is not None:
                        _FWDQ.append(fwd)         # relay onward (mesh multi-hop)
                    if deliver:
                        payload = pkt['payload']
                        try:
                            import novacrypt
                            if novacrypt.is_encrypted(payload):
                                pt = novacrypt.decrypt(payload) if novacrypt.have_key() else None
                                txt = pt.decode('utf-8') if pt else '[encrypted]'
                            else:
                                txt = payload.decode('utf-8')
                        except Exception:
                            txt = '?'
                        _INBOX.append({'ts': _ts(), 'src': pkt['src'], 'text': txt})
                        if len(_INBOX) > _MAX:
                            _INBOX.pop(0)
                        try:
                            import novanotify
                            novanotify.notify('LoRa {}: {}'.format(pkt['src'], txt[:18]))
                        except Exception:
                            pass
            if _FWDQ and not _OUTQ:               # relay queued packets when the radio is free
                fpkt = _FWDQ.pop(0)
                try:
                    import utime
                    _lora.send_start(fpkt)
                    t0 = utime.ticks_ms()
                    while utime.ticks_diff(utime.ticks_ms(), t0) < 1500:
                        if _lora.tx_done():
                            break
                        await asyncio.sleep_ms(15)
                except Exception:
                    pass
                _lora.start_rx()
            if _OUTQ:
                dst, text = _OUTQ.pop(0)
                _msgid = (_msgid + 1) & 0xFFFF
                try:
                    import novacrypt
                    import utime
                    payload = novacrypt.encrypt(text) if novacrypt.have_key() else text
                    if payload is None:
                        payload = text
                    _lora.send_start(novamesh.make_packet(me, dst, _msgid, payload))
                    t0 = utime.ticks_ms()           # cooperative TX: yield while it sends
                    while utime.ticks_diff(utime.ticks_ms(), t0) < 1500:
                        if _lora.tx_done():
                            break
                        await asyncio.sleep_ms(15)
                except Exception:
                    pass
                _INBOX.append({'ts': _ts(), 'src': me, 'text': text, 'me': True})
                if len(_INBOX) > _MAX:
                    _INBOX.pop(0)
                _lora.start_rx()
            await asyncio.sleep_ms(250)          # easier on the shared event loop
        except ImportError:
            _started = False                     # package removed — stop the service
            return
        except Exception:
            _lora = None                         # SPI likely torn down — re-init next loop
            await asyncio.sleep_ms(500)
