#!/usr/bin/env bash
# ==============================================================================
# zako-shell ♡ - The Hostile Ergonomics Terminal Hook
# Uninstallation & Complete Cleanup Script
# "Haaaaah? Giving up and ragequitting already, Zako~♡?"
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

# Options
NON_INTERACTIVE=0
DRY_RUN=0
PURGE_MODELS=0
KEEP_MODELS=0
PURGE_VENV=0
KEEP_VENV=0
EXPLICIT_INSTALL_DIR=""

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
    echo -e "${BOLD}zako-shell ♡ Uninstallation Script${RESET}

${BOLD}Usage:${RESET}
  $0 [options]

${BOLD}Options:${RESET}
  -y, --yes, --force     Non-interactive mode (proceed without confirmation prompts)
  --all, --purge-all     Full purge: removes services, binary symlink, shell hooks,
                         runtime logs/PIDs, Ollama models (zako-tease*), install dir, and .venv
  --install-dir=<path>   Also check/remove a custom standalone install directory
  --purge-models         Remove Ollama models (zako-tease*) without prompting
  --keep-models          Preserve Ollama models (do not delete or prompt)
  --purge-venv           Remove Python voice environment (.venv) and downloaded assets without prompting
  --keep-venv            Preserve Python voice environment (.venv) and downloaded assets
  --dry-run              Show what would be cleaned without modifying anything
  -h, --help             Show this help message
"
    exit 0
}

# Parse CLI arguments
while [ $# -gt 0 ]; do
    case "$1" in
        -y|--yes|--force)
            NON_INTERACTIVE=1
            ;;
        --all|--purge-all)
            NON_INTERACTIVE=1
            PURGE_MODELS=1
            PURGE_VENV=1
            ;;
        --install-dir=*|--prefix=*)
            EXPLICIT_INSTALL_DIR="${1#*=}"
            ;;
        --install-dir|--prefix)
            shift
            if [ $# -eq 0 ]; then
                echo -e "${RED}Missing value for install directory option.${RESET}" >&2
                exit 1
            fi
            EXPLICIT_INSTALL_DIR="$1"
            ;;
        --purge-models)
            PURGE_MODELS=1
            ;;
        --keep-models)
            KEEP_MODELS=1
            ;;
        --purge-venv)
            PURGE_VENV=1
            ;;
        --keep-venv)
            KEEP_VENV=1
            ;;
        --dry-run)
            DRY_RUN=1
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

cat << "EOF"
  ┌─────────────────────────────────────────────────────────────┐
  │                    > zako-shell ♡                           │
  │    "Haaaaah? Giving up and ragequitting already, Zako~♡?"   │
  └─────────────────────────────────────────────────────────────┘
EOF
echo ""

if [ "$DRY_RUN" -eq 1 ]; then
    echo -e "${YELLOW}${BOLD}[DRY RUN MODE]${RESET} Simulation only — no files or settings will be modified."
    echo ""
fi

# Helper functions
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
# Installation Auto-Detection
# ==============================================================================
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SERVICES=("zako-voice.service" "zako-daemon.service")
BIN_PATHS=(
    "$HOME/.local/bin/zako.sh"
    "$HOME/.local/bin/zako"
    "$HOME/.local/bin/zako-daemon.sh"
)
TARGET_SHELL_FILES=(
    "$HOME/.bashrc"
    "$HOME/.bash_profile"
    "$HOME/.zshrc"
    "${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
)

DETECTED_INSTALL_DIRS=()

add_install_dir() {
    local candidate="$1"
    [ -n "$candidate" ] || return 0
    [ -d "$candidate" ] || return 0
    local canon
    canon="$(cd -P "$candidate" 2>/dev/null && pwd)" || return 0
    local existing
    for existing in "${DETECTED_INSTALL_DIRS[@]}"; do
        [ "$existing" = "$canon" ] && return 0
    done
    DETECTED_INSTALL_DIRS+=("$canon")
}

detect_installations() {
    # 1. Explicit override / env var
    if [ -n "$EXPLICIT_INSTALL_DIR" ]; then
        add_install_dir "$(normalize_path "$EXPLICIT_INSTALL_DIR")"
    fi
    if [ -n "${ZAKO_INSTALL_DIR:-}" ]; then
        add_install_dir "$(normalize_path "$ZAKO_INSTALL_DIR")"
    fi

    # 2. Symlink targets in ~/.local/bin/
    local bp target_path
    for bp in "${BIN_PATHS[@]}"; do
        if [ -L "$bp" ]; then
            target_path="$(readlink -f "$bp" 2>/dev/null || true)"
            if [ -n "$target_path" ] && [ -e "$target_path" ]; then
                add_install_dir "$(dirname "$target_path")"
            fi
        fi
    done

    # 3. Systemd user service paths
    local s unit_file line extracted
    for s in "${SERVICES[@]}"; do
        unit_file="$SYSTEMD_USER_DIR/$s"
        if [ -f "$unit_file" ]; then
            while IFS= read -r line; do
                line="${line//%h/$HOME}"
                if [[ "$line" =~ WorkingDirectory=(.+) ]]; then
                    add_install_dir "${BASH_REMATCH[1]}"
                fi
                if [[ "$line" =~ ([^[:space:]=]+)/(zako-daemon\.sh|zako-voice-daemon\.py|zako\.sh) ]]; then
                    extracted="${BASH_REMATCH[1]}"
                    extracted="${extracted#-}"
                    add_install_dir "$extracted"
                fi
            done < "$unit_file"
        fi
    done

    # 4. Standard XDG standalone install dir
    local xdg_install="${XDG_DATA_HOME:-$HOME/.local/share}/zako-shell"
    if [ -d "$xdg_install" ]; then
        if [ -f "$xdg_install/.zako-install-meta" ] || [ -f "$xdg_install/zako.sh" ] || [ -d "$xdg_install/.venv" ] || [ -d "$xdg_install/voices" ]; then
            add_install_dir "$xdg_install"
        fi
    fi

    # 5. Current script dir if it holds local runtime state (.venv or voices/cache)
    if [ -d "$SCRIPT_DIR/.venv" ] || [ -d "$SCRIPT_DIR/voices/cache" ]; then
        add_install_dir "$SCRIPT_DIR"
    fi
}

print_detection_summary() {
    echo -e "${CYAN}${BOLD}[DETECT]${RESET} Scanning system for zako-shell installation..."

    local found_anything=0
    local d
    for d in "${DETECTED_INSTALL_DIRS[@]}"; do
        if [ -d "$d/.git" ]; then
            log_info "Repo / in-place runtime dir: $d"
        else
            log_info "Standalone install dir: $d"
        fi
        found_anything=1
    done

    local bp
    for bp in "${BIN_PATHS[@]}"; do
        if [ -L "$bp" ] || [ -f "$bp" ]; then
            log_info "Hook binary/symlink: $bp"
            found_anything=1
        fi
    done

    local s
    for s in "${SERVICES[@]}"; do
        if [ -f "$SYSTEMD_USER_DIR/$s" ] || [ -L "$SYSTEMD_USER_DIR/$s" ]; then
            log_info "Systemd unit: $SYSTEMD_USER_DIR/$s"
            found_anything=1
        fi
    done

    local sf
    for sf in "${TARGET_SHELL_FILES[@]}"; do
        if [ -f "$sf" ] && grep -qE "zako\.sh|_ZAKO_RAN|_zako_precmd|zako_hook|__zako_fail|ZAKO_VOICE|ZAKO_MODEL|zako-shell" "$sf" 2>/dev/null; then
            log_info "Shell hook detected in: $sf"
            found_anything=1
        fi
    done

    if command -v ollama >/dev/null 2>&1; then
        local models_preview
        models_preview=$(ollama list 2>/dev/null | awk '{print $1}' | grep -E '^zako-tease(:.*)?$' || true)
        if [ -n "$models_preview" ]; then
            log_info "Ollama models: $(echo "$models_preview" | tr '\n' ' ' | sed 's/ $//')"
            found_anything=1
        fi
    fi

    if [ "$found_anything" -eq 0 ]; then
        log_ok "No existing zako-shell installation detected (checking runtime/tmp leftovers anyway)."
    fi
    echo ""
}

detect_installations
print_detection_summary

# Confirmation prompt for interactive mode
if [ "$NON_INTERACTIVE" -eq 0 ] && [ "$DRY_RUN" -eq 0 ]; then
    echo -e "${MAGENTA}${BOLD}Are you sure you want to uninstall zako-shell and restore your peaceful terminal?${RESET}"
    read -rp "Uninstall zako-shell? [y/N]: " confirm_choice
    case "$confirm_choice" in
        [yY]|[yY][eE][sS])
            echo ""
            ;;
        *)
            echo -e "${CYAN}Aborted! The abuse continues as scheduled, Zako~♡ (๑˃ᴗ˂)ﻭ${RESET}"
            exit 0
            ;;
    esac
fi

main() {
# ==============================================================================
# STEP 1: Systemd User Services
# ==============================================================================
log_step "1/6" "Stopping and removing systemd user services..."

if command -v systemctl >/dev/null 2>&1; then
    for s in "${SERVICES[@]}"; do
        if systemctl --user is-active --quiet "$s" 2>/dev/null || systemctl --user is-enabled --quiet "$s" 2>/dev/null; then
            if [ "$DRY_RUN" -eq 1 ]; then
                log_info "[Dry-Run] Would stop & disable systemd user unit: $s"
            else
                systemctl --user stop "$s" 2>/dev/null || true
                systemctl --user disable "$s" 2>/dev/null || true
                log_ok "Stopped & disabled $s"
            fi
        fi
    done
fi

for s in "${SERVICES[@]}"; do
    target_unit="$SYSTEMD_USER_DIR/$s"
    if [ -f "$target_unit" ] || [ -L "$target_unit" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            log_info "[Dry-Run] Would remove unit file: $target_unit"
        else
            rm -f "$target_unit"
            log_ok "Removed $target_unit"
        fi
    fi
done

if command -v systemctl >/dev/null 2>&1 && [ "$DRY_RUN" -eq 0 ]; then
    systemctl --user daemon-reload 2>/dev/null || true
    systemctl --user reset-failed 2>/dev/null || true
fi
log_ok "Systemd user services check complete."

# ==============================================================================
# STEP 2: Background Daemons & Runtime / Temporary Files
# ==============================================================================
echo ""
log_step "2/6" "Stopping background daemons and cleaning runtime files..."

# Invoke zako-daemon.sh stop from detected install dirs or repo dir
daemon_stop_called=0
for d in "${DETECTED_INSTALL_DIRS[@]}" "$SCRIPT_DIR"; do
    if [ -x "$d/zako-daemon.sh" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            log_info "[Dry-Run] Would invoke $d/zako-daemon.sh stop"
        else
            "$d/zako-daemon.sh" stop >/dev/null 2>&1 || true
            log_ok "Invoked $d/zako-daemon.sh stop"
        fi
        daemon_stop_called=1
        break
    fi
done
if [ "$daemon_stop_called" -eq 0 ]; then
    log_ok "No zako-daemon.sh found to invoke stop."
fi

# Clean runtime PIDs / logs
RUNTIME_FILES=(
    "/tmp/zako-daemon.pid"
    "/tmp/zako-daemon.log"
    "/tmp/zako-voice-daemon.pid"
    "/tmp/zako-voice-daemon.log"
    "/tmp/.zako_last_cmd"
)

for rf in "${RUNTIME_FILES[@]}"; do
    if [ -f "$rf" ]; then
        # If it's a PID file, ensure process is terminated
        if [[ "$rf" == *.pid ]]; then
            pid=$(cat "$rf" 2>/dev/null || echo "")
            if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
                if [ "$DRY_RUN" -eq 1 ]; then
                    log_info "[Dry-Run] Would kill lingering daemon process (PID: $pid)"
                else
                    kill "$pid" 2>/dev/null || true
                    sleep 0.2
                    kill -9 "$pid" 2>/dev/null || true
                    log_ok "Terminated process PID $pid"
                fi
            fi
        fi

        if [ "$DRY_RUN" -eq 1 ]; then
            log_info "[Dry-Run] Would remove runtime file: $rf"
        else
            rm -f "$rf"
            log_ok "Removed $rf"
        fi
    fi
done

# Clean any ephemeral wav files and rolling streak state files in /tmp
if [ "$DRY_RUN" -eq 1 ]; then
    wav_count=$(find /tmp -maxdepth 1 \( -name "zako_voice_*.wav" -o -name ".zako_state_*" \) 2>/dev/null | wc -l)
    if [ "$wav_count" -gt 0 ]; then
        log_info "[Dry-Run] Would clean $wav_count temporary audio / state file(s) in /tmp"
    fi
else
    find /tmp -maxdepth 1 \( -name "zako_voice_*.wav" -o -name ".zako_state_*" \) -delete 2>/dev/null || true
fi
log_ok "Runtime and daemon processes cleaned."

# ==============================================================================
# STEP 3: Binary Symlink & Executable
# ==============================================================================
echo ""
log_step "3/6" "Removing hook binary symlink..."

found_bin=0
for bp in "${BIN_PATHS[@]}"; do
    if [ -L "$bp" ] || [ -f "$bp" ]; then
        found_bin=1
        if [ "$DRY_RUN" -eq 1 ]; then
            log_info "[Dry-Run] Would remove binary / symlink: $bp"
        else
            rm -f "$bp"
            log_ok "Removed $bp"
        fi
    fi
done

if [ "$found_bin" -eq 0 ]; then
    log_ok "No symlinks found in ~/.local/bin/."
fi

# ==============================================================================
# STEP 4: Shell Configuration Hooks
# ==============================================================================
echo ""
log_step "4/6" "Cleaning shell configuration hooks..."

# Use Python 3 for safe, AST-level/clean regex block removal with automatic timestamped backup
clean_shell_with_python() {
    python3 - "$1" "$DRY_RUN" << 'PYEOF'
import os, sys, re, shutil
from datetime import datetime

filepath = sys.argv[1]
dry_run = sys.argv[2] == "1"

if not os.path.isfile(filepath):
    sys.exit(0)

with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
    orig = f.read()

# 1. Tagged block removal if marked
content = re.sub(r'#\s*>>>\s*zako-shell\s*>>>.*?#\s*<<<\s*zako-shell\s*<<<\n?', '', orig, flags=re.DOTALL)

lines = content.splitlines(keepends=True)
out = []
i = 0
modified = (content != orig)

while i < len(lines):
    line = lines[i]

    # Native hook header comment before zako-shell block
    if re.match(r'^\s*#\s*[-=]*\s*zako-shell\b.*$', line, flags=re.IGNORECASE):
        window = ''.join(lines[i:i+15])
        if ('_ZAKO_RAN' in window or 'zako_hook' in window or '_zako_precmd' in window) and 'zako.sh' in window:
            modified = True
            i += 1
            continue

    # Bash precmd / custom zako_hook block
    if '# zako-shell:' in line or '_ZAKO_RAN=0' in line:
        window = ''.join(lines[i:i+15])
        if ('_zako_precmd' in window or 'zako_hook' in window) and 'zako.sh' in window:
            modified = True
            while i < len(lines):
                curr = lines[i]
                i += 1
                if ('PROMPT_COMMAND=' in curr and '_zako_precmd' in curr) or (
                    'precmd_user_func=' in curr and 'zako_hook' in curr
                ):
                    break
                if curr.strip() == '}' and i < len(lines):
                    nxt = lines[i]
                    if 'PROMPT_COMMAND=' not in nxt and 'precmd_user_func=' not in nxt:
                        break
            continue

    # Standalone zako_hook() function
    if re.match(r'^\s*(?:function\s+)?zako_hook\s*\(\)', line):
        window = ''.join(lines[i:i+15])
        if 'zako.sh' in window:
            modified = True
            brace_count = 0
            started = False
            while i < len(lines):
                curr = lines[i]
                brace_count += curr.count('{') - curr.count('}')
                if '{' in curr:
                    started = True
                i += 1
                if started and brace_count <= 0:
                    break
            if i < len(lines) and 'precmd_user_func=' in lines[i] and 'zako_hook' in lines[i]:
                i += 1
            continue

    # Standalone *_precmd_user_func="zako_hook"
    if re.match(r'^\s*[A-Za-z0-9_]*precmd_user_func=["\']?zako_hook["\']?\s*$', line):
        modified = True
        i += 1
        continue

    # Zsh preexec/precmd block
    if 'preexec()' in line and '_ZAKO_LAST_CMD' in line:
        window = ''.join(lines[i:i+15])
        if 'precmd()' in window and 'zako.sh' in window:
            modified = True
            brace_count = 0
            started = False
            while i < len(lines):
                curr = lines[i]
                brace_count += curr.count('{') - curr.count('}')
                i += 1
                if 'precmd()' in curr:
                    started = True
                if started and brace_count == 0:
                    break
            continue

    # Fish function __zako_fail block
    if 'function __zako_fail' in line:
        modified = True
        depth = 1
        i += 1
        while i < len(lines) and depth > 0:
            curr = lines[i]
            if any(curr.strip().startswith(kw) for kw in ['if ', 'for ', 'while ', 'switch ', 'function ']):
                depth += 1
            elif curr.strip() == 'end':
                depth -= 1
            i += 1
        continue

    # Environment variables: export ZAKO_*
    if re.match(r'^\s*export\s+ZAKO_[A-Za-z0-9_]+=.*$', line):
        modified = True
        i += 1
        continue

    # Standalone command execution referencing zako.sh
    if 'zako.sh' in line and not line.strip().startswith('#'):
        modified = True
        i += 1
        continue

    out.append(line)
    i += 1

cleaned = ''.join(out)
cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)

if cleaned != orig:
    modified = True

if modified:
    if dry_run:
        print(f"DRY_RUN:{filepath}")
    else:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak_file = f"{filepath}.bak.{timestamp}"
        shutil.copy2(filepath, bak_file)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(cleaned)
        print(f"CLEANED:{filepath}:{bak_file}")
PYEOF
}

cleaned_any=0
for sf in "${TARGET_SHELL_FILES[@]}"; do
    if [ -f "$sf" ]; then
        if grep -qE "zako\.sh|_ZAKO_RAN|_zako_precmd|zako_hook|__zako_fail|ZAKO_VOICE|ZAKO_MODEL|zako-shell" "$sf" 2>/dev/null; then
            res=$(clean_shell_with_python "$sf")
            if [[ "$res" == DRY_RUN:* ]]; then
                log_info "[Dry-Run] Would remove zako-shell hook block from $sf"
                cleaned_any=1
            elif [[ "$res" == CLEANED:* ]]; then
                bak_path=$(echo "$res" | cut -d: -f3)
                log_ok "Cleaned $sf (backup saved to $(basename "$bak_path"))"
                cleaned_any=1
            fi
        fi
    fi
done

if [ "$cleaned_any" -eq 0 ]; then
    log_ok "No zako-shell hooks found in shell configuration files."
fi

# ==============================================================================
# STEP 5: Ollama Models (Optional / Interactive)
# ==============================================================================
echo ""
log_step "5/6" "Checking Ollama custom models..."

if command -v ollama >/dev/null 2>&1; then
    # List models matching zako-tease
    models_found=$(ollama list 2>/dev/null | awk '{print $1}' | grep -E '^zako-tease(:.*)?$' || true)
    if [ -n "$models_found" ]; then
        echo -e "  Found Ollama models:"
        while IFS= read -r m; do
            echo -e "    ${MAGENTA}•${RESET} $m"
        done <<< "$models_found"

        remove_models=0
        if [ "$PURGE_MODELS" -eq 1 ]; then
            remove_models=1
        elif [ "$KEEP_MODELS" -eq 1 ]; then
            remove_models=0
        elif [ "$NON_INTERACTIVE" -eq 0 ] && [ "$DRY_RUN" -eq 0 ]; then
            read -rp "  Delete these Ollama zako models to reclaim disk space? [y/N]: " model_choice
            case "$model_choice" in
                [yY]|[yY][eE][sS]) remove_models=1 ;;
                *) remove_models=0 ;;
            esac
        fi

        if [ "$remove_models" -eq 1 ]; then
            while IFS= read -r m; do
                if [ -n "$m" ]; then
                    if [ "$DRY_RUN" -eq 1 ]; then
                        log_info "[Dry-Run] Would delete Ollama model: $m"
                    else
                        ollama rm "$m" >/dev/null 2>&1 || true
                        log_ok "Deleted Ollama model $m"
                    fi
                fi
            done <<< "$models_found"
        else
            log_info "Retained Ollama models."
        fi
    else
        log_ok "No zako-tease models found in Ollama."
    fi
else
    log_ok "Ollama not installed or not in PATH."
fi

# ==============================================================================
# STEP 6: Installed Files & Virtual Environment (.venv) Cleanup
# ==============================================================================
echo ""
log_step "6/6" "Cleaning installed files and Python voice virtual environment (.venv)..."

remove_venv=0
if [ "$PURGE_VENV" -eq 1 ]; then
    remove_venv=1
elif [ "$KEEP_VENV" -eq 1 ]; then
    remove_venv=0
else
    has_heavy_assets=0
    for d in "${DETECTED_INSTALL_DIRS[@]}"; do
        if [ -d "$d/.venv" ] || [ -d "$d/voices" ] || [ -f "$d/rmvpe.pt" ] || [ -d "$d/models" ]; then
            has_heavy_assets=1
            break
        fi
    done
    if [ "$has_heavy_assets" -eq 1 ] && [ "$NON_INTERACTIVE" -eq 0 ] && [ "$DRY_RUN" -eq 0 ]; then
        read -rp "  Delete Python voice environment (.venv) and downloaded voice/model assets? [y/N]: " venv_choice
        case "$venv_choice" in
            [yY]|[yY][eE][sS]) remove_venv=1 ;;
            *) remove_venv=0 ;;
        esac
    fi
fi

if [ ${#DETECTED_INSTALL_DIRS[@]} -eq 0 ]; then
    log_ok "No installed directories or .venv found."
else
    for d in "${DETECTED_INSTALL_DIRS[@]}"; do
        if [ -d "$d/.git" ]; then
            # Never delete a git repository; only clean .venv and voices/cache when requested
            if [ -d "$d/.venv" ]; then
                if [ "$remove_venv" -eq 1 ]; then
                    if [ "$DRY_RUN" -eq 1 ]; then
                        log_info "[Dry-Run] Would delete directory: $d/.venv"
                        if [ -d "$d/voices/cache" ]; then
                            log_info "[Dry-Run] Would delete pre-baked audio cache: $d/voices/cache"
                        fi
                    else
                        rm -rf "$d/.venv"
                        log_ok "Deleted $d/.venv"
                        if [ -d "$d/voices/cache" ]; then
                            rm -rf "$d/voices/cache"
                            log_ok "Deleted $d/voices/cache"
                        fi
                    fi
                else
                    log_info "Retained .venv in git repo $d."
                fi
            else
                log_ok "No .venv found in git repo $d."
            fi
        else
            # Standalone installation directory: remove installed runtime files, and purge heavy assets if requested
            if [ "$DRY_RUN" -eq 1 ]; then
                if [ "$remove_venv" -eq 1 ] || { [ ! -d "$d/.venv" ] && [ ! -d "$d/voices" ] && [ ! -f "$d/rmvpe.pt" ] && [ ! -d "$d/models" ]; }; then
                    log_info "[Dry-Run] Would remove standalone install directory: $d"
                else
                    log_info "[Dry-Run] Would remove installed runtime scripts/configs from $d (retaining .venv/voices/models)"
                fi
            else
                if [ "$remove_venv" -eq 1 ]; then
                    rm -rf "$d"
                    log_ok "Removed standalone install directory $d"
                else
                    rm -rf \
                        "$d/zako.sh" "$d/zako-daemon.sh" "$d/zako-voice-daemon.py" \
                        "$d/zako-voice.py" "$d/uninstall.sh" "$d/zako-dictionary.json" \
                        "$d/zako-daemon.service" "$d/zako-voice.service" \
                        "$d/.zako-install-meta" "$d/Modelfiles" "$d/__pycache__"
                    if [ -z "$(ls -A "$d" 2>/dev/null)" ]; then
                        rmdir "$d" 2>/dev/null || true
                        log_ok "Removed standalone install directory $d"
                    else
                        log_ok "Removed installed runtime files from $d (retained .venv/voices/models)"
                    fi
                fi
            fi
        fi
    done
fi

# ==============================================================================
# FINISHED!
# ==============================================================================
echo ""
echo -e "${GREEN}${BOLD}================================================================${RESET}"
if [ "$DRY_RUN" -eq 1 ]; then
    echo -e "${YELLOW}${BOLD}  Dry-run simulation completed! No changes were made.${RESET}"
else
    echo -e "${GREEN}${BOLD}  zako-shell has been completely uninstalled! ♡${RESET}"
fi
echo -e "${GREEN}${BOLD}================================================================${RESET}"
echo ""
echo -e "${CYAN}${BOLD}To apply changes to your current terminal session immediately, run:${RESET}"
echo -e "  ${BOLD}source ~/.bashrc${RESET}   # (or restart your shell session)"
echo ""
echo -e "${MAGENTA}${BOLD}\"Fwahaha~ Enjoy your quiet, boring terminal where nobody laughs at your typos, Zako~♡!\"${RESET}"
echo ""
}

main "$@"
