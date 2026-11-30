"""BPM and key detection with Essentia."""
from pathlib import Path

import essentia
import essentia.standard as es
import numpy as np

essentia.log.warningActive = False

# Essentia key names -> Camelot code (major = B, minor = A).
_CAMELOT_MAJOR = {"B": "1B", "F#": "2B", "Gb": "2B", "C#": "3B", "Db": "3B", "Ab": "4B", "G#": "4B",
                  "Eb": "5B", "D#": "5B", "Bb": "6B", "A#": "6B", "F": "7B", "C": "8B", "G": "9B",
                  "D": "10B", "A": "11B", "E": "12B"}
_CAMELOT_MINOR = {"Ab": "1A", "G#": "1A", "Eb": "2A", "D#": "2A", "Bb": "3A", "A#": "3A", "F": "4A",
                  "C": "5A", "G": "6A", "D": "7A", "A": "8A", "E": "9A", "B": "10A", "F#": "11A",
                  "Gb": "11A", "C#": "12A", "Db": "12A"}

# Fold half/double-time detections into the range DJs expect.
BPM_MIN, BPM_MAX = 70.0, 180.0

SR = 44100
FRAME = 4096                 # same framing as Essentia's KeyExtractor
SEGMENT_BEATS = 16           # one section = 4 bars of 4/4
MAX_CHROMA_COLUMNS = 600     # display resolution of the chromagram
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _key(name: str, scale: str, strength: float) -> dict:
    minor = scale == "minor"
    return {"musical": name + ("m" if minor else ""),
            "camelot": (_CAMELOT_MINOR if minor else _CAMELOT_MAJOR)[name],
            "strength": round(float(strength), 2)}


def _hpcp(audio) -> np.ndarray:
    """12-bin pitch-class profile per frame (bin 0 = A), with KeyExtractor's default settings."""
    window, spectrum = es.Windowing(type="hann"), es.Spectrum()
    peaks = es.SpectralPeaks(orderBy="magnitude", magnitudeThreshold=1e-4, minFrequency=25,
                             maxFrequency=3500, maxPeaks=60, sampleRate=SR)
    hpcp = es.HPCP(size=12, referenceFrequency=440, minFrequency=25, maxFrequency=3500,
                   weightType="cosine", sampleRate=SR)
    frames = [hpcp(*peaks(spectrum(window(f))))
              for f in es.FrameGenerator(audio, frameSize=FRAME, hopSize=FRAME, startFromZero=True)]
    return np.array(frames, dtype=np.float32)


def _sections(hpcp: np.ndarray, bpm: float) -> list[dict]:
    """Key of each 4-bar section, using the same 'edma' profile as the global detection."""
    key = es.Key(profileType="edma", pcpSize=12)
    frame_sec = FRAME / SR
    seg_frames = max(1, round(SEGMENT_BEATS * 60 / bpm / frame_sec)) if bpm else round(10 / frame_sec)
    out = []
    for i in range(0, len(hpcp), seg_frames):
        mean = hpcp[i:i + seg_frames].mean(axis=0)
        start, end = i * frame_sec, min(i + seg_frames, len(hpcp)) * frame_sec
        if mean.max() < 1e-3:  # silence / no tonal content
            out.append({"start": round(start, 2), "end": round(end, 2), "camelot": None})
            continue
        out.append({"start": round(start, 2), "end": round(end, 2), **_key(*key(mean.astype(np.float32))[:3])})
    return out


def _ranking(sections: list[dict]) -> list[dict]:
    """Keys ordered by how much of the (tonal) song they win, with their mean strength."""
    acc: dict[str, dict] = {}
    for s in sections:
        if not s["camelot"]:
            continue
        a = acc.setdefault(s["camelot"], {"camelot": s["camelot"], "musical": s["musical"], "sec": 0.0, "w": 0.0})
        dur = s["end"] - s["start"]
        a["sec"] += dur
        a["w"] += s["strength"] * dur
    total = sum(a["sec"] for a in acc.values()) or 1
    ranked = sorted(acc.values(), key=lambda a: a["sec"], reverse=True)
    return [{"camelot": a["camelot"], "musical": a["musical"], "share": round(a["sec"] / total, 3),
             "strength": round(a["w"] / a["sec"], 2)} for a in ranked]


def _chromagram(hpcp: np.ndarray) -> dict:
    """Downsampled chromagram, rows C..B, columns normalised to their maximum."""
    chroma = np.roll(hpcp, -3, axis=1)  # HPCP bin 0 is A; C is 3 semitones above
    group = max(1, -(-len(chroma) // MAX_CHROMA_COLUMNS))
    cols = [chroma[i:i + group].mean(axis=0) for i in range(0, len(chroma), group)]
    data = [np.round(c / c.max(), 2).tolist() if c.max() > 0 else [0.0] * 12 for c in cols]
    return {"notes": NOTES, "step": round(group * FRAME / SR, 4), "data": data}


def analyze(path: Path) -> dict:
    audio = es.MonoLoader(filename=str(path), sampleRate=SR)()
    if len(audio) < SR * 5:
        raise ValueError("El audio es demasiado corto para analizarlo.")

    bpm, _beats, confidence, _, _ = es.RhythmExtractor2013(method="multifeature")(audio)
    while bpm and bpm < BPM_MIN:
        bpm *= 2
    while bpm >= BPM_MAX:
        bpm /= 2

    # "edma" profile is tuned for electronic dance music.
    main = _key(*es.KeyExtractor(profileType="edma")(audio))
    hpcp = _hpcp(audio)
    sections = _sections(hpcp, bpm)
    return {
        "bpm": round(bpm, 1),
        "bpm_confidence": round(float(confidence), 2),
        "musical": main["musical"],
        "camelot": main["camelot"],
        "key_strength": main["strength"],
        "duration": round(len(audio) / SR, 2),
        "sections": sections,
        "ranking": _ranking(sections),
        "chroma": _chromagram(hpcp),
    }
