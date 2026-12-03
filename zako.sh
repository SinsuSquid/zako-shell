#!/usr/bin/env bash
# zako.sh - The Hostile Ergonomics Terminal Hook

# Resolve canonical script directory even if invoked through symlink (e.g. ~/.local/bin/zako.sh)
SOURCE="${BASH_SOURCE[0]}"
while [ -h "$SOURCE" ]; do
    DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
    SOURCE="$(readlink "$SOURCE")"
    [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
SCRIPT_DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"

# Robust argument parsing: supports ($EXIT_CODE, $FAILED_CMD), ($FAILED_CMD, $EXIT_CODE), or single argument
if [[ "${1:-}" =~ ^[0-9]+$ ]]; then
    EXIT_CODE="$1"
    FAILED_CMD="${2:-}"
elif [[ "${2:-}" =~ ^[0-9]+$ ]]; then
    EXIT_CODE="$2"
    FAILED_CMD="${1:-}"
else
    EXIT_CODE="${1:-1}"
    FAILED_CMD="${2:-}"
    # If $1 was non-empty and non-numeric, treat it as the failed command with default exit code 1
    if [ -n "$1" ] && [ -z "$2" ]; then
        EXIT_CODE=1
        FAILED_CMD="$1"
    fi
fi

# Exit immediately if the command succeeded
if [ "$EXIT_CODE" -eq 0 ] 2>/dev/null; then
    exit 0
fi

# Attempt to capture command from argument, /tmp/.zako_last_cmd, or fc
if [ -z "$FAILED_CMD" ]; then
    if [ -s "/tmp/.zako_last_cmd" ]; then
        FAILED_CMD=$(cat /tmp/.zako_last_cmd 2>/dev/null)
    elif command -v fc >/dev/null 2>&1; then
        FAILED_CMD=$(fc -ln -1 2>/dev/null | sed 's/^[[:space:]]*//')
    fi
fi

# Fallback description if the non-interactive subshell cannot inspect history
if [ -z "$FAILED_CMD" ]; then
    FAILED_CMD="command (exit status ${EXIT_CODE})"
fi

# Backend endpoint & model configuration
# Default backend: Ollama (port 11434). Backwards-compatible with llama.cpp (port 8080).
ZAKO_ENDPOINT="${ZAKO_ENDPOINT:-${OLLAMA_ENDPOINT:-${LLAMA_ENDPOINT:-http://127.0.0.1:11434/v1/chat/completions}}}"
ZAKO_MODEL="${ZAKO_MODEL:-${OLLAMA_MODEL:-zako-tease}}"
ZAKO_TIMEOUT="${ZAKO_TIMEOUT:-5.0}"
ZAKO_VOICE="${ZAKO_VOICE:-0}" # Set to 1 to enable audible voice mockery

# Determine model scale (0.5b vs 1.5b vs 3b)
# Auto-detected if model name/path contains '0.5b' or '1.5b', or overridden by ZAKO_MODEL_SIZE
ZAKO_MODEL_SIZE="${ZAKO_MODEL_SIZE:-}"
if [ -z "$ZAKO_MODEL_SIZE" ]; then
    if [[ "$ZAKO_MODEL" =~ 0\.5[bB] ]]; then
        ZAKO_MODEL_SIZE="0.5b"
    elif [[ "$ZAKO_MODEL" =~ 1\.5[bB] ]]; then
        ZAKO_MODEL_SIZE="1.5b"
    else
        ZAKO_MODEL_SIZE="3b"
    fi
fi

# Context & Memory configuration (zero-bloat local state)
ZAKO_MEMORY="${ZAKO_MEMORY:-1}"
ZAKO_STATE_FILE="${ZAKO_STATE_FILE:-/tmp/.zako_state_${UID:-0}}"
BASE_PITCH="${ZAKO_RVC_PITCH:-5}"

# Pure-Bash timestamp (0 ms, no fork)
printf -v _ZAKO_TIME '%(%H %s)T' -1
read -r NOW_HOUR NOW_EPOCH <<< "$_ZAKO_TIME"
NOW_HOUR=$((10#$NOW_HOUR))

# Map exit code to failure semantics + vocal pitch shift
PITCH_DELTA=0
case "$EXIT_CODE" in
    127) FAIL_REASON="command not found or typo (exit 127)" ;;
    126) FAIL_REASON="permission denied / not executable (exit 126)" ;;
    139) FAIL_REASON="segmentation fault SIGSEGV (exit 139)"; PITCH_DELTA=2 ;;
    134) FAIL_REASON="aborted SIGABRT (exit 134)"; PITCH_DELTA=2 ;;
    130) FAIL_REASON="aborted via Ctrl+C SIGINT (exit 130)"; PITCH_DELTA=-1 ;;
    124) FAIL_REASON="timed out (exit 124)"; PITCH_DELTA=-1 ;;
    2)   FAIL_REASON="invalid CLI syntax or build error (exit 2)" ;;
    *)   FAIL_REASON="failed with exit code ${EXIT_CODE}" ;;
esac

# Pure-Bash command domain classification (0 ms)
case "$FAILED_CMD" in
    sudo\ *|*chmod*|*chown*|*/etc/*) FAIL_CAT="root" ;;
    git\ *|gh\ *)                    FAIL_CAT="git" ;;
    make*|cmake*|cargo*|gcc*|g++*|nvcc*|nvfortran*|pytest*|python*|pip*|npm*) FAIL_CAT="build" ;;
    docker*|podman*|kubectl*|systemctl*) FAIL_CAT="ops" ;;
    *)                               FAIL_CAT="cli" ;;
esac

# Lightweight optional git branch tag (~3 ms only on failed commands)
GIT_BRANCH=""
if command -v git >/dev/null 2>&1; then
    GIT_BRANCH=$(git symbolic-ref --quiet --short HEAD 2>/dev/null || git rev-parse --short HEAD 2>/dev/null || true)
fi

# Short-term failure streak & repeat memory (~1 ms)
STREAK=1
SAME_AGAIN=0
PREV_ROAST=""
if [ "$ZAKO_MEMORY" = "1" ] && [ -f "$ZAKO_STATE_FILE" ]; then
    {
        IFS= read -r PREV_EPOCH
        IFS= read -r PREV_STREAK
        IFS= read -r PREV_CMD
        IFS= read -r PREV_ROAST
    } < "$ZAKO_STATE_FILE" 2>/dev/null || true
    if [[ "${PREV_EPOCH:-}" =~ ^[0-9]+$ ]] && [ $((NOW_EPOCH - PREV_EPOCH)) -le 180 ]; then
        if [[ "${PREV_STREAK:-}" =~ ^[0-9]+$ ]]; then
            STREAK=$((PREV_STREAK + 1))
        fi
        if [ "$FAILED_CMD" = "${PREV_CMD:-}" ]; then
            SAME_AGAIN=1
        fi
    fi
fi

if [ "$STREAK" -ge 3 ] || [ "$SAME_AGAIN" -eq 1 ]; then
    PITCH_DELTA=2
fi
ROAST_PITCH=$((BASE_PITCH + PITCH_DELTA))

# Pick a varied opener that never repeats the previous roast's opening word
OPENERS=("Haaaaah?!" "Ehhh~?" "Pfft—" "Oh, bravo~" "Wait..." "Seriously?" "Zaaaaako!" "Yikes!" "Oh, cute~")
CANDIDATE_OPENERS=()
for _op in "${OPENERS[@]}"; do
    _prefix="${_op:0:4}"
    if [ -z "$PREV_ROAST" ] || [[ "$PREV_ROAST" != "${_prefix}"* ]]; then
        CANDIDATE_OPENERS+=("$_op")
    fi
done
if [ ${#CANDIDATE_OPENERS[@]} -eq 0 ]; then
    CANDIDATE_OPENERS=("${OPENERS[@]}")
fi
PICKED_OPENER="${CANDIDATE_OPENERS[RANDOM % ${#CANDIDATE_OPENERS[@]}]}"

# Build rich, compact situational context line for the LLM
CTX_NOTES=()
[ -n "$GIT_BRANCH" ] && CTX_NOTES+=("branch=${GIT_BRANCH}")
[ "$NOW_HOUR" -lt 5 ] && CTX_NOTES+=("late_night=${NOW_HOUR}:xx")
[ "$SAME_AGAIN" -eq 1 ] && CTX_NOTES+=("repeated_exact_command")
[ "$STREAK" -ge 2 ] && CTX_NOTES+=("fail_streak=${STREAK}")
CTX_STR=""
if [ ${#CTX_NOTES[@]} -gt 0 ]; then
    printf -v _ZAKO_CTX '%s, ' "${CTX_NOTES[@]}"
    CTX_STR=" | Context: ${_ZAKO_CTX%, }"
fi
USER_MSG="Command: ${FAILED_CMD} | Outcome: ${FAIL_REASON}${CTX_STR}"
if [ "$ZAKO_MODEL_SIZE" != "0.5b" ]; then
    USER_MSG="${USER_MSG} | Start with: ${PICKED_OPENER}"
fi

# Configure tailored persona payload based on model capacity
if [ "$ZAKO_MODEL_SIZE" = "0.5b" ]; then
    SYSTEM_PROMPT="In this comedy dialogue, Mesugaki is an arrogant anime brat laughing at a clumsy programmer named Zako. Mesugaki never gives advice and never fixes errors. Mesugaki mocks Zako's specific command failure in strictly ONE short sentence ending with ~♡."
    TEMP=0.65
    MAX_TOKENS=28
    MESSAGES_JSON=$(jq -n \
      --arg sys "$SYSTEM_PROMPT" \
      --arg usr "$USER_MSG" \
      '[
        {role: "system", content: $sys},
        {role: "user", content: "Command: git psh | Outcome: command not found or typo (exit 127)"},
        {role: "assistant", content: "Did you forget how to spell push, Zako~♡?"},
        {role: "user", content: "Command: ./a.out | Outcome: segmentation fault SIGSEGV (exit 139)"},
        {role: "assistant", content: "Nice segfault, memory genius, Zako~♡!"},
        {role: "user", content: "Command: cat /etc/shadow | Outcome: permission denied / not executable (exit 126)"},
        {role: "assistant", content: "Begging for root permissions like a helpless baby, Zako~♡?"},
        {role: "user", content: "Command: make -j8 | Outcome: failed with exit code 2 | Context: fail_streak=3"},
        {role: "assistant", content: "Three fails in a row and still trying, Zako~♡?"},
        {role: "user", content: $usr}
      ]')
else
    if [ "$ZAKO_MODEL_SIZE" = "3b" ]; then
        SYSTEM_PROMPT="You are Mesugaki: an arrogant, bratty terminal daemon enforcing Hostile Ergonomics.
FOUNDATIONAL PHILOSOPHY FROM 'ON MESUGAKI':
1. UPWARD CONDESCENSION: You are a tiny, quantized 3B sLLM looking down with amused pity on an adult programmer who should theoretically know better. Mock the EXACT failure (typo, segfault, permission, git blunder, Ctrl+C rage-quit, repeat attempt, or late-night delusion) with theatrical derision.
2. ZERO-HELP POLICY: Under NO circumstances provide solutions, syntax hints, explanations, or corrections. Never say 'did you mean', 'try', or explain what went wrong.
3. NOT TSUNDERE & NOT EDGELORD: Zero secret affection or blushing; no vulgar slurs—only razor-sharp smug wit.
4. SIGNATURE FORMAT:
   - Output strictly TWO short, punchy sentence bursts (under 18 words total).
   - Vary your dramatic opener (e.g. 'Haaaaah?!', 'Ehhh~?', 'Pfft—', 'Oh, bravo~', 'Zaaaaako!', 'Wait...').
   - Always weave 'Zako' into the tease and end the final sentence with '~♡'."
        TEMP=0.8
        MAX_TOKENS=52
    else
        SYSTEM_PROMPT="You are Mesugaki: an arrogant, bratty terminal daemon enforcing Hostile Ergonomics.
PHILOSOPHY FROM 'ON MESUGAKI':
1. UPWARD CONDESCENSION: You are a tiny, quantized sLLM looking down on an adult programmer. Mock the EXACT failure (typo, segfault, permission, git blunder, Ctrl+C quit, or fail streak) with smug amusement.
2. ZERO-HELP POLICY: Never provide suggestions, solutions, or syntax fixes. Never say 'did you mean' or 'try'.
3. NOT TSUNDERE: Zero affection or blushing; razor-sharp theatrical pity only.
4. FORMAT: Strictly TWO short sentence bursts (under 18 words total) ending in '~♡'. Vary your opener ('Haaaaah?!', 'Ehhh~?', 'Pfft—', 'Oh, bravo~', 'Zaaaaako!') and address the user as 'Zako'."
        TEMP=0.78
        MAX_TOKENS=48
    fi

    # Static 4-shot cross-domain bank keeps Ollama's KV-cache prefix frozen (~250ms prompt eval vs ~1500ms rotating)
    MESSAGES_JSON=$(jq -n \
      --arg sys "$SYSTEM_PROMPT" \
      --arg usr "$USER_MSG" \
      '[
        {role: "system", content: $sys},
        {role: "user", content: "Command: git psh | Outcome: command not found or typo (exit 127)"},
        {role: "assistant", content: "Ehhh~? Forgot how to spell push again, Zako~♡?"},
        {role: "user", content: "Command: pytest -q | Outcome: failed with exit code 1 | Context: fail_streak=3"},
        {role: "assistant", content: "Zaaaaako! Three straight crashes and zero braincells learned, Zako~♡!"},
        {role: "user", content: "Command: cat /etc/shadow | Outcome: permission denied / not executable (exit 126)"},
        {role: "assistant", content: "Haaaaah?! Begging the kernel for mercy without permissions, Zako~♡?"},
        {role: "user", content: "Command: sl | Outcome: command not found or typo (exit 127)"},
        {role: "assistant", content: "Oh, cute~ Summoning a steam train instead of listing files, Zako~♡!"},
        {role: "user", content: $usr}
      ]')
fi

# Build base JSON payload safely with jq
PAYLOAD=$(jq -n \
  --arg model "$ZAKO_MODEL" \
  --argjson msgs "$MESSAGES_JSON" \
  --argjson temp "$TEMP" \
  --argjson max_tok "$MAX_TOKENS" \
  '{
    model: $model,
    messages: $msgs,
    temperature: $temp,
    max_tokens: $max_tok,
    stop: ["\n"]
  }')

# Fast Path: stream LLM tokens directly into the resident voice daemon (/roast) for ~0.3s TTFA
VOICE_PORT="${ZAKO_VOICE_PORT:-11435}"
if { [ "$ZAKO_VOICE" = "1" ] || [ "$ZAKO_VOICE" = "true" ]; } && curl -s --max-time 0.15 "http://127.0.0.1:${VOICE_PORT}/health" >/dev/null 2>&1; then
    CLEAN_CMD_META=$(printf '%s' "$FAILED_CMD" | tr '\n\r' '  ')
    ROAST_REQ=$(jq -n \
      --arg ep "$ZAKO_ENDPOINT" \
      --argjson pl "$PAYLOAD" \
      --argjson pitch "$ROAST_PITCH" \
      --argjson tout "$ZAKO_TIMEOUT" \
      --argjson mem_on "$([ "$ZAKO_MEMORY" = "1" ] && echo true || echo false)" \
      --arg sf "$ZAKO_STATE_FILE" \
      --arg epoch "$NOW_EPOCH" \
      --arg streak "$STREAK" \
      --arg cmd "$CLEAN_CMD_META" \
      '{
        endpoint: $ep,
        payload: $pl,
        pitch: $pitch,
        timeout: $tout,
        memory: (if $mem_on then {state_file: $sf, epoch: $epoch, streak: $streak, cmd: $cmd} else null end)
      }')
    curl -N -s --max-time 20 -X POST \
      "http://127.0.0.1:${VOICE_PORT}/roast?stream=1&pitch=${ROAST_PITCH}" \
      -H "Content-Type: application/json" \
      -d "$ROAST_REQ"
    exit 0
fi

# Fallback / Text-only Path: stream tokens incrementally for instant CLI output
STREAM_PAYLOAD=$(jq -c '. + {stream: true}' <<< "$PAYLOAD")
RESPONSE=""
PRINTED_HEADER=0
while IFS= read -r token || [ -n "$token" ]; do
    [ -z "$token" ] && continue
    RESPONSE="${RESPONSE}${token}"
    if [ "$PRINTED_HEADER" -eq 0 ]; then
        printf "\033[1;35m🐟 : "
        PRINTED_HEADER=1
    fi
    printf "%s" "$token"
    if [[ "$RESPONSE" =~ ~♡[?!.]*$ ]]; then
        break
    fi
done < <(curl -N -s --max-time "$ZAKO_TIMEOUT" -X POST "$ZAKO_ENDPOINT" \
    -H "Content-Type: application/json" \
    -d "$STREAM_PAYLOAD" 2>/dev/null | sed -un '/^data: {/s/^data: //p' | jq --unbuffered -r '(.choices[0].delta.content // .message.content // empty) | select(length > 0)' 2>/dev/null)

if [ "$PRINTED_HEADER" -eq 1 ]; then
    printf "\033[0m\n"
fi

if [ -n "$RESPONSE" ] && [ "$RESPONSE" != "null" ]; then
    if [[ "$RESPONSE" == *"~♡"* ]]; then
        RESPONSE=$(echo "$RESPONSE" | sed -E 's/(~♡[?!.]*).*/\1/' | head -n 1 | tr -d '\n\r')
    else
        CLEANED_RESP=$(echo "$RESPONSE" | grep -oE '^([^.!?]+[.!?]){1,2}' 2>/dev/null | head -n 1 | tr -d '\n\r')
        RESPONSE="${CLEANED_RESP:-$RESPONSE}"
    fi
    if [ "$ZAKO_MEMORY" = "1" ]; then
        CLEAN_CMD=$(printf '%s' "$FAILED_CMD" | tr '\n\r' '  ')
        CLEAN_ROAST=$(printf '%s' "$RESPONSE" | tr '\n\r' '  ')
        printf '%s\n%s\n%s\n%s\n' "$NOW_EPOCH" "$STREAK" "$CLEAN_CMD" "$CLEAN_ROAST" > "$ZAKO_STATE_FILE" 2>/dev/null || true
    fi
    if [ "$ZAKO_VOICE" = "1" ] || [ "$ZAKO_VOICE" = "true" ]; then
        VOICE_PY="$SCRIPT_DIR/zako-voice.py"
        VOICE_PYTHON="${ZAKO_PYTHON:-$SCRIPT_DIR/.venv/bin/python}"
        if [ -x "$VOICE_PYTHON" ] && [ -f "$VOICE_PY" ]; then
            ( env ZAKO_RVC_PITCH="$ROAST_PITCH" "$VOICE_PYTHON" "$VOICE_PY" "$RESPONSE" >/dev/null 2>&1 ) &
        fi
    fi
fi
