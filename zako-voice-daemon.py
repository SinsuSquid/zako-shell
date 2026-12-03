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
import tempfile
import subprocess
import threading
import json
from http.server import HTTPServer, BaseHTTPRequestHandler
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

# RVC Parameters (Default: +5 pitch, rmvpe method)
RVC_PITCH = int(os.environ.get("ZAKO_RVC_PITCH", "5"))
RVC_METHOD = os.environ.get("ZAKO_RVC_METHOD", "rmvpe")
INDEX_RATE = float(os.environ.get("ZAKO_INDEX_RATE", "0.65"))
CPU_THREADS = int(os.environ.get("ZAKO_CPU_THREADS", "6"))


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
    def __init__(self):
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
        self.play_queue = queue.Queue()
        self.player_thread = threading.Thread(target=self._playback_worker, daemon=True)
        self.player_thread.start()
        self._init_engine()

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

        # Preload offline Kokoro-82M base TTS
        if os.path.isfile(KOKORO_MODEL_PATH) and os.path.isfile(KOKORO_VOICES_PATH):
            try:
                from kokoro_onnx import Kokoro
                t_k = time.time()
                self.kokoro = Kokoro(KOKORO_MODEL_PATH, KOKORO_VOICES_PATH)
                self.kokoro_voice = zako_voice.resolve_kokoro_voice(KOKORO_VOICE, KOKORO_VOICES_PATH)
                print(f"  ✓ Kokoro-82M preloaded in {time.time() - t_k:.2f}s ({KOKORO_VOICE} @ {KOKORO_SPEED}x)")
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

                display_chunk = chunk.strip()
                # Clean phonetic text strictly for Kokoro/espeak-ng audio engine
                speech_chunk = zako_voice.clean_text_for_speech(chunk, backend="kokoro")

                try:
                    audio_16k = self._synthesize_kokoro(speech_chunk)
                    if audio_16k is None or len(audio_16k) == 0:
                        continue

                    # Hook callback with original 'display_chunk' so terminal prints 'Zako'
                    cb = (lambda d=display_chunk: on_chunk_play(d)) if on_chunk_play else None

                    if self.net_g:
                        teto_samples = self._fast_convert(audio_16k, pitch_shift=eff_pitch, index_rate=eff_index)
                        self.play_queue.put((teto_samples, 40000, cb))
                    else:
                        self.play_queue.put((audio_16k, 16000, cb))

                except Exception as e:
                    print(f"[!] Synthesis error on chunk: {e}")

            # Wait for all audio in the conveyor belt to finish playing
            self.play_queue.join()


voice_server = None


class VoiceHTTPHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path in ("/health", "/status"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            status_data = {
                "status": "ok",
                "character": "teto",
                "rvc_enabled": (voice_server.net_g is not None) if voice_server else False,
                "rvc_pitch": RVC_PITCH,
                "index_rate": INDEX_RATE,
                "rvc_method": RVC_METHOD,
                "tts_backend": f"kokoro-82m ({KOKORO_VOICE} @ {KOKORO_SPEED}x)",
                "engine": "fast-in-memory-onnx",
            }
            self.wfile.write(json.dumps(status_data).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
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

                def on_chunk_play(chunk_text):
                    try:
                        self.wfile.write(f"\033[1;35m{chunk_text} \033[0m".encode("utf-8"))
                        self.wfile.flush()
                    except Exception:
                        pass

                voice_server.speak_stream(text, pitch_shift=pitch_override, index_rate=index_override, on_chunk_play=on_chunk_play)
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
    voice_server = VoiceServer()
    server = HTTPServer((HOST, PORT), VoiceHTTPHandler)
    print(f"[*] zako-voice-daemon listening on http://{HOST}:{PORT} (Kasane Teto 🥖 RMVPE, RVC={'ON' if ENABLE_RVC else 'OFF'}) ♡")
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
