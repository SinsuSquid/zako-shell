#!/usr/bin/env python3
"""
zako-voice.py - Audio speech synthesis for zako-shell powered by Kokoro-82M ONNX.
Enforces audible Hostile Ergonomics whenever Zako triggers exit code != 0.
"""

import os
import sys
import re
import tempfile
import subprocess
import numpy as np
import soundfile as sf

# Resolve directories relative to this script
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
KOKORO_DIR = os.path.join(SCRIPT_DIR, "voices", "kokoro")

MODEL_PATH = os.environ.get("ZAKO_KOKORO_MODEL", os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx"))
VOICES_PATH = os.environ.get("ZAKO_KOKORO_VOICES", os.path.join(KOKORO_DIR, "voices-v1.0.bin"))
KOKORO_VOICE = os.environ.get("ZAKO_KOKORO_VOICE", "0.65*af_bella+0.35*af_heart")
VOICE_SPEED = float(os.environ.get("ZAKO_KOKORO_SPEED", os.environ.get("ZAKO_VOICE_SPEED", "0.92")))
KOKORO_LANG = os.environ.get("ZAKO_KOKORO_LANG", "en-us")
KOKORO_THREADS = int(os.environ.get("ZAKO_KOKORO_THREADS", os.environ.get("ZAKO_CPU_THREADS", "6")))

# Canonical openers pre-warmed by the voice daemon for 0 ms TTFA hits
CACHED_OPENERS = (
    "Zaaaaako!",
    "Haaaaah?!",
    "Ehhh~?",
    "Pfft—",
    "Oh, bravo~",
    "Wait...",
    "Seriously?",
    "Yikes!",
    "Oh, cute~",
    "Awwwww?",
)


def load_kokoro(model_path: str = MODEL_PATH, voices_path: str = VOICES_PATH, threads: int = KOKORO_THREADS):
    """Load Kokoro-82M with CPU-core-pinned ONNX Runtime threading."""
    from kokoro_onnx import Kokoro
    try:
        import onnxruntime as ort
        if hasattr(Kokoro, "from_session"):
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = max(1, int(threads))
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(model_path, opts)
            return Kokoro.from_session(sess, voices_path)
    except Exception:
        pass
    return Kokoro(model_path, voices_path)


def resolve_kokoro_voice(spec: str, voices_path: str = VOICES_PATH):
    """Resolve a Kokoro voice name or weighted blend like '0.65*af_bella+0.35*af_heart'."""
    if "+" not in spec and "*" not in spec:
        return spec.strip()
    voices_npz = np.load(voices_path)
    blended = None
    total_w = 0.0
    for part in spec.split("+"):
        part = part.strip()
        if "*" in part:
            w_str, vname = part.split("*", 1)
            w = float(w_str.strip())
            vname = vname.strip()
        else:
            w = 1.0
            vname = part
        vec = voices_npz[vname]
        blended = vec * w if blended is None else blended + vec * w
        total_w += w
    return blended / total_w if total_w > 0 else blended


def clean_text_for_speech(text: str, backend: str = "edge") -> str:
    """
    Hijack and sanitize LLM raw output for optimal TTS phonetics.
    Replaces awkward written anime tropes (e.g., 'Haaah?', 'Zako~♡') with
    crisp, natural phonetics. When backend='kokoro', normalizes elongated vowels
    and consonant-only interjections so espeak-ng never spells or slurs them.
    """
    if not text:
        return ""

    # 1. Strip terminal ANSI color codes and shell formatting
    ansi_regex = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
    clean = ansi_regex.sub("", text)
    clean = re.sub(r"^🐟\s*:\s*", "", clean)

    is_kokoro = (backend or "").lower() == "kokoro"

    # 2. Specific word / trope hijacks for audio:
    if is_kokoro:
        # espeak-ng pronounces 'Hah' (hˈɑː), 'Eh' (ˈeɪ), 'Aw' (ˈɔː), 'Zahko' (zˈɑːkəʊ) cleanly
        clean = re.sub(r"(?i)\bh+a+h*\b([?!]*)", r"__MESUGAKI_GASPH__\1", clean)
        clean = re.sub(r"(?i)\be+h+\b([?!~]*)", r"Eh\1", clean)
        clean = re.sub(r"(?i)\ba+w+\b([?!~]*)", r"Aw\1", clean)
        clean = re.sub(r"(?i)\bp+f+t+\b[—\-]*", "Ugh,", clean)
        clean = re.sub(r"(?i)\bhm+p+h*\b[—\-]*", "Ugh,", clean)
        clean = re.sub(r"(?i)\btch+\b[—\-]*", "Ugh,", clean)
        clean = re.sub(r"\s*[—–]+\s*|\s*--\s*", ", ", clean)
    else:
        # Calibrated 5-vowel anime gasp for neural prosody
        clean = re.sub(r"(?i)\bh+a+h*\b([?!]*)", r"__MESUGAKI_GASPH__\1", clean)

    # Protect elongated teasing 'Zaaaaako' (2+ 'a's) before scream normalizer runs
    clean = re.sub(r"(?i)\bza{2,}ko\b", r"__MESUGAKI_ZAKODRAWL__", clean)

    # 3. Normalize elongated vowel/consonant screams ('Awwwww' -> 'Aww', 'Nooooo' -> 'Noo')
    clean = re.sub(r"([a-zA-Z])\1{2,}", r"\1\1", clean)
    clean = clean.replace("__MESUGAKI_GASPH__", "Hah" if is_kokoro else "Haaaaah")
    clean = clean.replace("__MESUGAKI_ZAKODRAWL__", "Zako" if is_kokoro else "Zaaaaako")

    # 4. Cleanse 'Zako~♡' and all '~♡' variants
    # Cleanly preserve intended punctuation (!, ?, .) without speaking 'tilde' or 'heart'
    clean = re.sub(r"~\s*[♡♥❤💕]+\s*([?!.]*)", r"\1", clean)
    clean = re.sub(r"~\s*([?!.]*)", r"\1", clean)
    clean = re.sub(r"[~♡♥❤💕]", "", clean)

    # 5. Phonetic pacing hijacks:
    # Keep natural 'Zako' (zˈɑːkəʊ) for Kokoro; clip short 'Zako' -> 'Zacco' only on legacy neural TTS
    if not is_kokoro:
        clean = re.sub(r"(?i)\bzako\b", "Zacco", clean)

    # 6. Strip single/double/backtick quotes around command names so TTS doesn't say 'quote'
    clean = re.sub(r"['\"`](\w+)['\"`]", r"\1", clean)

    # 7. Fix double or awkward punctuation
    clean = re.sub(r"\s+([,.?!])", r"\1", clean)
    clean = re.sub(r"\.{2,}", ".", clean)
    clean = re.sub(r"\?+", "?", clean)
    clean = re.sub(r"!+", "!", clean)

    clean = clean.strip()
    if clean and clean[-1] not in ".!?":
        clean += "."

    return clean


def play_audio(samples, sample_rate):
    """Play audio via PipeWire/PulseAudio (pw-play/paplay) or sounddevice."""
    # Prefer pw-play / paplay on Linux to route directly to active PipeWire/Bluetooth sink
    for player in ["pw-play", "paplay"]:
        if subprocess.call(["which", player], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = tmp.name
                sf.write(tmp_path, samples, sample_rate)
            try:
                subprocess.run([player, tmp_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            return

    # Fallback to sounddevice
    try:
        import sounddevice as sd
        sd.play(samples, sample_rate)
        sd.wait()
    except Exception:
        pass


def split_into_chunks(text: str) -> list[str]:
    """Split text into sentence/prosody chunks for lower latency and distinct intonation."""
    # Split on sentence boundaries (. ! ?) while keeping punctuation attached
    raw_chunks = re.split(r"(?<=[.!?])\s+", text)
    chunks = [c.strip() for c in raw_chunks if c.strip()]
    return chunks if chunks else [text]


def pop_stream_chunk(buf: str, allow_clause_split: bool = False) -> tuple[str | None, str]:
    """Extract the next speakable chunk from a streaming token buffer, returning (chunk, rest)."""
    # Primary boundary: completed sentence ender (. ! ? optionally after ~♡), em-dash, or standalone tilde opener followed by whitespace
    m = re.match(r"^(.*?(?:[.!?]+(?:~♡[?!.]*)?|~♡[?!.]*|—|~))\s+(.*)$", buf, flags=re.DOTALL)
    if m:
        head, tail = m.group(1).strip(), m.group(2)
        # Keep ellipsis or ~♡ trailing punctuation attached when tail starts with punct
        if head and (not tail or tail[0] not in ".!?♡"):
            return head, tail

    # Adaptive clause hack: if no audio has started yet, flush long lead clauses on comma/semicolon
    if allow_clause_split:
        m_clause = re.match(r"^(\S+(?:\s+\S+){3,}?[,;])\s+(.*)$", buf, flags=re.DOTALL)
        if m_clause:
            return m_clause.group(1).strip(), m_clause.group(2)

    return None, buf


def main():
    raw_text = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else sys.stdin.read()
    if not raw_text.strip():
        return

    text = clean_text_for_speech(raw_text, backend="kokoro")
    if not text:
        return

    if not os.path.isfile(MODEL_PATH) or not os.path.isfile(VOICES_PATH):
        return

    chunks = split_into_chunks(text)

    try:
        kokoro = load_kokoro(MODEL_PATH, VOICES_PATH, threads=KOKORO_THREADS)
        voice = resolve_kokoro_voice(KOKORO_VOICE, VOICES_PATH)
        for chunk in chunks:
            samples, sr = kokoro.create(chunk, voice=voice, speed=VOICE_SPEED, lang=KOKORO_LANG)
            if samples is not None and len(samples) > 0:
                play_audio(np.asarray(samples, dtype=np.float32), sr)
    except Exception:
        pass


if __name__ == "__main__":
    main()
