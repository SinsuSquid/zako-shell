#!/usr/bin/env python3
"""
zako-voice.py - Audio speech synthesis for zako-shell powered by Kokoro-82M ONNX.
Enforces audible Hostile Ergonomics whenever Zako triggers exit code != 0.
"""

import os
import sys
import re
import json
import tempfile
import subprocess
from functools import lru_cache
import numpy as np
import soundfile as sf

ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

# Resolve directories relative to this script
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
KOKORO_DIR = os.path.join(SCRIPT_DIR, "voices", "kokoro")

MODEL_PATH = os.environ.get("ZAKO_KOKORO_MODEL", os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx"))
VOICES_PATH = os.environ.get("ZAKO_KOKORO_VOICES", os.path.join(KOKORO_DIR, "voices-v1.0.bin"))
KOKORO_VOICE = os.environ.get("ZAKO_KOKORO_VOICE", "0.65*af_bella+0.35*af_heart")
VOICE_SPEED = float(os.environ.get("ZAKO_KOKORO_SPEED", os.environ.get("ZAKO_VOICE_SPEED", "0.92")))
KOKORO_LANG = os.environ.get("ZAKO_KOKORO_LANG", "en-us")
KOKORO_THREADS = int(os.environ.get("ZAKO_KOKORO_THREADS", os.environ.get("ZAKO_CPU_THREADS", "6")))
DICTIONARY_PATH = os.environ.get("ZAKO_DICTIONARY", os.path.join(SCRIPT_DIR, "zako-dictionary.json"))

# Canonical fallback openers when zako-dictionary.json is absent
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


def load_dictionary(path: str = DICTIONARY_PATH) -> dict:
    """Load the published Zako Dictionary JSON, falling back cleanly if missing."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception as e:
        print(f"[!] Warning: could not load Zako dictionary '{path}': {e}", file=sys.stderr)
    return {"openers": {"default": list(CACHED_OPENERS)}, "closers": {"default": ["Pathethic~♡", "Zako~♡!"]}}


def iter_dictionary_phrases(path: str = DICTIONARY_PATH) -> list[str]:
    """Return deduplicated list of all opener and closer phrases from zako-dictionary.json."""
    data = load_dictionary(path)
    seen = set()
    phrases = []
    for section in ("openers", "closers"):
        group = data.get(section, {})
        entries = group.values() if isinstance(group, dict) else [group]
        for bucket in entries:
            if not isinstance(bucket, list):
                continue
            for item in bucket:
                s = str(item).strip()
                if s and s not in seen:
                    seen.add(s)
                    phrases.append(s)
    return phrases or list(CACHED_OPENERS)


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


def clean_text_for_speech(text: str, backend: str = "kokoro") -> str:
    """
    Sanitize LLM output for crisp offline Kokoro-82M / espeak-ng phonetics.
    Normalizes elongated anime tropes ('Haaaaah?!', 'Zaaaaako~♡', 'Pfft—')
    while preserving natural 'Zako' pronunciation.
    """
    if not text:
        return ""

    # 1. Strip terminal ANSI color codes and avatar prefix
    clean = ANSI_ESCAPE_RE.sub("", text)
    clean = re.sub(r"^🐟\s*:\s*", "", clean)

    # 2. Interjection & punctuation hijacks for natural espeak-ng phonetics
    clean = re.sub(r"(?i)\bh+a+h*\b([?!]*)", r"__MESUGAKI_GASPH__\1", clean)
    clean = re.sub(r"(?i)\be+h+\b([?!~]*)", r"Eh\1", clean)
    clean = re.sub(r"(?i)\ba+w+\b([?!~]*)", r"Aw\1", clean)
    for interj in (r"p+f+t+", r"hm+p+h*", r"tch+"):
        clean = re.sub(rf"(?i)\b{interj}\b[—\-]*", "Ugh,", clean)
    clean = re.sub(r"\s*[—–]+\s*|\s*--\s*", ", ", clean)

    # Collapse elongated teasing 'Zaaaaako' and repeated scream characters ('Awwwww' -> 'Aww')
    clean = re.sub(r"(?i)\bza{2,}ko\b", "Zako", clean)
    clean = re.sub(r"([a-zA-Z])\1{2,}", r"\1\1", clean)
    clean = clean.replace("__MESUGAKI_GASPH__", "Hah")

    # 3. Strip '~♡' decorations while preserving intended punctuation
    clean = re.sub(r"~\s*[♡♥❤💕]+\s*([?!.]*)", r"\1", clean)
    clean = re.sub(r"~\s*([?!.]*)", r"\1", clean)
    clean = re.sub(r"[~♡♥❤💕]", "", clean)

    # 4. Strip quotes around command names so TTS doesn't speak 'quote'
    clean = re.sub(r"['\"`](\w+)['\"`]", r"\1", clean)

    # 5. Normalize spacing and repeated punctuation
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


_OPENER_PUNCT_DELIM = r"[—–~,!?.…]+\s*"


@lru_cache(maxsize=1)
def _fallback_opener_re() -> re.Pattern:
    """Build a cached regex matching dictionary opener stems for fallback framing strip."""
    stems = set()
    data = load_dictionary()
    group = data.get("openers", {})
    entries = group.values() if isinstance(group, dict) else [group]
    for bucket in list(entries) + [list(CACHED_OPENERS)]:
        if not isinstance(bucket, list):
            continue
        for phrase in bucket:
            stem = re.sub(r"[~!?.…—–\-\s]+$", "", str(phrase).strip())
            if len(stem) >= 3:
                stems.add(re.escape(stem))
    interjections = r"(?:h+a+h*|e+h+|z+a+k+o+|pfft|tch|hm+p+h*)(?:[—–~,!?.…]+\s*|\s+)"
    stem_alt = f"(?:{'|'.join(sorted(stems, key=len, reverse=True))}){_OPENER_PUNCT_DELIM}"
    return re.compile(rf"^(?i)(?:{stem_alt}|{interjections})", flags=re.DOTALL)


def strip_body_framing(text: str, opener: str = "", closer: str = "") -> str:
    """Strip echoed leading opener or trailing Zako/~♡ closer from Slot 2 LLM body."""
    body = ANSI_ESCAPE_RE.sub("", text or "").strip()
    if not body:
        return ""

    # 1. Cut off anything after first '~♡' (prevents duplicated second-sentence closers)
    if "~♡" in body:
        body = body.split("~♡", 1)[0].strip()

    # 2. Strip echoed opener prefix (selected opener or any dictionary opener stem)
    if opener:
        op_stem = re.sub(r"[~!?.…—–\s]+$", "", opener.strip())
        if body.lower().startswith(opener.strip().lower()):
            body = body[len(opener.strip()):].lstrip(" ,—–~-")
        elif op_stem and len(op_stem) >= 3:
            m_op = re.match(rf"^(?i){re.escape(op_stem)}{_OPENER_PUNCT_DELIM}(.*)$", body, flags=re.DOTALL)
            if m_op:
                body = m_op.group(1).strip()

    body = _fallback_opener_re().sub("", body).strip()

    # Keep only ONE crisp middle sentence burst in 3-slot mode (require space/EOL after punct to keep './solver' intact)
    m_first = re.match(r"^(.+?[.!?]+)(?:\s+|$)", body)
    if m_first:
        body = m_first.group(1).strip()

    # 3. Strip trailing closer echo (', Zako!', 'Zako?', echoed closer stem) so Slot 3 flows cleanly
    if closer:
        cl_norm = re.sub(r"[~♡!?.…\s]+$", "", closer.strip())
        if cl_norm and len(cl_norm) >= 4:
            body = re.sub(rf"[,;:\s\-]+(?i){re.escape(cl_norm)}[~♡!?.…\s]*$", "", body).strip()
    body = re.sub(r"[,;:\s\-]+(?i)z+a+k+o+[~♡♥❤💕!?.…\s]*$", "", body).strip()
    body = re.sub(r"[~♡♥❤💕]+[!?.…\s]*$", "", body).strip()
    body = re.sub(r"[,;:\-]+$", "", body).strip()

    if body:
        body = body[0].upper() + body[1:]
        if body[-1] not in ".!?":
            body += "."
    return body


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
