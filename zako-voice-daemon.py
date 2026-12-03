#!/usr/bin/env python3
"""
zako-voice-daemon.py - Persistent background audio daemon for zako-shell.
Powered exclusively by offline Kokoro-82M + Kasane Teto (重音テト) RVC v2:
- Base TTS: Offline Kokoro-82M ONNX (0.65*af_bella + 0.35*af_heart @ 0.92x)
- Ultra-Fast Direct In-Memory Pipeline:
  * Preloaded Kokoro-82M ONNX synthesizer
  * Preloaded HuBERT feature extractor
  * Preloaded RMVPE deep pitch estimator (studio quality)
  * Preloaded FAISS vector retrieval index (zero disk reload lag)
  * Optimized ONNX Runtime engine (KasaneTeto.onnx, 6 threads, ORT_ENABLE_ALL)
- Pitch: +5 (The Calibrated Sweet Spot)
Delivers instant, 100% offline audible psychological damage whenever exit code != 0.
"""

import os
import sys
import time
import io
import queue
import re
import hashlib
import tempfile
import subprocess
import threading
import json
import http.client
from collections import OrderedDict
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from typing import Optional
import soundfile as sf
import numpy as np

# Ensure torch.load can load weights smoothly
try:
    import torch
    _orig_torch_load = torch.load

    def _patched_torch_load(*args, **kwargs):
        if "weights_only" not in kwargs:
            kwargs["weights_only"] = False
        return _orig_torch_load(*args, **kwargs)

    torch.load = _patched_torch_load
except ImportError:
    pass

# Import text sanitization and chunking from zako-voice
import importlib.util
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
voice_spec = importlib.util.spec_from_file_location("zako_voice", os.path.join(SCRIPT_DIR, "zako-voice.py"))
zako_voice = importlib.util.module_from_spec(voice_spec)
voice_spec.loader.exec_module(zako_voice)

# Server Configuration
HOST = os.environ.get("ZAKO_VOICE_HOST", "127.0.0.1")
PORT = int(os.environ.get("ZAKO_VOICE_PORT", "11435"))
ENABLE_RVC = os.environ.get("ZAKO_RVC", "1").lower() in ("1", "true", "yes")

# Base TTS Engine: Offline Kokoro-82M ONNX
KOKORO_DIR = os.path.join(SCRIPT_DIR, "voices", "kokoro")
KOKORO_MODEL_PATH = os.environ.get("ZAKO_KOKORO_MODEL", os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx"))
KOKORO_VOICES_PATH = os.environ.get("ZAKO_KOKORO_VOICES", os.path.join(KOKORO_DIR, "voices-v1.0.bin"))
KOKORO_VOICE = os.environ.get("ZAKO_KOKORO_VOICE", "0.65*af_bella+0.35*af_heart")
KOKORO_SPEED = float(os.environ.get("ZAKO_KOKORO_SPEED", "0.92"))
KOKORO_LANG = os.environ.get("ZAKO_KOKORO_LANG", "en-us")

# Model Paths: Kasane Teto & RMVPE
TETO_ONNX_PATH = os.environ.get("ZAKO_TETO_MODEL", os.path.join(SCRIPT_DIR, "voices", "KasaneTeto.onnx"))
TETO_INDEX_PATH = os.environ.get("ZAKO_TETO_INDEX", os.path.join(SCRIPT_DIR, "voices", "KasaneTeto.index"))
RMVPE_PATH = os.environ.get("ZAKO_RMVPE_PATH", os.path.join(SCRIPT_DIR, "rmvpe.pt"))
DISK_CACHE_DIR = os.environ.get("ZAKO_CACHE_DIR", os.path.join(SCRIPT_DIR, "voices", "cache"))

# RVC Parameters (Default: +5 pitch, rmvpe method)
RVC_PITCH = int(os.environ.get("ZAKO_RVC_PITCH", "5"))
RVC_METHOD = os.environ.get("ZAKO_RVC_METHOD", "rmvpe")
INDEX_RATE = float(os.environ.get("ZAKO_INDEX_RATE", "0.65"))
CPU_THREADS = int(os.environ.get("ZAKO_CPU_THREADS", "6"))
KOKORO_THREADS = int(os.environ.get("ZAKO_KOKORO_THREADS", str(CPU_THREADS)))
RVC_TPAD_MS = int(os.environ.get("ZAKO_RVC_TPAD_MS", "200"))
MAX_CHUNK_CACHE = int(os.environ.get("ZAKO_CHUNK_CACHE_MAX", "256"))


class DirectOnnxNetG:
    """Zero-overhead ONNX generator caller."""
    def __init__(self, session):
        self.session = session

    def infer(self, phone, phone_lengths, pitch, nsff0, sid, rate=None):
        inputs = {
            "phone": phone.cpu().float().numpy(),
            "phone_lengths": phone_lengths.cpu().numpy(),
            "pitch": pitch.cpu().numpy(),
            "nsff0": nsff0.cpu().float().numpy(),
            "sid": sid.cpu().numpy() if hasattr(sid, "cpu") else np.array([sid], dtype=np.int64),
            "rate": np.array([rate if rate is not None else 1.0], dtype=np.float32),
        }
        out = self.session.run(None, inputs)
        return (torch.from_numpy(out[0]),)


class VoiceServer:
    def __init__(self, start_worker: bool = True, prewarm: bool = True):
        self.kokoro = None
        self.kokoro_voice = None
        self.signal = None
        self.hubert = None
        self.rmvpe = None
        self.pipe = None
        self.net_g = None
        self.index = None
        self.big_npy = None
        self.lock = threading.Lock()
        self.cache_lock = threading.Lock()
        self.chunk_cache: OrderedDict[tuple[str, int, float], tuple[np.ndarray, int]] = OrderedDict()
        self.play_queue = queue.Queue()
        if start_worker:
            self.player_thread = threading.Thread(target=self._playback_worker, daemon=True)
            self.player_thread.start()
        self._init_engine()
        loaded = self._preload_disk_cache()
        if loaded:
            print(f"  ✓ Loaded {loaded} pre-baked Zako Dictionary clips from '{DISK_CACHE_DIR}' in <0.1s! 📖")
        if prewarm:
            threading.Thread(target=self._prewarm_openers, daemon=True).start()

    def _playback_worker(self):
        """Asynchronous playback thread: keeps speakers pumping while next chunks convert!"""
        while True:
            item = self.play_queue.get()
            if item is None:
                break
            samples, sr, on_start = item
            if on_start:
                try:
                    on_start()
                except Exception:
                    pass
            try:
                self._play_samples(samples, sr)
            except Exception as e:
                print(f"[!] Worker playback error: {e}")
            finally:
                self.play_queue.task_done()

    def _init_engine(self):
        from scipy import signal
        self.signal = signal

        # Preload offline Kokoro-82M base TTS (core-pinned ONNX session)
        if os.path.isfile(KOKORO_MODEL_PATH) and os.path.isfile(KOKORO_VOICES_PATH):
            try:
                t_k = time.time()
                self.kokoro = zako_voice.load_kokoro(KOKORO_MODEL_PATH, KOKORO_VOICES_PATH, threads=KOKORO_THREADS)
                self.kokoro_voice = zako_voice.resolve_kokoro_voice(KOKORO_VOICE, KOKORO_VOICES_PATH)
                print(f"  ✓ Kokoro-82M preloaded in {time.time() - t_k:.2f}s ({KOKORO_VOICE} @ {KOKORO_SPEED}x, {KOKORO_THREADS} thr)")
            except Exception as e:
                print(f"[!] Error loading Kokoro-82M: {e}")
                self.kokoro = None
        else:
            print(f"[!] Warning: Kokoro-82M model files not found in '{KOKORO_DIR}'.")

        if not ENABLE_RVC:
            print("[*] RVC is disabled by configuration. Running in raw Kokoro-82M mode.")
            return

        if not os.path.isfile(TETO_ONNX_PATH):
            print(f"[!] Warning: KasaneTeto.onnx not found at '{TETO_ONNX_PATH}'. Running without RVC.")
            return

        print(f"[*] Preloading Kasane Teto In-Memory Engine (Kokoro, pitch=+{RVC_PITCH}, method={RVC_METHOD})...")
        t_start = time.time()
        try:
            import onnxruntime as ort
            import faiss
            from infer_rvc_python.lib.audio import load_audio
            from infer_rvc_python.root_pipe import VC, bh, ah
            from infer_rvc_python.main import load_hu_bert, Config
            from infer_rvc_python.lib.rmvpe import RMVPE

            self.load_audio = load_audio
            self.bh = bh
            self.ah = ah

            config = Config(only_cpu=True)
            print("  [1/4] Loading HuBERT feature extractor...")
            self.hubert = load_hu_bert(config, None)

            if "rmvpe" in RVC_METHOD and os.path.isfile(RMVPE_PATH):
                print(f"  [2/4] Loading RMVPE pitch estimator from '{os.path.basename(RMVPE_PATH)}'...")
                self.rmvpe = RMVPE(RMVPE_PATH, is_half=False, device="cpu")
            else:
                self.rmvpe = None

            print(f"  [3/4] Optimizing ONNX Runtime ({CPU_THREADS} threads)...")
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = CPU_THREADS
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            onnx_session = ort.InferenceSession(TETO_ONNX_PATH, opts)
            self.net_g = DirectOnnxNetG(onnx_session)

            print("  [4/4] Pre-caching FAISS retrieval index...")
            if os.path.isfile(TETO_INDEX_PATH):
                self.index = faiss.read_index(TETO_INDEX_PATH)
                self.big_npy = self.index.reconstruct_n(0, self.index.ntotal)
                has_index = True
            else:
                self.index = None
                self.big_npy = None
                has_index = False

            self.pipe = VC(40000, config)
            # Trim excess reflection padding (default 1.0s/side -> 0.20s) for 1.7x-2.4x faster chunk RVC
            pad_frames = max(10, int(round(RVC_TPAD_MS / 10.0)))
            self.pipe.t_pad = self.pipe.window * pad_frames
            self.pipe.t_pad_tgt = self.pipe.t_pad * 40000 // 16000
            if self.rmvpe:
                self.pipe.model_rmvpe = self.rmvpe

            # Warmup pass
            try:
                self._fast_convert(np.zeros(16000, dtype=np.float32), pitch_shift=RVC_PITCH)
            except Exception as e:
                print(f"[!] Warmup pass notice: {e}")

            dur = time.time() - t_start
            index_str = "with FAISS index" if has_index else "without index"
            print(f"  ✓ Kasane Teto In-Memory Engine warmed up in {dur:.2f}s ({index_str})! 🥖✨")
        except Exception as e:
            print(f"[!] Error preloading Kasane Teto engine: {e}")
            import traceback
            traceback.print_exc()
            self.net_g = None

    def _play_samples(self, samples: np.ndarray, sample_rate: int):
        """Zero-disk playback: stream WAV bytes directly to PipeWire via stdin."""
        buf = io.BytesIO()
        sf.write(buf, samples, sample_rate, format="WAV")
        wav_bytes = buf.getvalue()
        try:
            p = subprocess.Popen(
                ["pw-play", "-"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            p.communicate(wav_bytes)
        except Exception:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(wav_bytes)
                tmp_path = tmp.name
            try:
                subprocess.run(["pw-play", tmp_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

    def _fast_convert(self, audio: np.ndarray, pitch_shift: int, index_rate: Optional[float] = None) -> np.ndarray:
        """Direct zero-disk-reload in-memory RVC conversion."""
        audio_max = np.abs(audio).max() / 0.95
        if audio_max > 1:
            audio = audio / audio_max

        audio = self.signal.filtfilt(self.bh, self.ah, audio)
        audio_pad = np.pad(audio, (self.pipe.t_pad, self.pipe.t_pad), mode="reflect")
        p_len = audio_pad.shape[0] // self.pipe.window

        pitch, pitchf = self.pipe.get_f0(
            "dummy.wav", audio_pad, p_len, pitch_shift, RVC_METHOD, 3, None
        )
        pitch = pitch[:p_len]
        pitchf = pitchf[:p_len]
        pitch = torch.tensor(pitch, device="cpu").unsqueeze(0).long()
        pitchf = torch.tensor(pitchf, device="cpu").unsqueeze(0).float()

        eff_rate = index_rate if index_rate is not None else INDEX_RATE
        audio_opt = self.pipe.vc(
            self.hubert,
            self.net_g,
            0,
            audio_pad,
            pitch,
            pitchf,
            [0, 0, 0],
            self.index,
            self.big_npy,
            eff_rate if self.index else 0.0,
            "v2",
            0.33,
        )
        output_samples = audio_opt[self.pipe.t_pad_tgt : -self.pipe.t_pad_tgt]
        return output_samples

    @staticmethod
    def _trim_silence(audio: np.ndarray, thr: float = 0.008, pad: int = 800) -> np.ndarray:
        idx = np.where(np.abs(audio) > thr)[0]
        if len(idx) == 0:
            return audio
        return audio[max(0, int(idx[0]) - pad) : min(len(audio), int(idx[-1]) + pad)]

    def _synthesize_kokoro(self, text: str) -> Optional[np.ndarray]:
        """Synthesize base audio offline in-memory using Kokoro-82M ONNX."""
        if self.kokoro is None:
            return None
        try:
            audio_24k, sr = self.kokoro.create(
                text, voice=self.kokoro_voice, speed=KOKORO_SPEED, lang=KOKORO_LANG
            )
            audio_24k = self._trim_silence(audio_24k.astype(np.float32))
            if sr == 24000:
                return self.signal.resample_poly(audio_24k, 2, 3).astype(np.float32)
            elif sr != 16000:
                import librosa
                return librosa.resample(audio_24k, orig_sr=sr, target_sr=16000)
            return audio_24k
        except Exception as e:
            print(f"[!] Offline Kokoro-82M synthesis failed: {e}")
            return None

    def _disk_cache_path(self, speech_chunk: str, pitch_shift: int, index_rate: float) -> str:
        """Deterministic disk cache path keyed by text and full TTS+RVC synthesis settings."""
        sig = {
            "text": speech_chunk,
            "voice": KOKORO_VOICE,
            "speed": round(KOKORO_SPEED, 3),
            "lang": KOKORO_LANG,
            "rvc": self.net_g is not None,
            "model": os.path.basename(TETO_ONNX_PATH) if self.net_g is not None else "",
            "pitch": int(pitch_shift),
            "index": round(float(index_rate), 3),
            "method": RVC_METHOD,
            "tpad_ms": RVC_TPAD_MS,
        }
        digest = hashlib.sha256(json.dumps(sig, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        return os.path.join(DISK_CACHE_DIR, f"{digest}.wav")

    def _load_disk_clip(self, speech_chunk: str, pitch_shift: int, index_rate: float) -> Optional[tuple[np.ndarray, int]]:
        path = self._disk_cache_path(speech_chunk, pitch_shift, index_rate)
        if not os.path.isfile(path):
            return None
        try:
            samples, sr = sf.read(path, dtype="float32")
            return np.asarray(samples, dtype=np.float32), int(sr)
        except Exception:
            return None

    def _save_disk_clip(self, speech_chunk: str, pitch_shift: int, index_rate: float, samples: np.ndarray, sr: int):
        path = self._disk_cache_path(speech_chunk, pitch_shift, index_rate)
        try:
            os.makedirs(DISK_CACHE_DIR, exist_ok=True)
            tmp_path = f"{path}.{threading.get_ident()}.tmp.wav"
            sf.write(tmp_path, np.asarray(samples, dtype=np.float32), int(sr))
            os.replace(tmp_path, path)
        except Exception:
            pass

    def _put_mem_cache(self, key: tuple[str, int, float], samples: np.ndarray, sr: int):
        with self.cache_lock:
            self.chunk_cache[key] = (samples, sr)
            self.chunk_cache.move_to_end(key)
            while len(self.chunk_cache) > MAX_CHUNK_CACHE:
                self.chunk_cache.popitem(last=False)

    def _preload_disk_cache(self) -> int:
        """Load pre-rendered Zako Dictionary audio clips from disk into RAM."""
        if not os.path.isdir(DISK_CACHE_DIR):
            return 0
        count = 0
        pitches = sorted({4, 5, 7, RVC_PITCH})
        for phrase in zako_voice.iter_dictionary_phrases():
            speech_chunk = zako_voice.clean_text_for_speech(phrase, backend="kokoro")
            if not speech_chunk:
                continue
            for p in pitches:
                key = (speech_chunk, int(p), round(INDEX_RATE, 3))
                clip = self._load_disk_clip(speech_chunk, p, INDEX_RATE)
                if clip is not None:
                    self._put_mem_cache(key, clip[0], clip[1])
                    count += 1
        return count

    def build_dictionary_cache(self, pitches: tuple[int, ...] = (5, 7)) -> tuple[int, int]:
        """Pre-render all Zako Dictionary entries to persistent disk cache for requested pitches."""
        phrases = zako_voice.iter_dictionary_phrases()
        built = 0
        skipped = 0
        total = len(phrases) * len(pitches)
        done = 0
        for p in pitches:
            for phrase in phrases:
                done += 1
                speech_chunk = zako_voice.clean_text_for_speech(phrase, backend="kokoro")
                if not speech_chunk:
                    continue
                if os.path.isfile(self._disk_cache_path(speech_chunk, p, INDEX_RATE)):
                    skipped += 1
                    continue
                samples, sr = self._synthesize_chunk(speech_chunk, pitch_shift=p, index_rate=INDEX_RATE, persist_disk=True)
                if samples is not None:
                    built += 1
                print(f"  [{done}/{total}] Cached '{phrase}' (pitch=+{p}) 🥖")

        # Prune stale disk cache files removed from zako-dictionary.json
        valid_files = {
            os.path.basename(self._disk_cache_path(zako_voice.clean_text_for_speech(ph, backend="kokoro"), pp, INDEX_RATE))
            for ph in phrases
            for pp in set(pitches) | {4, RVC_PITCH}
        }
        if os.path.isdir(DISK_CACHE_DIR):
            for fname in os.listdir(DISK_CACHE_DIR):
                if fname.endswith(".wav") and fname not in valid_files:
                    try:
                        os.remove(os.path.join(DISK_CACHE_DIR, fname))
                    except Exception:
                        pass
        return built, skipped

    def _prewarm_openers(self):
        """Asynchronously warm any uncached dictionary entries for default pitch in background."""
        if self.kokoro is None:
            return
        time.sleep(0.05)
        for phrase in zako_voice.iter_dictionary_phrases():
            speech_chunk = zako_voice.clean_text_for_speech(phrase, backend="kokoro")
            if not speech_chunk:
                continue
            key = (speech_chunk, RVC_PITCH, round(INDEX_RATE, 3))
            with self.cache_lock:
                if key in self.chunk_cache:
                    continue
            with self.lock:
                try:
                    self._synthesize_chunk(speech_chunk, pitch_shift=RVC_PITCH, index_rate=INDEX_RATE, persist_disk=True)
                except Exception:
                    pass
            time.sleep(0.02)

    def _synthesize_chunk(
        self,
        speech_chunk: str,
        pitch_shift: int,
        index_rate: float,
        persist_disk: bool = False,
    ) -> tuple[Optional[np.ndarray], int]:
        """Synthesize (or load cached) audio samples for one normalized speech chunk."""
        key = (speech_chunk, int(pitch_shift), round(float(index_rate), 3))
        with self.cache_lock:
            cached = self.chunk_cache.get(key)
            if cached is not None:
                self.chunk_cache.move_to_end(key)
                return cached

        disk_clip = self._load_disk_clip(speech_chunk, pitch_shift, index_rate)
        if disk_clip is not None:
            self._put_mem_cache(key, disk_clip[0], disk_clip[1])
            return disk_clip

        audio_16k = self._synthesize_kokoro(speech_chunk)
        if audio_16k is None or len(audio_16k) == 0:
            return None, 16000

        if self.net_g:
            samples = self._fast_convert(audio_16k, pitch_shift=pitch_shift, index_rate=index_rate)
            sr = 40000
        else:
            samples = audio_16k
            sr = 16000

        # Persist short dictionary/preset clips (including lazy +4 hits) to RAM & disk
        is_short = len(speech_chunk.split()) <= 5 and len(speech_chunk) <= 42
        if persist_disk or is_short:
            self._put_mem_cache(key, samples, sr)
            self._save_disk_clip(speech_chunk, pitch_shift, index_rate, samples, sr)

        return samples, sr

    def _enqueue_chunk(self, display_chunk: str, eff_pitch: int, eff_index: float, on_chunk_play=None):
        """Sanitize, synthesize (or hit cache), and queue a single chunk for playback."""
        speech_chunk = zako_voice.clean_text_for_speech(display_chunk, backend="kokoro")
        if not speech_chunk:
            return
        samples, sr = self._synthesize_chunk(speech_chunk, pitch_shift=eff_pitch, index_rate=eff_index)
        if samples is None or len(samples) == 0:
            return
        cb = (lambda d=display_chunk: on_chunk_play(d)) if on_chunk_play else None
        self.play_queue.put((samples, sr, cb))

    @staticmethod
    def _finalize_roast_text(raw_text: str) -> str:
        raw = re.sub(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", raw_text).strip()
        if not raw:
            return ""
        if "~♡" in raw:
            m = re.match(r"^(.*?~♡[?!.]*)", raw, flags=re.DOTALL)
            if m:
                raw = m.group(1)
        else:
            m = re.match(r"^((?:[^.!?]+[.!?]){1,2})", raw, flags=re.DOTALL)
            if m:
                raw = m.group(1)
        return raw.replace("\r", "").replace("\n", " ").strip()

    @staticmethod
    def _save_roast_state(memory_meta: Optional[dict], response_text: str):
        if not isinstance(memory_meta, dict) or not response_text:
            return
        state_file = str(memory_meta.get("state_file", ""))
        if not state_file.startswith("/tmp/"):
            return
        try:
            epoch = str(memory_meta.get("epoch", ""))
            streak = str(memory_meta.get("streak", "1"))
            cmd = str(memory_meta.get("cmd", "")).replace("\n", " ").replace("\r", " ")
            clean_roast = response_text.replace("\n", " ").replace("\r", " ")
            with open(state_file, "w", encoding="utf-8") as f:
                f.write(f"{epoch}\n{streak}\n{cmd}\n{clean_roast}\n")
        except Exception:
            pass

    def speak(self, text: str, pitch_shift: Optional[int] = None, index_rate: Optional[float] = None):
        """Process and speak text chunk-by-chunk with instant pipelined conveyor belt."""
        self.speak_stream(text, pitch_shift=pitch_shift, index_rate=index_rate, on_chunk_play=None)

    def speak_stream(self, text: str, pitch_shift: Optional[int] = None, index_rate: Optional[float] = None, on_chunk_play=None):
        """Process and speak text chunk-by-chunk with sample-accurate lipsync callbacks."""
        eff_pitch = pitch_shift if pitch_shift is not None else RVC_PITCH
        eff_index = index_rate if index_rate is not None else INDEX_RATE
        with self.lock:
            # Strip ANSI and avatar header if present, preserving original casing & 'Zako'
            raw_text = re.sub(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", text)
            raw_text = re.sub(r"^🐟\s*:\s*", "", raw_text).strip()
            chunks = zako_voice.split_into_chunks(raw_text)

            for chunk in chunks:
                if not chunk.strip():
                    continue
                try:
                    self._enqueue_chunk(chunk.strip(), eff_pitch, eff_index, on_chunk_play=on_chunk_play)
                except Exception as e:
                    print(f"[!] Synthesis error on chunk: {e}")

            # Wait for all audio in the conveyor belt to finish playing
            self.play_queue.join()

    def _open_llm_stream(self, llm_url: str, llm_payload: dict, timeout: float):
        parsed = urlparse(llm_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        path = parsed.path or "/v1/chat/completions"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        req_payload = dict(llm_payload)
        req_payload["stream"] = True
        if port == 11434 and "keep_alive" not in req_payload:
            req_payload["keep_alive"] = -1
        body_bytes = json.dumps(req_payload).encode("utf-8")

        conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(host, port, timeout=timeout)
        try:
            conn.request("POST", path, body=body_bytes, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            return None, None
        if resp.status != 200:
            try:
                resp.read()
            except Exception:
                pass
            conn.close()
            return None, None
        return conn, resp

    def _iter_sse_deltas(self, resp):
        """Yield streamed token strings from an OpenAI or Ollama SSE/NDJSON response."""
        while True:
            line_b = resp.fp.readline()
            if not line_b:
                break
            line = line_b.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if line.startswith("data:"):
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    obj = json.loads(data_str)
                except Exception:
                    continue
                choices = obj.get("choices") or []
                if choices:
                    delta = choices[0].get("delta", {}).get("content") or choices[0].get("message", {}).get("content") or ""
                    finish = choices[0].get("finish_reason")
                else:
                    delta = obj.get("message", {}).get("content") or ""
                    finish = "stop" if obj.get("done") else None
            else:
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                delta = obj.get("message", {}).get("content") or ""
                finish = "stop" if obj.get("done") else None
            yield delta, finish

    def roast_stream(
        self,
        llm_url: str,
        llm_payload: dict,
        pitch_shift: Optional[int] = None,
        index_rate: Optional[float] = None,
        timeout: float = 8.0,
        memory_meta: Optional[dict] = None,
        opener: str = "",
        closer: str = "",
        on_start=None,
        on_chunk_play=None,
    ) -> bool:
        """Stream LLM tokens into TTS+RVC, firing pre-cached Slot 1+3 in 3-slot mode for ~15ms TTFA."""
        eff_pitch = pitch_shift if pitch_shift is not None else RVC_PITCH
        eff_index = index_rate if index_rate is not None else INDEX_RATE

        # Instant-Fire 3-Slot mode: fire cached Opener (~15ms) concurrently with LLM Body generation
        if opener and closer:
            raw_parts: list[str] = []
            llm_done = threading.Event()

            def _fetch_body():
                conn, resp = self._open_llm_stream(llm_url, llm_payload, timeout)
                if resp is None:
                    llm_done.set()
                    return
                raw_acc = ""
                try:
                    for delta, finish in self._iter_sse_deltas(resp):
                        if delta:
                            if "\n" in delta:
                                piece = delta.split("\n", 1)[0]
                                raw_acc += piece
                                raw_parts.append(piece)
                                break
                            raw_acc += delta
                            raw_parts.append(delta)
                            if "~♡" in raw_acc:
                                break
                            # Stop right after one complete non-opener sentence in 3-slot mode
                            if raw_acc.rstrip()[-1:] in ".!?" and len(raw_acc) > len(opener) + 12:
                                candidate = zako_voice.strip_body_framing(raw_acc, opener=opener, closer=closer)
                                if len(candidate.split()) >= 3:
                                    break
                        if finish:
                            break
                except Exception as e:
                    print(f"[!] 3-slot LLM stream notice: {e}")
                finally:
                    llm_done.set()
                    try:
                        conn.close()
                    except Exception:
                        pass

            threading.Thread(target=_fetch_body, daemon=True).start()
            with self.lock:
                if on_start:
                    try:
                        on_start()
                    except Exception:
                        pass
                # Slot 1: cached Opener plays in ~15ms while Ollama runs in parallel!
                self._enqueue_chunk(opener, eff_pitch, eff_index, on_chunk_play=on_chunk_play)

                llm_done.wait(timeout=timeout + 2.0)
                body_text = zako_voice.strip_body_framing("".join(raw_parts), opener=opener, closer=closer)
                if body_text:
                    # Slot 2: context-specific body synthesized while Opener plays
                    self._enqueue_chunk(body_text, eff_pitch, eff_index, on_chunk_play=on_chunk_play)
                # Slot 3: cached Closer plays at 0 ms after Body
                self._enqueue_chunk(closer, eff_pitch, eff_index, on_chunk_play=on_chunk_play)
                self.play_queue.join()

            full_roast = " ".join(p for p in (opener, body_text, closer) if p)
            if body_text:
                self._save_roast_state(memory_meta, full_roast)
            return True

        # Standard streaming mode when no pre-picked 3-slot framing was requested
        conn, resp = self._open_llm_stream(llm_url, llm_payload, timeout)
        if resp is None:
            return False

        chunk_q: queue.Queue = queue.Queue()
        raw_parts = []

        def _sse_reader():
            buf = ""
            emitted_chunks: list[str] = []
            raw_acc = ""
            try:
                for delta, finish in self._iter_sse_deltas(resp):
                    if delta:
                        if "\n" in delta:
                            delta = delta.split("\n", 1)[0]
                            raw_acc += delta
                            buf += delta
                            raw_parts.append(delta)
                            break
                        raw_acc += delta
                        buf += delta
                        raw_parts.append(delta)

                        if re.search(r"~♡[?!.]*[^\s?!.]", raw_acc):
                            break
                        finished_sents = re.findall(r"[^.!?]+[.!?]+(?=\s|$)", raw_acc)
                        if len(finished_sents) >= 2 and "~♡" not in raw_acc:
                            break

                        while True:
                            flushed, buf = zako_voice.pop_stream_chunk(buf, allow_clause_split=(len(emitted_chunks) == 0))
                            if not flushed:
                                break
                            chunk_q.put(flushed)
                            emitted_chunks.append(flushed)
                    if finish:
                        break
            except Exception as e:
                print(f"[!] Upstream LLM stream notice: {e}")
            finally:
                final_clean = self._finalize_roast_text("".join(raw_parts))
                if final_clean:
                    emitted_prefix = " ".join(emitted_chunks)
                    if emitted_prefix and final_clean.startswith(emitted_prefix):
                        tail = final_clean[len(emitted_prefix):].strip()
                    else:
                        tail = self._finalize_roast_text(buf)
                    if tail:
                        chunk_q.put(tail)
                chunk_q.put(None)
                try:
                    conn.close()
                except Exception:
                    pass

        threading.Thread(target=_sse_reader, daemon=True).start()

        started = False
        spoken_chunks: list[str] = []
        with self.lock:
            while True:
                item = chunk_q.get()
                if item is None:
                    break
                if not item.strip():
                    continue
                if not started:
                    started = True
                    if on_start:
                        try:
                            on_start()
                        except Exception:
                            pass
                spoken_chunks.append(item.strip())
                try:
                    self._enqueue_chunk(item.strip(), eff_pitch, eff_index, on_chunk_play=on_chunk_play)
                except Exception as e:
                    print(f"[!] Synthesis error on streamed roast chunk: {e}")
            self.play_queue.join()

        final_roast = self._finalize_roast_text("".join(raw_parts)) or " ".join(spoken_chunks)
        if final_roast:
            self._save_roast_state(memory_meta, final_roast)
        return started and bool(final_roast)


voice_server = None


class VoiceHTTPHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path in ("/health", "/status"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            with voice_server.cache_lock:
                cached_count = len(voice_server.chunk_cache)
            status_data = {
                "status": "ok",
                "character": "teto",
                "rvc_enabled": (voice_server.net_g is not None) if voice_server else False,
                "rvc_pitch": RVC_PITCH,
                "index_rate": INDEX_RATE,
                "rvc_method": RVC_METHOD,
                "rvc_tpad_ms": RVC_TPAD_MS,
                "kokoro_threads": KOKORO_THREADS,
                "cached_openers": cached_count,
                "tts_backend": f"kokoro-82m ({KOKORO_VOICE} @ {KOKORO_SPEED}x)",
                "engine": "fast-in-memory-onnx",
            }
            self.wfile.write(json.dumps(status_data).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def _emit_karaoke_chunk(self, chunk_text: str):
        try:
            self.wfile.write(f"\033[1;35m{chunk_text} \033[0m".encode("utf-8"))
            self.wfile.flush()
        except Exception:
            pass

    def do_POST(self):
        if self.path.startswith("/roast"):
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length).decode("utf-8", errors="replace")
            try:
                req_data = json.loads(body)
            except Exception:
                self.send_response(400)
                self.end_headers()
                return

            qs = parse_qs(urlparse(self.path).query)
            pitch_override = int(qs["pitch"][0]) if "pitch" in qs else req_data.get("pitch")
            index_override = float(qs["index_rate"][0]) if "index_rate" in qs else req_data.get("index_rate")
            llm_url = req_data.get("endpoint", "http://127.0.0.1:11434/v1/chat/completions")
            llm_payload = req_data.get("payload")
            timeout = float(req_data.get("timeout", 8.0))
            memory_meta = req_data.get("memory")
            opener = str(req_data.get("opener", "") or "").strip()
            closer = str(req_data.get("closer", "") or "").strip()

            if not isinstance(llm_payload, dict):
                self.send_response(400)
                self.end_headers()
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            def on_start():
                try:
                    self.wfile.write("\033[1;35m🐟 : \033[0m".encode("utf-8"))
                    self.wfile.flush()
                except Exception:
                    pass

            ok = voice_server.roast_stream(
                llm_url=llm_url,
                llm_payload=llm_payload,
                pitch_shift=int(pitch_override) if pitch_override is not None else None,
                index_rate=float(index_override) if index_override is not None else None,
                timeout=timeout,
                memory_meta=memory_meta,
                opener=opener,
                closer=closer,
                on_start=on_start,
                on_chunk_play=self._emit_karaoke_chunk,
            )
            if ok:
                try:
                    self.wfile.write(b"\n")
                    self.wfile.flush()
                except Exception:
                    pass
            return

        if self.path.startswith("/speak"):
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length).decode("utf-8", errors="replace")

            pitch_override = None
            index_override = None
            try:
                qs = parse_qs(urlparse(self.path).query)
                if "pitch" in qs:
                    pitch_override = int(qs["pitch"][0])
                if "index_rate" in qs:
                    index_override = float(qs["index_rate"][0])
            except Exception:
                pass

            text = body
            try:
                data = json.loads(body)
                if isinstance(data, dict):
                    if "text" in data:
                        text = data["text"]
                    if "pitch" in data:
                        pitch_override = int(data["pitch"])
                    if "index_rate" in data:
                        index_override = float(data["index_rate"])
            except Exception:
                pass

            if not text.strip():
                self.send_response(200)
                self.end_headers()
                return

            is_stream = "stream=1" in self.path

            if is_stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()

                # Emit character avatar header
                self.wfile.write("\033[1;35m🐟 : \033[0m".encode("utf-8"))
                self.wfile.flush()

                voice_server.speak_stream(text, pitch_shift=pitch_override, index_rate=index_override, on_chunk_play=self._emit_karaoke_chunk)
                try:
                    self.wfile.write(b"\n")
                    self.wfile.flush()
                except Exception:
                    pass
            else:
                threading.Thread(
                    target=voice_server.speak,
                    args=(text, pitch_override, index_override),
                    daemon=True,
                ).start()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status":"speaking"}')
        else:
            self.send_response(404)
            self.end_headers()


def main():
    global voice_server
    if "--build-cache" in sys.argv:
        pitches = (5, 7)
        for arg in sys.argv[1:]:
            if arg.startswith("--pitches="):
                try:
                    pitches = tuple(int(x.strip()) for x in arg.split("=", 1)[1].split(",") if x.strip())
                except Exception:
                    pass
        print(f"[*] Building Zako Dictionary audio cache into '{DISK_CACHE_DIR}' for pitches {pitches}...")
        srv = VoiceServer(start_worker=False, prewarm=False)
        t0 = time.time()
        built, skipped = srv.build_dictionary_cache(pitches=pitches)
        print(f"[*] Zako Dictionary cache ready in {time.time() - t0:.1f}s (synthesized={built}, already_cached={skipped})! 📖✨")
        return

    voice_server = VoiceServer()
    server = ThreadingHTTPServer((HOST, PORT), VoiceHTTPHandler)
    server.daemon_threads = True
    print(f"[*] zako-voice-daemon listening on http://{HOST}:{PORT} (Kasane Teto 🥖 RMVPE, RVC={'ON' if ENABLE_RVC else 'OFF'}, t_pad={RVC_TPAD_MS}ms) ♡")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping zako-voice-daemon...")
    except Exception as e:
        print(f"\nServer error: {e}")
    finally:
        print("[*] Server shutdown completed.")
        server.server_close()


if __name__ == "__main__":
    main()
