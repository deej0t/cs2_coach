"""Sprachaufnahmen hoerbar machen (FACEIT-Demos; Valve-MM nimmt keine Voice auf).

CS2 speichert Voice als rohe Opus-Pakete: TOC 0x70 = Hybrid-Fullband, 10 ms je
Paket, 48 kHz mono. Gemessen 2026-12-20: 3000/3000 Pakete fehlerfrei dekodiert
(PyAV/libopus), 480 Samples je Paket.

Zeitachse: ein Paket traegt nur den Tick, an dem es ankam; Pakete kommen
gebuendelt. Darum je Sprecher Saetze bilden (Luecke > 0,3 s = neuer Satz), den
Satz ab seinem ersten Tick am Stueck abspielen und die Sprecher mischen.
Nur das eigene Team - Gegner und Randoms bleiben stumm.
"""

from __future__ import annotations

import io
import wave

SAMPLE_RATE = 48000
TICKRATE = 64
_GAP_TICKS = int(0.3 * TICKRATE)


def _decoder():
    import av
    ctx = av.CodecContext.create("libopus", "r")
    ctx.sample_rate = SAMPLE_RATE
    ctx.layout = "mono"
    return ctx


def _pcm(ctx, data: bytes):
    import av
    import numpy as np
    out = []
    for fr in ctx.decode(av.Packet(data)):
        a = fr.to_ndarray().ravel()
        if a.dtype.kind == "f":
            a = np.clip(a * 32767, -32768, 32767)
        out.append(a.astype(np.int16))
    return np.concatenate(out) if out else np.zeros(0, np.int16)


def bursts(packets, steamid: str, start_tick: int = 0, end_tick: int | None = None):
    """[(start_tick, pcm_int16)] eines Sprechers. Der Decoder laeuft ueber alle Pakete
    (Opus ist zustandsbehaftet), behalten wird nur [start_tick, end_tick]."""
    import numpy as np
    ctx = _decoder()
    result, cur, last = [], None, None
    for p in packets:
        if str(p["steamid"]) != str(steamid):
            continue
        t = int(p["tick"])
        if end_tick is not None and t > end_tick:
            break                       # Pakete kommen chronologisch
        if t < start_tick - TICKRATE:
            continue                    # weit davor: nicht dekodieren (Decoder faengt sich in 1 Paket)
        try:
            pcm = _pcm(ctx, p["bytes"])
        except Exception:  # noqa: BLE001 - ein kaputtes Paket kostet 10 ms, nicht die Runde
            continue
        if t < start_tick or (end_tick is not None and t > end_tick):
            continue
        if cur is None or t - last > _GAP_TICKS:
            cur = [t, []]
            result.append(cur)
        cur[1].append(pcm)
        last = t
    return [(t, np.concatenate(chunks)) for t, chunks in result]


def render(packets, steamids, start_tick: int, end_tick: int):
    """Mix der Sprecher zwischen zwei Ticks als int16-Array (48 kHz mono)."""
    import numpy as np
    n = int((end_tick - start_tick) / TICKRATE * SAMPLE_RATE) + SAMPLE_RATE
    mix = np.zeros(n, np.int32)
    for sid in steamids:
        for t, pcm in bursts(packets, sid, start_tick, end_tick):
            i = int((t - start_tick) / TICKRATE * SAMPLE_RATE)
            j = min(n, i + len(pcm))
            mix[i:j] += pcm[: j - i]
    return np.clip(mix, -32768, 32767).astype(np.int16)


def to_wav(pcm) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def to_ogg(pcm, bitrate: int = 32000) -> bytes:
    """int16-PCM -> Ogg/Opus (~0,25 MB je Minute statt 5,8 MB WAV)."""
    import av
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as out:
        st = out.add_stream("libopus", rate=SAMPLE_RATE, layout="mono")
        st.bit_rate = bitrate
        frame = av.AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = SAMPLE_RATE
        for pkt in st.encode(frame):
            out.mux(pkt)
        for pkt in st.encode(None):
            out.mux(pkt)
    return buf.getvalue()
