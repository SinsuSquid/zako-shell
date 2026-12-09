#!/usr/bin/env bash
# ==============================================================================
# zako-shell ♡ - The Hostile Ergonomics Terminal Hook
# Automated Installation Script
# "Haaaaah? Finally crawling back to install me, Zako~♡?"
# ==============================================================================

set -euo pipefail

# Resolve canonical script directory even if invoked through symlink
SOURCE="${BASH_SOURCE[0]}"
while [ -h "$SOURCE" ]; do
    DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
    SOURCE="$(readlink "$SOURCE")"
    [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
SCRIPT_DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"

# ANSI styling
BOLD="\033[1m"
GREEN="\033[1;32m"
YELLOW="\033[1;33m"
CYAN="\033[1;36m"
MAGENTA="\033[1;35m"
RED="\033[1;31m"
RESET="\033[0m"

# Default configuration
NON_INTERACTIVE=0
DRY_RUN=0
TARGET_SHELL="auto"
MODEL_CHOICE="3b"
SETUP_MODEL=1
SETUP_VOICE=0
SETUP_SYSTEMD=0
INSTALL_DIR="${ZAKO_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/zako-shell}"

normalize_path() {
    local p="$1"
    if [[ "$p" == "~" ]]; then
        p="$HOME"
    elif [[ "$p" == "~/"* ]]; then
        p="$HOME/${p#~/}"
    fi
    if [[ "$p" != /* ]]; then
        p="$(pwd)/$p"
    fi
    printf '%s\n' "${p%/}"
}

usage() {
    echo -e "${BOLD}zako-shell ♡ Automated Installation Script${RESET}

${BOLD}Usage:${RESET}
  $0 [options]

${BOLD}Options:${RESET}
  -y, --yes, --force        Non-interactive mode (use defaults without confirmation prompts)
  --install-dir=<path>, --prefix=<path>
                            Standalone install directory (default: ~/.local/share/zako-shell)
  --shell=<bash|zsh|fish|all>
                            Target shell for hook injection (default: auto-detect from \$SHELL)
  --model=<3b|1.5b|0.5b|none>
                            Ollama model persona to pull and build (default: 3b)
  --no-model                Skip pulling and building Ollama models
  --with-voice              Set up Python voice environment (.venv) for Kokoro-82M + RVC
  --systemd                 Install and enable systemd user services for auto-start
  --dry-run                 Show actions that would be performed without modifying anything
  -h, --help                Show this help message
"
    exit 0
}

# Parse CLI arguments
while [ $# -gt 0 ]; do
    case "$1" in
        -y|--yes|--force)
            NON_INTERACTIVE=1
            ;;
        --dry-run)
            DRY_RUN=1
            ;;
        --install-dir=*|--prefix=*)
            INSTALL_DIR="${1#*=}"
            ;;
        --install-dir|--prefix)
            shift
            if [ $# -eq 0 ]; then
                echo -e "${RED}Missing value for install directory option.${RESET}" >&2
                exit 1
            fi
            INSTALL_DIR="$1"
            ;;
        --shell=*)
            TARGET_SHELL="${1#*=}"
            ;;
        --shell)
            shift
            TARGET_SHELL="$1"
            ;;
        --model=*)
            MODEL_CHOICE="${1#*=}"
            ;;
        --model)
            shift
            MODEL_CHOICE="$1"
            ;;
        --no-model)
            SETUP_MODEL=0
            ;;
        --with-voice)
            SETUP_VOICE=1
            ;;
        --systemd)
            SETUP_SYSTEMD=1
            ;;
        -h|--help)
            usage
            ;;
        *)
            echo -e "${RED}Unknown option: $1${RESET}" >&2
            echo "Run '$0 --help' for usage." >&2
            exit 1
            ;;
    esac
    shift
done

INSTALL_DIR="$(normalize_path "$INSTALL_DIR")"

cat << "EOF"
  ┌─────────────────────────────────────────────────────────────┐
  │                    > zako-shell ♡                           │
  │     "Haaaaah? Finally crawling back to install me, Zako~♡?" │
  └─────────────────────────────────────────────────────────────┘
EOF
echo ""

if [ "$DRY_RUN" -eq 1 ]; then
    echo -e "${YELLOW}${BOLD}[DRY RUN MODE]${RESET} Simulation only — no files or settings will be modified."
    echo ""
fi

# Logging helpers
log_step() {
    echo -e "${CYAN}${BOLD}[STEP $1]${RESET} $2"
}

log_ok() {
    echo -e "  ${GREEN}✔${RESET} $1"
}

log_warn() {
    echo -e "  ${YELLOW}⚠${RESET} $1"
}

log_info() {
    echo -e "  ${MAGENTA}•${RESET} $1"
}

# ==============================================================================
# STEP 1: Prerequisite Checks
# ==============================================================================
log_step "1/5" "Checking prerequisites..."

# Check jq and curl
missing_deps=()
for dep in curl jq; do
    if command -v "$dep" >/dev/null 2>&1; then
        log_ok "Found '$dep'"
    else
        missing_deps+=("$dep")
    fi
done

if [ ${#missing_deps[@]} -gt 0 ]; then
    log_warn "Missing required utility: ${missing_deps[*]}"
    echo "  -> Please install using your package manager (e.g. 'sudo apt install curl jq' or 'brew install curl jq')."
fi

# Check Ollama
OLLAMA_BIN="$(command -v ollama 2>/dev/null || echo "$HOME/.local/bin/ollama")"
if [ -x "$OLLAMA_BIN" ]; then
    log_ok "Found Ollama: $OLLAMA_BIN"
else
    log_info "Ollama binary not found in standard PATH (optional if using remote/llama.cpp backend)."
fi

# Ensure script permissions
if [ -f "$SCRIPT_DIR/zako.sh" ] && [ ! -x "$SCRIPT_DIR/zako.sh" ]; then
    if [ "$DRY_RUN" -eq 0 ]; then
        chmod +x "$SCRIPT_DIR/zako.sh"
    fi
fi
if [ -f "$SCRIPT_DIR/zako-daemon.sh" ] && [ ! -x "$SCRIPT_DIR/zako-daemon.sh" ]; then
    if [ "$DRY_RUN" -eq 0 ]; then
        chmod +x "$SCRIPT_DIR/zako-daemon.sh"
    fi
fi

# ==============================================================================
# STEP 2: Install Standalone Runtime & Hook Symlink (~/.local/bin/zako.sh)
# ==============================================================================
echo ""
log_step "2/5" "Installing standalone runtime into $INSTALL_DIR and setting up symlink..."

BIN_DIR="$HOME/.local/bin"
TARGET_LINK="$BIN_DIR/zako.sh"

relocate_copied_venv() {
    local old_venv="$1"
    local new_venv="$2"
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$old_venv" "$new_venv" << 'PYEOF'
import os, sys

old_venv, new_venv = sys.argv[1], sys.argv[2]
candidates = []
pyvenv_cfg = os.path.join(new_venv, "pyvenv.cfg")
if os.path.isfile(pyvenv_cfg):
    candidates.append(pyvenv_cfg)
bin_dir = os.path.join(new_venv, "bin")
if os.path.isdir(bin_dir):
    for name in os.listdir(bin_dir):
        p = os.path.join(bin_dir, name)
        if os.path.isfile(p) and not os.path.islink(p):
            candidates.append(p)

for path in candidates:
    try:
        with open(path, "rb") as f:
            raw = f.read()
        if b"\x00" in raw:
            continue
        text = raw.decode("utf-8", errors="ignore")
        if old_venv in text:
            updated = text.replace(old_venv, new_venv)
            with open(path, "w", encoding="utf-8") as f:
                f.write(updated)
    except OSError:
        pass
PYEOF
    fi
}

if [ "$DRY_RUN" -eq 1 ]; then
    if [ "$SCRIPT_DIR" != "$INSTALL_DIR" ]; then
        log_info "[Dry-Run] Would install runtime scripts, Modelfiles, and assets into $INSTALL_DIR"
        if [ -d "$SCRIPT_DIR/.venv" ] && [ ! -d "$INSTALL_DIR/.venv" ] && [ "$SETUP_VOICE" -eq 0 ]; then
            log_info "[Dry-Run] Would migrate existing .venv to $INSTALL_DIR/.venv"
        fi
    else
        log_info "[Dry-Run] Running directly from install directory $INSTALL_DIR"
    fi
    log_info "[Dry-Run] Would create directory $BIN_DIR"
    log_info "[Dry-Run] Would symlink $INSTALL_DIR/zako.sh -> $TARGET_LINK"
else
    mkdir -p "$INSTALL_DIR"
    CANON_INSTALL_DIR="$(cd -P "$INSTALL_DIR" && pwd)"

    if [ "$SCRIPT_DIR" != "$CANON_INSTALL_DIR" ]; then
        CORE_EXECS=(zako.sh zako-daemon.sh zako-voice-daemon.py zako-voice.py uninstall.sh)
        CORE_DATA=(zako-dictionary.json zako-daemon.service zako-voice.service)

        for f in "${CORE_EXECS[@]}"; do
            if [ -f "$SCRIPT_DIR/$f" ]; then
                cp -f "$SCRIPT_DIR/$f" "$INSTALL_DIR/$f"
                chmod +x "$INSTALL_DIR/$f"
            fi
        done

        for f in "${CORE_DATA[@]}"; do
            if [ -f "$SCRIPT_DIR/$f" ]; then
                cp -f "$SCRIPT_DIR/$f" "$INSTALL_DIR/$f"
            fi
        done

        if [ -d "$SCRIPT_DIR/Modelfiles" ]; then
            mkdir -p "$INSTALL_DIR/Modelfiles"
            cp -a "$SCRIPT_DIR/Modelfiles/." "$INSTALL_DIR/Modelfiles/"
        fi

        if [ -f "$SCRIPT_DIR/rmvpe.pt" ]; then
            cp -u "$SCRIPT_DIR/rmvpe.pt" "$INSTALL_DIR/rmvpe.pt" 2>/dev/null || cp -f "$SCRIPT_DIR/rmvpe.pt" "$INSTALL_DIR/rmvpe.pt"
        fi

        if [ -d "$SCRIPT_DIR/voices" ]; then
            mkdir -p "$INSTALL_DIR/voices"
            cp -au "$SCRIPT_DIR/voices/." "$INSTALL_DIR/voices/" 2>/dev/null || cp -a "$SCRIPT_DIR/voices/." "$INSTALL_DIR/voices/"
        fi

        if [ -d "$SCRIPT_DIR/models" ]; then
            mkdir -p "$INSTALL_DIR/models"
            cp -au "$SCRIPT_DIR/models/." "$INSTALL_DIR/models/" 2>/dev/null || cp -a "$SCRIPT_DIR/models/." "$INSTALL_DIR/models/"
        fi

        if [ -d "$SCRIPT_DIR/.venv" ] && [ ! -d "$INSTALL_DIR/.venv" ] && [ "$SETUP_VOICE" -eq 0 ]; then
            log_info "Migrating existing .venv into $INSTALL_DIR/.venv..."
            cp -a "$SCRIPT_DIR/.venv" "$INSTALL_DIR/.venv"
            relocate_copied_venv "$SCRIPT_DIR/.venv" "$INSTALL_DIR/.venv"
            log_ok "Migrated .venv to $INSTALL_DIR/.venv"
        fi

        cat > "$INSTALL_DIR/.zako-install-meta" << META_EOF
INSTALL_DIR=$CANON_INSTALL_DIR
SOURCE_DIR=$SCRIPT_DIR
INSTALLED_AT=$(date -Iseconds)
META_EOF
        log_ok "Installed standalone runtime into $INSTALL_DIR"
    else
        cat > "$INSTALL_DIR/.zako-install-meta" << META_EOF
INSTALL_DIR=$CANON_INSTALL_DIR
SOURCE_DIR=$SCRIPT_DIR
INSTALLED_AT=$(date -Iseconds)
META_EOF
        log_ok "Using existing directory $INSTALL_DIR"
    fi

    mkdir -p "$BIN_DIR"
    ln -sf "$INSTALL_DIR/zako.sh" "$TARGET_LINK"
    log_ok "Symlinked $INSTALL_DIR/zako.sh -> $TARGET_LINK"
fi

# Check if ~/.local/bin is in PATH
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    log_warn "$BIN_DIR is not currently in your \$PATH!"
    echo "  -> Make sure to add 'export PATH=\"\$HOME/.local/bin:\$PATH\"' to your shell profile."
fi

# ==============================================================================
# STEP 3: Shell Hook Integration
# ==============================================================================
echo ""
log_step "3/5" "Configuring shell hooks..."

# Detect shell
detected_shell="bash"
user_shell="$(basename "${SHELL:-bash}")"
if [[ "$user_shell" =~ (zsh|fish|bash) ]]; then
    detected_shell="$user_shell"
fi

chosen_shell="$TARGET_SHELL"
if [ "$chosen_shell" = "auto" ]; then
    chosen_shell="$detected_shell"
fi

install_bash_hook() {
    local rc_file="$1"
    if [ ! -f "$rc_file" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            log_info "[Dry-Run] Would create $rc_file"
        else
            touch "$rc_file"
        fi
    fi

    if grep -qE "zako\.sh|_zako_precmd|zako_hook|# >>> zako-shell >>>" "$rc_file" 2>/dev/null; then
        log_ok "Bash hook already present in $rc_file (skipping)."
        return 0
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
        log_info "[Dry-Run] Would append Bash hook block to $rc_file"
    else
        # Backup before appending
        local timestamp
        timestamp="$(date +%Y%m%d_%H%M%S)"
        cp "$rc_file" "$rc_file.bak.$timestamp" 2>/dev/null || true

        cat >> "$rc_file" << 'HOOK_EOF'

# >>> zako-shell >>>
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
# <<< zako-shell <<<
HOOK_EOF
        log_ok "Injected Bash hook into $rc_file (backup saved: $(basename "$rc_file.bak.$timestamp"))"
    fi
}

install_zsh_hook() {
    local rc_file="$1"
    if [ ! -f "$rc_file" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            log_info "[Dry-Run] Would create $rc_file"
        else
            touch "$rc_file"
        fi
    fi

    if grep -qE "zako\.sh|_ZAKO_LAST_CMD|# >>> zako-shell >>>" "$rc_file" 2>/dev/null; then
        log_ok "Zsh hook already present in $rc_file (skipping)."
        return 0
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
        log_info "[Dry-Run] Would append Zsh hook block to $rc_file"
    else
        local timestamp
        timestamp="$(date +%Y%m%d_%H%M%S)"
        cp "$rc_file" "$rc_file.bak.$timestamp" 2>/dev/null || true

        cat >> "$rc_file" << 'HOOK_EOF'

# >>> zako-shell >>>
preexec() { _ZAKO_LAST_CMD="$1"; }
precmd() {
    local code=$?
    if [ $code -ne 0 ] && [ -n "$_ZAKO_LAST_CMD" ]; then
        ~/.local/bin/zako.sh "$code" "$_ZAKO_LAST_CMD"
        _ZAKO_LAST_CMD=""
    fi
}
# <<< zako-shell <<<
HOOK_EOF
        log_ok "Injected Zsh hook into $rc_file (backup saved: $(basename "$rc_file.bak.$timestamp"))"
    fi
}

install_fish_hook() {
    local rc_file="$1"
    local config_dir
    config_dir="$(dirname "$rc_file")"

    if [ ! -f "$rc_file" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            log_info "[Dry-Run] Would create directory $config_dir and $rc_file"
        else
            mkdir -p "$config_dir"
            touch "$rc_file"
        fi
    fi

    if grep -qE "zako\.sh|__zako_fail|# >>> zako-shell >>>" "$rc_file" 2>/dev/null; then
        log_ok "Fish hook already present in $rc_file (skipping)."
        return 0
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
        log_info "[Dry-Run] Would append Fish hook block to $rc_file"
    else
        local timestamp
        timestamp="$(date +%Y%m%d_%H%M%S)"
        cp "$rc_file" "$rc_file.bak.$timestamp" 2>/dev/null || true

        cat >> "$rc_file" << 'HOOK_EOF'

# >>> zako-shell >>>
function __zako_fail --on-event fish_postexec
    if test $status -ne 0
        ~/.local/bin/zako.sh $status "$argv[1]"
    end
end
# <<< zako-shell <<<
HOOK_EOF
        log_ok "Injected Fish hook into $rc_file (backup saved: $(basename "$rc_file.bak.$timestamp"))"
    fi
}

case "$chosen_shell" in
    bash)
        install_bash_hook "$HOME/.bashrc"
        ;;
    zsh)
        install_zsh_hook "$HOME/.zshrc"
        ;;
    fish)
        install_fish_hook "${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
        ;;
    all)
        install_bash_hook "$HOME/.bashrc"
        install_zsh_hook "$HOME/.zshrc"
        install_fish_hook "${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
        ;;
    *)
        log_warn "Unrecognized shell '$chosen_shell', defaulting to Bash hook in ~/.bashrc."
        install_bash_hook "$HOME/.bashrc"
        ;;
esac

# ==============================================================================
# STEP 4: Ollama Model Setup
# ==============================================================================
echo ""
log_step "4/5" "Setting up persona model..."

if [ "$MODEL_CHOICE" = "none" ] || [ "$SETUP_MODEL" -eq 0 ]; then
    log_info "Skipping model setup as requested."
else
    if [ -x "$OLLAMA_BIN" ]; then
        if [ "$NON_INTERACTIVE" -eq 0 ] && [ "$DRY_RUN" -eq 0 ]; then
            echo -e "  Select your preferred Mesugaki model scale:"
            echo -e "    1) ${BOLD}3b${RESET}   (Recommended default: high wit & devastating nuance)"
            echo -e "    2) ${BOLD}1.5b${RESET} (Ultra-fast / low RAM)"
            echo -e "    3) ${BOLD}0.5b${RESET} (Ultra-lightweight / low RAM)"
            echo -e "    4) Skip model build"
            read -rp "  Enter choice [1-4] (default: 1): " mc
            case "$mc" in
                2|1.5b|1.5B) MODEL_CHOICE="1.5b" ;;
                3|0.5b|0.5B) MODEL_CHOICE="0.5b" ;;
                4|skip|none) MODEL_CHOICE="none" ;;
                *) MODEL_CHOICE="3b" ;;
            esac
        fi

        if [ "$MODEL_CHOICE" != "none" ]; then
            # Check if Ollama daemon is currently responsive
            ollama_running=0
            if curl -s --max-time 1 "http://127.0.0.1:11434/" 2>/dev/null | grep -q "Ollama is running"; then
                ollama_running=1
            fi

            target_base="qwen2.5:$MODEL_CHOICE"
            target_model="zako-tease"
            modelfile_rel="Modelfiles/Modelfile.1.5b"
            if [ "$MODEL_CHOICE" = "3b" ]; then
                target_model="zako-tease:3b"
                modelfile_rel="Modelfiles/Modelfile.3b"
            elif [ "$MODEL_CHOICE" = "0.5b" ]; then
                target_model="zako-tease:0.5b"
                modelfile_rel="Modelfiles/Modelfile.0.5b"
            fi
            modelfile="$INSTALL_DIR/$modelfile_rel"
            if [ ! -f "$modelfile" ]; then
                modelfile="$SCRIPT_DIR/$modelfile_rel"
            fi

            if [ "$DRY_RUN" -eq 1 ]; then
                log_info "[Dry-Run] Would run: '$OLLAMA_BIN pull $target_base'"
                log_info "[Dry-Run] Would run: '$OLLAMA_BIN create $target_model -f $modelfile'"
            else
                if [ "$ollama_running" -eq 0 ]; then
                    log_warn "Ollama daemon is not currently running on port 11434."
                    echo "  -> Start it with '$OLLAMA_BIN serve' or './zako-daemon.sh start'."
                    echo "  -> Then run: 'ollama pull $target_base && ollama create $target_model -f $modelfile'"
                else
                    log_info "Pulling base model '$target_base'..."
                    "$OLLAMA_BIN" pull "$target_base"
                    log_info "Creating personalized '$target_model' model..."
                    "$OLLAMA_BIN" create "$target_model" -f "$modelfile"
                    if [ "$target_model" != "zako-tease" ]; then
                        "$OLLAMA_BIN" cp "$target_model" zako-tease 2>/dev/null || true
                    fi
                    log_ok "Model '$target_model' successfully built and ready ♡"
                fi
            fi
        fi
    else
        log_info "Ollama not installed. Skipping model build (run with BACKEND=llama.cpp or install Ollama)."
    fi
fi

# ==============================================================================
# STEP 5: Voice Setup & Systemd Services (Optional)
# ==============================================================================
echo ""
log_step "5/5" "Configuring optional services..."

# Voice environment
if [ "$SETUP_VOICE" -eq 1 ]; then
    log_info "Setting up Python voice environment ($INSTALL_DIR/.venv)..."
    if [ "$DRY_RUN" -eq 1 ]; then
        log_info "[Dry-Run] Would create $INSTALL_DIR/.venv, download Kokoro weights, and offer to pre-bake Zako Dictionary audio cache"
    else
        if command -v uv >/dev/null 2>&1; then
            uv venv --python 3.10 "$INSTALL_DIR/.venv" || uv venv "$INSTALL_DIR/.venv"
            uv pip install --python "$INSTALL_DIR/.venv" soundfile numpy "setuptools<82" "librosa>=0.10" infer-rvc-python kokoro-onnx onnxruntime
        elif command -v python3 >/dev/null 2>&1; then
            python3 -m venv "$INSTALL_DIR/.venv"
            "$INSTALL_DIR/.venv/bin/pip" install --upgrade pip
            "$INSTALL_DIR/.venv/bin/pip" install soundfile numpy "setuptools<82" "librosa>=0.10" infer-rvc-python kokoro-onnx onnxruntime
        else
            log_warn "python3 not found; could not create $INSTALL_DIR/.venv."
        fi
        mkdir -p "$INSTALL_DIR/voices/kokoro"
        if [ ! -f "$INSTALL_DIR/voices/kokoro/voices-v1.0.bin" ]; then
            curl -L -sSf -o "$INSTALL_DIR/voices/kokoro/voices-v1.0.bin" "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin" || log_warn "Could not download Kokoro voices-v1.0.bin"
        fi
        if [ ! -f "$INSTALL_DIR/voices/kokoro/kokoro-v1.0.onnx" ]; then
            curl -L -sSf -o "$INSTALL_DIR/voices/kokoro/kokoro-v1.0.onnx" "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx" || log_warn "Could not download Kokoro kokoro-v1.0.onnx"
        fi
        log_ok "Voice environment prepared in $INSTALL_DIR/.venv."

        if [ -f "$INSTALL_DIR/zako-dictionary.json" ] && [ -f "$INSTALL_DIR/voices/kokoro/kokoro-v1.0.onnx" ] && [ -f "$INSTALL_DIR/voices/KasaneTeto.onnx" ]; then
            BUILD_CACHE=0
            if [ "$NON_INTERACTIVE" -eq 1 ]; then
                BUILD_CACHE=1
            else
                read -r -p "Pre-synthesize Zako Dictionary audio cache (+5, +7) into voices/cache/ (~50s, instant 15ms responses)? [Y/n] " _cache_ans
                if [ -z "$_cache_ans" ] || [[ "$_cache_ans" =~ ^[Yy]$ ]]; then
                    BUILD_CACHE=1
                fi
            fi
            if [ "$BUILD_CACHE" -eq 1 ]; then
                log_info "Building Zako Dictionary Teto RVC audio cache..."
                "$INSTALL_DIR/zako-daemon.sh" cache-build || log_warn "Dictionary cache build failed (daemon will still auto-cache in background)."
            else
                log_info "Skipped audio cache pre-bake (run '$INSTALL_DIR/zako-daemon.sh cache-build' anytime)."
            fi
        fi
    fi
else
    log_info "Voice synthesis (.venv) skipped (enable anytime with './install.sh --with-voice')."
fi

# Systemd user services
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
write_systemd_units() {
    mkdir -p "$SYSTEMD_USER_DIR"

    local voice_src="$INSTALL_DIR/zako-voice.service"
    [ -f "$voice_src" ] || voice_src="$SCRIPT_DIR/zako-voice.service"
    if [ -f "$voice_src" ]; then
        sed "s|%h/Projects/zako-shell|$INSTALL_DIR|g" "$voice_src" > "$SYSTEMD_USER_DIR/zako-voice.service"
        log_ok "Installed $SYSTEMD_USER_DIR/zako-voice.service"
    fi

    local daemon_src="$INSTALL_DIR/zako-daemon.service"
    [ -f "$daemon_src" ] || daemon_src="$SCRIPT_DIR/zako-daemon.service"
    if [ -f "$daemon_src" ]; then
        if [ -x "$OLLAMA_BIN" ]; then
            sed -e "s|%h/.local/bin/ollama|$OLLAMA_BIN|g" \
                -e "s|%h/Projects/zako-shell|$INSTALL_DIR|g" \
                "$daemon_src" > "$SYSTEMD_USER_DIR/zako-daemon.service"
        else
            sed "s|%h/Projects/zako-shell|$INSTALL_DIR|g" \
                "$daemon_src" > "$SYSTEMD_USER_DIR/zako-daemon.service"
        fi
        log_ok "Installed $SYSTEMD_USER_DIR/zako-daemon.service"
    fi
}

if [ "$SETUP_SYSTEMD" -eq 1 ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
        log_info "[Dry-Run] Would install and enable systemd user units in $SYSTEMD_USER_DIR pointing to $INSTALL_DIR"
    else
        write_systemd_units
        if command -v systemctl >/dev/null 2>&1; then
            systemctl --user daemon-reload
            systemctl --user enable --now zako-daemon zako-voice 2>/dev/null || true
            log_ok "Enabled and started systemd user units."
        fi
    fi
elif [ -f "$SYSTEMD_USER_DIR/zako-daemon.service" ] || [ -f "$SYSTEMD_USER_DIR/zako-voice.service" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
        log_info "[Dry-Run] Would update existing systemd user units in $SYSTEMD_USER_DIR to point to $INSTALL_DIR"
    else
        write_systemd_units
        if command -v systemctl >/dev/null 2>&1; then
            systemctl --user daemon-reload 2>/dev/null || true
        fi
        log_ok "Migrated existing systemd user units to $INSTALL_DIR."
    fi
else
    log_info "Systemd background units skipped (enable anytime with './install.sh --systemd')."
fi

# ==============================================================================
# FINISHED!
# ==============================================================================
echo ""
echo -e "${GREEN}${BOLD}================================================================${RESET}"
if [ "$DRY_RUN" -eq 1 ]; then
    echo -e "${YELLOW}${BOLD}  Dry-run simulation completed! No changes were made.${RESET}"
else
    echo -e "${GREEN}${BOLD}  zako-shell has been installed successfully! ♡${RESET}"
fi
echo -e "${GREEN}${BOLD}================================================================${RESET}"
echo ""
echo -e "${CYAN}${BOLD}Installed location:${RESET} ${BOLD}$INSTALL_DIR${RESET}"
if [ "$SCRIPT_DIR" != "$INSTALL_DIR" ]; then
    echo -e "  ${GREEN}✔${RESET} Standalone install complete — you may safely remove this source directory ($SCRIPT_DIR)."
fi
echo ""
echo -e "${CYAN}${BOLD}To activate zako-shell immediately in your current terminal session, run:${RESET}"
case "$chosen_shell" in
    zsh)  echo -e "  ${BOLD}source ~/.zshrc${RESET}" ;;
    fish) echo -e "  ${BOLD}source ~/.config/fish/config.fish${RESET}" ;;
    *)    echo -e "  ${BOLD}source ~/.bashrc${RESET}" ;;
esac
echo ""
echo -e "${CYAN}${BOLD}Test roast directly:${RESET}"
echo -e "  ${BOLD}~/.local/bin/zako.sh 1 \"git psh\"${RESET}"
echo ""
echo -e "${MAGENTA}${BOLD}\"Fwahaha~ You're all set up! Try typing a garbage command and see what happens, Zako~♡!\"${RESET}"
echo ""
