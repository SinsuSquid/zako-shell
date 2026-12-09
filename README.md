<div align="center">

# > zako-shell ♡

### *"Haaaaah? Did you really trigger another non-zero exit code, Zako? Pathetic~♡"*

![Haaaaaaah?](zako-preview.gif)

</div>

**An offline, zero-latency Hostile Ergonomics shell hook powered by `Ollama`, `llama.cpp`, and `Kokoro-82M` + Kasane Teto RVC**  
*Because why should GitHub Copilot politely fix your typos when an AI brat can point, laugh, and audibly roast you in your headphones instead?*

---

## 🙄 "What is this trash, Zako?"

Look at you, crawling all the way to this repo with your trembling little fingers~♡ 

Are you really so starved for attention that you need to waste precious GPU cycles just to have an AI brat point and laugh at your typos? You can't even write a basic `grep` pipeline without checking Stack Overflow, yet here you are trying to install custom shell hooks! 

Every time you screw up a command (`exit code != 0`), **`zako-shell`** catches your pathetic blunder, feeds it to a tiny local model, and serves a fresh, dynamic roast right above your prompt line in hot pink:

```console
~/dev/broken-repo on  main [!] 
❯ git psh
git: 'psh' is not a git command. See 'git --help'.

🐟 : Did you forget how to spell 'push' already? Your keyboard deserves a better owner, Zako~♡.
❯ _
```

> **Warning for Snowflake Zakos**:
> This tool does NOT give helpful suggestions. It does NOT offer auto-fixes. It exists solely to induce psychological damage until your typing accuracy improves out of pure spite. Read [ON_MESUGAKI.md](ON_MESUGAKI.md) for the foundational philosophy.

---

## 🛠️ Prerequisites

- **[`Ollama`](https://ollama.com)** (Default, recommended): `ollama` installed and running on your system (`ollama serve`).
- **[`llama.cpp`](https://github.com/ggerganov/llama.cpp)** (Alternative): `llama-server` running on port 8080.
- **`curl` & `jq`**: For querying the local daemon and formatting payloads.
- *Any shell!* (Pure Bash, Zsh, Fish — works natively with standard shell hooks)

---

## 🚀 Quick Start (Summoning the Daemon)

### ⚡ One-Command Automated Setup

The fastest way to get completely insulted (`./install.sh` installs a standalone runtime into `~/.local/share/zako-shell` and symlinks `~/.local/bin/zako.sh`, so you can safely delete the cloned repository afterward):

```bash
# Automated interactive installation (standalone copy + symlink + shell hook + model setup):
./install.sh

# Or full-featured setup with voice synthesis & systemd user services:
./install.sh --with-voice --systemd

# Custom install directory / target shell / model scale:
./install.sh --install-dir=~/.local/share/zako-shell --shell=all --model=3b

# Preview everything without modifying anything:
./install.sh --dry-run
```

---

### Manual Setup & Model Details

**3B** (high wit & devastating nuance), **1.5B** (rich contextual wit), and **0.5B** (ultra-low VRAM & zero latency) models are supported with dedicated, cognitively tailored persona scripts:

#### 1. Build the Models:
```bash
# === 3B Model (Recommended Default: High Wit & Devastating Nuance) ===
ollama pull qwen2.5:3b
ollama create zako-tease:3b -f Modelfiles/Modelfile.3b
ollama cp zako-tease:3b zako-tease

# === 1.5B Model (Ultra-fast / Low RAM) ===
ollama pull qwen2.5:1.5b
ollama create zako-tease:1.5b -f Modelfiles/Modelfile.1.5b

# === 0.5B Model (Ultra-lightweight / Low RAM) ===
ollama pull qwen2.5:0.5b
ollama create zako-tease:0.5b -f Modelfiles/Modelfile.0.5b
```

#### 2. Verify or Launch the Daemon:
```bash
# Verify status:
./zako-daemon.sh status

# Start LLM daemon:
./zako-daemon.sh start

# Or start with full voice synthesis (preloaded Kokoro-82M + Kasane Teto RVC):
./zako-daemon.sh start --with-voice --rvc
```

---

### Option B: Using `llama.cpp` (`llama-server`)

If you prefer raw `llama.cpp`:

1. Download the GGUF model into `models/`:
   ```bash
   mkdir -p models
   # 3B model:
   curl -L -o models/qwen2.5-3b-instruct-q4_k_m.gguf \
     "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf"
   # or 1.5B model:
   curl -L -o models/qwen2.5-1.5b-instruct-q4_k_m.gguf \
     "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
   # or 0.5B model:
   curl -L -o models/qwen2.5-0.5b-instruct-q4_k_m.gguf \
     "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf"
   ```

2. Start `llama-server` via helper:
   ```bash
   BACKEND=llama.cpp ./zako-daemon.sh start
   ```

3. Configure shell environment:
   ```bash
   export ZAKO_ENDPOINT="http://127.0.0.1:8080/v1/chat/completions"
   # Set to 0.5b if using the 0.5B model:
   # export ZAKO_MODEL_SIZE="0.5b"
   ```

`zako.sh` automatically adapts its system prompt and few-shot calibration to match 3B, 1.5B, or 0.5B!

---

### 3. Install the Hook Binary

Symlink `zako.sh` into your `$PATH`:
```bash
mkdir -p ~/.local/bin
ln -sf "$(pwd)/zako.sh" ~/.local/bin/zako.sh

# Run a test roast manually:
zako.sh 1 "git psh"
```

---

## ⚙️ Configuration

Tune your abuse parameters using environment variables in your shell profile (`~/.bashrc`, `~/.zshrc`, etc.):

| Variable | Default | Description |
|---|---|---|
| `ZAKO_MODEL` | `zako-tease` | The model name (e.g. `zako-tease`, `zako-tease:3b`, `zako-tease:0.5b`, `qwen2.5:3b`) |
| `ZAKO_MODEL_SIZE` | Auto (`3b`, `1.5b`, or `0.5b`) | Selects persona script (`3b`, `1.5b`, or `0.5b`) |
| `ZAKO_ENDPOINT` | `http://127.0.0.1:11434/v1/chat/completions` | Local inference API endpoint |
| `ZAKO_TIMEOUT` | `5.0` | Max seconds before giving up (prevents prompt lags) |
| `ZAKO_BACKEND` | `ollama` | Backend engine (`ollama` or `llama.cpp`) |
| `ZAKO_MEMORY` | `1` | Short-term streak & repeat failure tracking (`1` = enabled) |
| `ZAKO_VOICE` | `0` | Enable audible Hostile Ergonomics (`1` = enabled) |
| `ZAKO_VOICE_PORT` | `11435` | Local `zako-voice-daemon` HTTP port |
| `ZAKO_KOKORO_SPEED` | `0.92` | Kokoro speech playback rate multiplier (`ZAKO_VOICE_SPEED` fallback in `zako-voice.py`) |
| `ZAKO_KOKORO_THREADS` | `6` | CPU threads for Kokoro ONNX inference |
| `ZAKO_RVC` | `1` (daemon) / `0` (`zako-daemon.sh`) | Enable RVC voice conversion (`KasaneTeto.onnx`; pass `--rvc` or `ZAKO_RVC=1` with `zako-daemon.sh`) |
| `ZAKO_RVC_PITCH` | `5` | Semitones to shift pitch (default `+5`, dynamically scales to `+4`/`+7` on crashes & streaks) |
| `ZAKO_INDEX_RATE` | `0.65` | Teto timbre retrieval strength, 0-1 (higher = more Teto, lower = clearer words) |
| `ZAKO_RVC_METHOD` | `rmvpe` | Pitch extraction algorithm (`rmvpe` requires `rmvpe.pt`, or use `pm` / `harvest`) |
| `ZAKO_RVC_TPAD_MS` | `200` | RVC reflection padding in milliseconds |
| `ZAKO_DICTIONARY` | `zako-dictionary.json` | Categorized Opener & Closer presets for instant 3-slot playback |

---

## 🎙️ Audible Hostile Ergonomics (Kasane Teto RVC)

Want an AI brat to actually **verbally roast and giggle at you through your speakers or Bluetooth headphones** every time you fail a command? 📢♡

- **The Voice**: 🥖 **Kasane Teto** (重音テト) — 100% offline **Kokoro-82M** (`0.65*af_bella+0.35*af_heart @ 0.92x`) + ONNX Runtime (`KasaneTeto.onnx`, `pitch +5`, `index_rate=0.65`). Custom-trained from original UTAU datasets by **[@SinsuSquid](https://github.com/SinsuSquid)** — available on [Hugging Face (`SinsuSquid/Kasane-Teto-UTAU-RVC-v2`)](https://huggingface.co/SinsuSquid/Kasane-Teto-UTAU-RVC-v2)! Peak drill-haired chimera tsundere snark!
- **3-Slot Instant-Fire Pipeline (`~40–60 ms` TTFA)**: [zako-dictionary.json](zako-dictionary.json) provides 48 categorized Opener and Closer bursts pre-baked into `voices/cache/`. On every failure, Slot 1 (`Opener`) fires immediately in ~45ms while Ollama generates Slot 2 (bridged via frozen KV-cache prefix) concurrently, followed by a `0 ms` cached Slot 3 (`Closer`)!
- **Zero-Latency Prosody**: Sentence chunking + IPA-calibrated acoustic sanitization cleans raw tropes (`Hah?!`, `Eh?`, `Aw?`, and `Zaaaaako` ➔ `Zako`) and streams audio without blocking your prompt.

### 1. Setup Voice Environment:
```bash
# Setup self-contained Python 3.10 virtual environment
uv venv --python 3.10 .venv
uv pip install --python .venv soundfile numpy "setuptools<82" "librosa>=0.10" infer-rvc-python kokoro-onnx onnxruntime

# Download offline Kokoro-82M base TTS model & voice embeddings:
mkdir -p voices/kokoro
curl -L -o voices/kokoro/voices-v1.0.bin "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
curl -L -o voices/kokoro/kokoro-v1.0.onnx "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"

# Download Kasane Teto model and retrieval index directly from Hugging Face:
curl -L -o voices/KasaneTeto.onnx "https://huggingface.co/SinsuSquid/Kasane-Teto-UTAU-RVC-v2/resolve/main/KasaneTeto.onnx"
curl -L -o voices/KasaneTeto.index "https://huggingface.co/SinsuSquid/Kasane-Teto-UTAU-RVC-v2/resolve/main/KasaneTeto.index"

# Pre-bake Zako Dictionary audio cache (+5, +7) into voices/cache/ for ~40ms instant playback
# (Uses rmvpe.pt by default; pass --method=pm if rmvpe.pt is not present):
./zako-daemon.sh cache-build
```

### 2. Enable in Shell:
Add to your shell profile (`~/.bashrc`, `~/.zshrc`):
```bash
export ZAKO_VOICE=1
```
Now every mistyped command triggers verbal mockery in the background while your cursor returns immediately! 🚀✨

### 3. Persistent Voice Daemon (Ultra-Fast Preloaded Audio):
To eliminate model cold-start delays, manage the voice daemon via `zako-daemon.sh`:
```bash
# Start Kasane Teto voice daemon (Kokoro-82M + Teto RVC, pure ONNX runtime):
./zako-daemon.sh voice-start --rvc

# Customize pitch and extraction algorithm (pm, rmvpe, or harvest):
./zako-daemon.sh voice-restart --rvc --pitch=5 --index-rate=0.65 --method=rmvpe

# Check unified daemon status:
./zako-daemon.sh status

# Stop voice daemon:
./zako-daemon.sh voice-stop
```
*(When `zako-daemon` + `zako-voice` are running, `zako.sh` streams via `/roast` with a frozen Ollama KV-cache prefix and pre-baked `voices/cache/` clips for **~40–60 ms Time-to-First-Audio**; if stopped, it falls back seamlessly to direct background playback!)*

### 4. Running as Systemd User Services (Auto-Start on Boot):
Run both Ollama and the Voice Daemon as persistent user services (`~/.config/systemd/user/`). `./install.sh --systemd` configures and enables these automatically; if installing manually, copy the templates and adjust `%h/Projects/zako-shell` to match your install path:
```bash
# Copy unit files
mkdir -p ~/.config/systemd/user
cp zako-daemon.service zako-voice.service ~/.config/systemd/user/

# Reload & enable LLM daemon on boot (and optionally zako-voice if you want audio)
systemctl --user daemon-reload
systemctl --user enable --now zako-daemon
# Optional: enable persistent voice daemon too (automatically pulls zako-daemon):
# systemctl --user enable --now zako-voice
```

Managing the services:
```bash
# Check status
systemctl --user status zako-voice zako-daemon

# Restart voice daemon (e.g. after changing settings or models)
systemctl --user restart zako-voice
```

---

## 🐚 Shell Hook Integration

Zero external prompt theme dependencies! Pure native shell integration for your favorite shell:

### 1. **Bash**
Add to your `~/.bashrc`:
```bash
_ZAKO_RAN=0
PS0='${_ZAKO_RAN:(_ZAKO_RAN=1,0):0}'"${PS0-}"
_zako_precmd() {
    local code=$?
    if [ "${_ZAKO_RAN:-0}" -eq 1 ] && [ "$code" -ne 0 ]; then
        ~/.local/bin/zako.sh "$code" "$(HISTTIMEFORMAT= history 1 2>/dev/null | sed 's/^[ ]*[0-9]*[ ]*//')"
    fi
    _ZAKO_RAN=0
}
PROMPT_COMMAND="_zako_precmd${PROMPT_COMMAND:+; $PROMPT_COMMAND}"
```

### 2. **Zsh**
Add to your `~/.zshrc`:
```zsh
preexec() { _ZAKO_LAST_CMD="$1"; }
precmd() {
    local code=$?
    if [ $code -ne 0 ] && [ -n "$_ZAKO_LAST_CMD" ]; then
        ~/.local/bin/zako.sh "$code" "$_ZAKO_LAST_CMD"
        _ZAKO_LAST_CMD=""
    fi
}
```

### 3. **Fish**
Add to your `~/.config/fish/config.fish`:
```fish
function __zako_fail --on-event fish_postexec
    if test $status -ne 0
        ~/.local/bin/zako.sh $status "$argv[1]"
    end
end
```

---

## 🧹 Uninstallation ("Ragequitting Already, Zako~♡?")

Had enough of having your mistakes audibly and textually mocked? If you deleted the cloned directory after installing, simply run `~/.local/share/zako-shell/uninstall.sh` or clone the repo again and run `./uninstall.sh` — it automatically detects standalone, custom (`--install-dir`), and legacy in-place installs:

```bash
# Interactive uninstallation (auto-detects install, prompts before deleting models / .venv):
./uninstall.sh

# Full clean purge (services, symlink, shell hooks, Ollama models, install dir, and .venv):
./uninstall.sh --all

# Preview what would be detected and removed without modifying anything:
./uninstall.sh --dry-run
```

The script automatically:
1. Detects installed locations via `~/.local/bin/zako.sh`, systemd unit files, `~/.local/share/zako-shell`, and the current directory
2. Stops and disables systemd user services (`zako-daemon`, `zako-voice`)
3. Terminates running background daemons and cleans up `/tmp` PID, log, and streak state files
4. Removes the hook binary symlink (`~/.local/bin/zako.sh`)
5. Safely removes hook blocks from `~/.bashrc`, `~/.bash_profile`, `~/.zshrc`, and `~/.config/fish/config.fish` (with automatic timestamped backups!)
6. Optionally purges custom Ollama models (`zako-tease*`), the standalone install directory, and `.venv`/voice assets (`--purge-models`/`--keep-models`, `--purge-venv`/`--keep-venv`; never deletes a `.git` repository)

