"""Voiceover (Kokoro, open-source, runs on CPU) and a sound mix made in numpy.

Model files: set KOKORO_DIR to a folder holding kokoro-v1.0.onnx and voices-v1.0.bin
(downloaded from github.com/thewh1teagle/kokoro-onnx releases, tag model-files-v1.0).
"""
import hashlib, os
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy.signal import butter, lfilter

SR = 24000
_kokoro = None
CACHE = Path(__file__).resolve().parent.parent / "out" / "tts_cache"


def _model():
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        d = Path(os.environ.get("KOKORO_DIR", Path.home() / "kokoro"))
        _kokoro = Kokoro(str(d / "kokoro-v1.0.onnx"), str(d / "voices-v1.0.bin"))
    return _kokoro


VOICES = {
    # Kokoro's highest-rated voices, plus blends for the male lead (blends smooth out
    # the flatter single male voices).
    "narrator": [("af_heart", 1.0)],
    "jade": [("af_bella", 0.8), ("af_nicole", 0.2)],
    "marco": [("am_michael", 0.55), ("am_fenrir", 0.25), ("am_puck", 0.2)],
    # Take the Deal? (series themes can override these)
    "dealer": [("bm_george", 0.7), ("bm_fable", 0.3)],
    "nia": [("af_sky", 0.7), ("af_nova", 0.3)],
    # The Elevator
    "maya": [("af_jessica", 0.6), ("af_kore", 0.4)],
    "dez": [("am_liam", 0.6), ("am_eric", 0.4)],
    "halden": [("af_alloy", 0.8), ("af_nova", 0.2)],
}
CITY_SETS = ("subway", "diner", "apartment", "rooftop", "elevator", "shaft", "office", "lobby")
RADIO = ("halden",)  # voices that come through a speaker
MOOD_SPEED = {"calm": 0.97, "tense": 1.03, "panic": 1.1, "dramatic": 0.9}
PAUSE_AFTER = {"...": 0.42, "\u2026": 0.42, ".": 0.26, "!": 0.2, "?": 0.3, "|": 0.5, ":": 0.18}
KEEP_CAPS = {"A", "B", "I", "OK"}


def _style(who):
    m = _model()
    mix = VOICES.get(who) or [(who, 1.0)]
    return sum(m.get_voice_style(v) * w for v, w in mix).astype(np.float32)


def say_text(text):
    """What the voice reads: tidy all-caps shouting and abbreviations."""
    words = []
    for w in text.replace("|", " ").split():
        core = "".join(ch for ch in w if ch.isalpha())
        if core == "POV":
            w = w.replace("POV", "P.O.V.")
        elif len(core) > 1 and core.isupper() and core not in KEEP_CAPS:
            w = w.replace(core, core.capitalize())
        words.append(w)
    return " ".join(words)


def split_sentences(text):
    """[(chunk, pause_after)] split at sentence ends, ellipses and explicit | beats."""
    out, cur, i = [], "", 0
    while i < len(text):
        ch = text[i]
        if text.startswith("...", i):
            out.append((cur + "...", PAUSE_AFTER["..."]))
            cur, i = "", i + 3
            continue
        if ch == "|":
            if cur.strip():
                out.append((cur, PAUSE_AFTER["|"]))
            elif out:
                out[-1] = (out[-1][0], PAUSE_AFTER["|"])
            cur, i = "", i + 1
            continue
        cur += ch
        if ch in ".!?" and (i + 1 == len(text) or text[i + 1] == " "):
            out.append((cur, PAUSE_AFTER[ch]))
            cur = ""
        i += 1
    if cur.strip():
        out.append((cur, 0.0))
    chunks = [(c.strip(), p) for c, p in out if c.strip()]
    # very short fragments sound clipped on their own: join them to a neighbour,
    # unless a | beat was written on purpose
    merged = []
    for c, p in chunks:
        if merged and len(merged[-1][0].split()) < 3 and merged[-1][1] < PAUSE_AFTER["|"]:
            pc, _ = merged.pop()
            c = pc + " " + c
        merged.append((c, p))
    if len(merged) > 1 and len(merged[-1][0].split()) < 2 and merged[-2][1] < PAUSE_AFTER["|"]:
        c, p = merged.pop()
        pc, _ = merged.pop()
        merged.append((pc + " " + c, p))
    if merged:
        merged[-1] = (merged[-1][0], 0.0)  # no dead air at the end of a line
    return merged


def _polish(a):
    """Light voice processing: remove rumble, add body, a touch of room, even level."""
    a = a - np.mean(a)
    b, c = butter(2, 75 / (SR / 2), "high")
    a = lfilter(b, c, a)
    # gentle low-mid warmth
    b, c = butter(2, [140 / (SR / 2), 420 / (SR / 2)], "band")
    a = a + 0.18 * lfilter(b, c, a)
    # small room: short decaying noise impulse, mixed low
    rng = np.random.default_rng(1)
    L = int(0.09 * SR)
    ir = rng.standard_normal(L) * np.exp(-np.arange(L) / (0.018 * SR))
    ir /= np.abs(ir).sum()
    a = a + 0.9 * np.convolve(a, ir)[: len(a)]
    rms = np.sqrt(np.mean(a[np.abs(a) > 0.01] ** 2)) if np.any(np.abs(a) > 0.01) else 1
    a = a * (0.11 / (rms + 1e-9))
    return np.tanh(a * 1.4) / 1.4


# ---------- optional ElevenLabs engine ----------
# Used only when ELEVENLABS_API_KEY is set. Voice names come from voices.json
# (any voice in your ElevenLabs "My Voices" list). Missing key, name or a failed
# call falls back to Kokoro, so a run never breaks because of the voice service.
_el_ids = None


def _el_voice_id(who):
    global _el_ids
    import json, requests
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        return None
    cfg_path = Path(__file__).resolve().parent.parent / "voices.json"
    names = json.loads(cfg_path.read_text()).get("elevenlabs", {}) if cfg_path.exists() else {}
    want = names.get(who)
    if not want:
        return None
    if _el_ids is None:
        r = requests.get("https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": key}, timeout=30)
        r.raise_for_status()
        _el_ids = {v["name"].split(" - ")[0].strip().lower(): v["voice_id"] for v in r.json()["voices"]}
    return _el_ids.get(want.lower(), want if len(want) > 15 else None)


def _synth_elevenlabs(text, voice_id, speed):
    import requests
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        params={"output_format": "pcm_24000"},
        headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"], "Content-Type": "application/json"},
        json={"text": text, "model_id": os.environ.get("ELEVENLABS_MODEL", "eleven_flash_v2_5"),
              "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.3,
                                 "speed": max(0.7, min(1.2, speed))}},
        timeout=120)
    r.raise_for_status()
    return np.frombuffer(r.content, dtype="<i2").astype(np.float32) / 32768


def _synth(text, who, speed):
    CACHE.mkdir(parents=True, exist_ok=True)
    el_id = None
    try:
        el_id = _el_voice_id(who)
    except Exception as e:  # voice list failed: stay on Kokoro
        print(f"ElevenLabs unavailable ({e}); using Kokoro")
    engine = f"el:{el_id}" if el_id else "kokoro"
    key = hashlib.sha1(f"v2|{engine}|{who}|{VOICES.get(who)}|{speed}|{text}".encode()).hexdigest()[:16]
    f = CACHE / f"{key}.wav"
    if f.exists():
        a, _ = sf.read(f, dtype="float32")
        return a
    a = None
    if el_id:
        try:
            a = _synth_elevenlabs(text, el_id, speed)
        except Exception as e:
            print(f"ElevenLabs call failed ({e}); using Kokoro for: {text[:40]}")
    if a is None:
        first = (VOICES.get(who) or [(who, 1.0)])[0][0]
        lang = "en-gb" if first[:2] in ("bf", "bm") else "en-us"
        a, _ = _model().create(text, voice=_style(who), speed=speed, lang=lang)
    a = np.asarray(a, dtype=np.float32)
    nz = np.where(np.abs(a) > 0.008)[0]
    if len(nz):
        a = a[max(0, nz[0] - 240): nz[-1] + 900]
    a = _polish(a).astype(np.float32)
    sf.write(f, a, SR)
    return a


def speak(text, who="narrator", mood="tense"):
    """Voice a line sentence by sentence with natural pauses.

    Returns (samples, words, word_start_times) - captions use the words/times.
    """
    speed = MOOD_SPEED.get(mood, 1.0)
    parts, words, times, t = [], [], [], 0.0
    for chunk, pause in split_sentences(text):
        a = _synth(say_text(chunk), who, speed)
        dur = len(a) / SR
        ws = chunk.split()
        wts = np.array([len(w.strip(".,!?")) + 1.5 for w in ws], float)
        cum = np.concatenate([[0], np.cumsum(wts)[:-1]]) / wts.sum()
        words += ws
        times += list(t + 0.04 + cum * dur * 0.92)
        parts.append(a)
        t += dur
        if pause:
            parts.append(np.zeros(int(pause * SR), np.float32))
            t += pause
    if not parts:
        return np.zeros(1, np.float32), [], []
    out = np.concatenate(parts)
    if who in RADIO:  # small speaker: band-limited, slightly crushed, a short metallic echo
        r = _bp(out, 350, 3600)
        r = np.tanh(r * 3.0) / 3.0 * 1.4
        echo = np.zeros_like(r)
        d = int(0.045 * SR)
        echo[d:] = r[:-d] * 0.35
        out = (r + echo).astype(np.float32)
    return out, words, times


def envelope(a, fps):
    """Mouth-opening value per video frame (0..1) for lip-sync."""
    hop = SR // fps
    n = len(a) // hop + 1
    out = np.zeros(n, dtype=np.float32)
    for i in range(n):
        seg = a[i * hop:(i + 1) * hop]
        if len(seg):
            out[i] = np.sqrt(np.mean(seg ** 2))
    if out.max() > 0:
        out = np.clip(out / (np.percentile(out, 90) + 1e-6), 0, 1)
    return out


def _lp(x, hz, order=2):
    b, a = butter(order, hz / (SR / 2), "low")
    return lfilter(b, a, x)


def _bp(x, lo, hi):
    b, a = butter(2, [lo / (SR / 2), hi / (SR / 2)], "band")
    return lfilter(b, a, x)


def mix(total, scenes, starts, durs, vo_clips, choice_index=None, seed=7, tick=False):
    """Build the full soundtrack.

    vo_clips: list of (start_seconds, samples). scenes carry set/dist/sfx.
    """
    rng = np.random.default_rng(seed)
    n = int(total * SR) + SR
    t = np.arange(n) / SR
    out = np.zeros(n, dtype=np.float64)

    # --- ambience follows each scene's danger level (smoothed) ---
    level = np.zeros(n)
    roar = np.zeros(n)
    for sc, st, du in zip(scenes, starts, durs):
        a, b = int(st * SR), int((st + du) * SR)
        d = sc.get("dist", 0.9 if sc["set"] in ("rock",) else 0.3)
        if sc["set"] == "cave":
            d = 0.75
        if sc["set"] == "bank":
            d = 0.15
        level[a:b] = 0.10 + 0.25 * d
        roar[a:b] = max(0.0, d - 0.35) * 0.9
    k = np.ones(SR // 2) / (SR // 2)
    level = np.convolve(level, k, "same")
    roar = np.convolve(roar, k, "same")
    white = rng.standard_normal(n)
    river = _bp(white, 300, 2500) * 0.6 + _lp(white, 600) * 1.5
    river /= np.abs(river).max() + 1e-9
    falls = _lp(rng.standard_normal(n), 220, 3)
    falls /= np.abs(falls).max() + 1e-9
    amb = river * level + falls * roar

    # --- city beds for the night sets: train rumble, room hum, rooftop wind ---
    beds = {k: np.zeros(n) for k in CITY_SETS}
    for sc, st, du in zip(scenes, starts, durs):
        if sc["set"] in beds:
            beds[sc["set"]][int(st * SR):int((st + du) * SR)] = 1.0
    if any(b.any() for b in beds.values()):
        city = np.zeros(n)
        smooth = np.ones(SR // 3) / (SR // 3)
        for name in beds:
            beds[name] = np.convolve(beds[name], smooth, "same")
        # cancel the river where a city set plays
        cityness = np.clip(sum(beds.values()), 0, 1)
        amb *= 1 - cityness
        rumble = _lp(rng.standard_normal(n), 140, 3)
        rumble /= np.abs(rumble).max() + 1e-9
        clack = np.zeros(n)
        for c0 in np.arange(0, n, int(0.83 * SR)):
            for off in (0, int(0.13 * SR)):
                L = int(0.06 * SR)
                a0 = c0 + off
                hit = rng.standard_normal(L) * np.exp(-np.arange(L) / (0.01 * SR))
                clack[a0:a0 + L] += _bp(hit, 300, 2000)[: n - a0] if a0 < n else 0
        city += beds["subway"] * (rumble * 0.9 + clack * 0.5 * (0.6 + 0.4 * np.sin(2 * np.pi * 0.3 * t)))
        hum = 0.25 * np.sin(2 * np.pi * 60 * t) + 0.12 * np.sin(2 * np.pi * 120 * t)
        murmur = _bp(rng.standard_normal(n), 250, 1200)
        murmur /= np.abs(murmur).max() + 1e-9
        city += beds["diner"] * (hum * 0.5 + murmur * 0.35 * (0.6 + 0.4 * np.sin(2 * np.pi * 0.17 * t)))
        city += beds["apartment"] * (hum * 0.3 + _lp(rng.standard_normal(n), 300) * 0.4)
        wind = _bp(rng.standard_normal(n), 150, 900)
        wind /= np.abs(wind).max() + 1e-9
        city += beds["rooftop"] * wind * (0.5 + 0.4 * np.sin(2 * np.pi * 0.11 * t) ** 2)
        fan = _lp(rng.standard_normal(n), 500)
        fan /= np.abs(fan).max() + 1e-9
        city += beds["elevator"] * (hum * 0.35 + fan * 0.35)
        howl = _bp(rng.standard_normal(n), 90, 500)
        howl /= np.abs(howl).max() + 1e-9
        city += beds["shaft"] * howl * (0.6 + 0.4 * np.sin(2 * np.pi * 0.09 * t))
        buzz = 0.18 * np.sign(np.sin(2 * np.pi * 120 * t)) * 0.3 + hum * 0.2
        city += beds["office"] * (buzz * 0.5 + fan * 0.15)
        city += beds["lobby"] * (fan * 0.25 + murmur * 0.1)
        amb += city * 0.45

    # --- tension drone ---
    tension = np.convolve(roar + level, k, "same")
    drone = (np.sin(2 * np.pi * 55 * t) + 0.6 * np.sin(2 * np.pi * 82.4 * t)
             + 0.3 * np.sin(2 * np.pi * 110.3 * t)) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.25 * t))
    drone *= 0.035 + 0.06 * np.clip(tension, 0, 1.2)

    # --- whoosh on each cut, sfx ---
    sfx = np.zeros(n)
    for i, (sc, st) in enumerate(zip(scenes, starts)):
        a = int(st * SR)
        if i > 0:
            L = int(0.45 * SR)
            env = np.concatenate([np.linspace(0, 1, int(0.18 * SR)) ** 2, np.linspace(1, 0, L - int(0.18 * SR)) ** 2])
            w = _bp(rng.standard_normal(L), 400, 3000) * env * 0.35
            s0 = max(0, a - int(0.18 * SR))
            sfx[s0:s0 + L] += w[: n - s0]
        if sc.get("sfx") == "snap":
            L = int(0.25 * SR)
            crack = rng.standard_normal(L) * np.exp(-np.arange(L) / (0.015 * SR))
            thump = np.sin(2 * np.pi * 90 * np.arange(L) / SR) * np.exp(-np.arange(L) / (0.06 * SR))
            s0 = a + int(0.05 * SR)
            sfx[s0:s0 + L] += (crack * 0.9 + thump * 0.6)[: n - s0]
        if sc.get("sfx") == "latch":  # briefcase clasps: two sharp clicks
            for off in (0.05, 0.22):
                L = int(0.05 * SR)
                c = rng.standard_normal(L) * np.exp(-np.arange(L) / (0.004 * SR))
                s0 = a + int(off * SR)
                sfx[s0:s0 + L] += (_bp(c, 1500, 6000) * 1.2)[: n - s0]
        if sc.get("sfx") == "ring":  # phone ringing
            for b0 in (0.0, 0.6):
                L = int(0.45 * SR)
                tt = np.arange(L) / SR
                rg = (np.sin(2 * np.pi * 440 * tt) + np.sin(2 * np.pi * 480 * tt)) * 0.12
                rg *= (np.sin(2 * np.pi * 20 * tt) > 0)
                s0 = a + int(b0 * SR)
                sfx[s0:s0 + L] += rg[: n - s0]
        if sc.get("text"):  # phone notification for a rule text
            for off, hz in ((0.3, 1760), (0.42, 2349)):
                L = int(0.09 * SR)
                tt = np.arange(L) / SR
                blip = np.sin(2 * np.pi * hz * tt) * np.exp(-tt / 0.04) * 0.2
                s0 = a + int(off * SR)
                sfx[s0:s0 + L] += blip[: max(0, n - s0)]
        if sc.get("sfx") == "ding":  # elevator bell
            L = int(1.4 * SR)
            tt = np.arange(L) / SR
            bell = (np.sin(2 * np.pi * 1318 * tt) + 0.5 * np.sin(2 * np.pi * 2637 * tt)) * np.exp(-tt / 0.45) * 0.22
            s0 = a + int(0.1 * SR)
            sfx[s0:s0 + L] += bell[: max(0, n - s0)]
        if sc.get("sfx") == "jolt":  # metal bang + screech
            L = int(1.2 * SR)
            tt = np.arange(L) / SR
            bang = rng.standard_normal(L) * np.exp(-tt / 0.05) * 0.9 + np.sin(2 * np.pi * 60 * tt) * np.exp(-tt / 0.3) * 0.8
            scr = np.sin(2 * np.pi * (2400 + 600 * np.sin(2 * np.pi * 3 * tt)) * tt) * np.exp(-tt / 0.4) * 0.12
            sfx[a:a + L] += (bang + scr)[: max(0, n - a)]
        if sc.get("sfx") == "alarm":  # alarm bell
            L = int(2.2 * SR)
            tt = np.arange(L) / SR
            al = np.sin(2 * np.pi * 900 * tt) * (np.sin(2 * np.pi * 25 * tt) > 0) * 0.16
            sfx[a:a + L] += al[: max(0, n - a)]
        if sc.get("sfx") == "buzz":  # package buzzing / glitch
            L = int(1.0 * SR)
            tt = np.arange(L) / SR
            bz = np.sign(np.sin(2 * np.pi * 140 * tt)) * (np.sin(2 * np.pi * 3 * tt) > 0) * 0.12
            sfx[a:a + L] += bz[: max(0, n - a)]
        if sc.get("sfx") == "creak":  # cables groaning
            L = int(1.6 * SR)
            tt = np.arange(L) / SR
            cr = _bp(rng.standard_normal(L), 120, 900) * (0.5 + 0.5 * np.sin(2 * np.pi * 7 * tt)) * np.exp(-tt / 0.8)
            sfx[a:a + L] += (cr * 0.6)[: max(0, n - a)]
        if sc.get("sfx") == "splash":
            L = int(0.8 * SR)
            sp = _bp(rng.standard_normal(L), 200, 4000) * np.exp(-np.arange(L) / (0.2 * SR))
            sfx[a:a + L] += (sp * 0.7)[: n - a]
    if choice_index is not None:
        a = int(starts[choice_index] * SR)
        b = int((starts[choice_index] + durs[choice_index]) * SR)
        for j, tk in enumerate(np.arange(a, b, int(0.5 * SR))):
            L = int(0.04 * SR)
            hz = (1500 if j % 2 == 0 else 1150) if tick else 1900  # tick-tock of a pocket watch
            click = np.sin(2 * np.pi * hz * np.arange(L) / SR) * np.exp(-np.arange(L) / (0.006 * SR))
            sfx[tk:tk + L] += (click * 0.35)[: n - tk]

    # --- voice, with ducking ---
    vo = np.zeros(n)
    for st, clip in vo_clips:
        a = int(st * SR)
        vo[a:a + len(clip)] += clip[: n - a]
    talking = np.convolve((np.abs(vo) > 0.02).astype(float), np.ones(SR // 5) / (SR // 5), "same")
    duck = 1 - 0.55 * np.clip(talking * 3, 0, 1)

    out = vo * 1.0 + (amb * 0.55 + drone) * duck + sfx
    peak = np.abs(out).max() + 1e-9
    out = out / max(1.0, peak / 0.95)
    return out[: int(total * SR)].astype(np.float32)
