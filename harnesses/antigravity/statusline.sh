#!/usr/bin/env bash
# Render an Antigravity CLI statusline in the pi footer style

input=$(cat)
[ -z "$input" ] && exit 0

# Parse harness state from the Antigravity stdin JSON payload
raw_model=$(printf '%s' "$input" | jq -r '.model.display_name // .model.id // empty')
effort=$(printf '%s' "$input" | jq -r '.model.effort // empty' | tr '[:upper:]' '[:lower:]')
ctx_pct=$(printf '%s' "$input" | jq -r '.context_window.used_percentage // empty')
ctx_total=$(printf '%s' "$input" | jq -r '.context_window.context_window_size // empty')
cwd=$(printf '%s' "$input" | jq -r '.cwd // .workspace.current_dir // empty')
branch=$(printf '%s' "$input" | jq -r '.vcs.branch // empty')
dirty=$(printf '%s' "$input" | jq -r '.vcs.dirty // false')

# Strip a trailing parenthetical effort label only when effort renders separately
model="$raw_model"
if [ -n "$effort" ] && [ -n "$model" ]; then
    model=$(printf '%s' "$model" | sed -E 's/ \([^)]*\)$//')
fi

folder=""
if [ -n "$cwd" ]; then
    folder="${cwd##*/}"
    [ -z "$folder" ] && folder="$cwd"
    if [ -z "$branch" ]; then
        branch=$(git --no-optional-locks -C "$cwd" rev-parse --abbrev-ref HEAD 2>/dev/null || true)
    fi
fi

# Define portable Nerd Font icons
I_MODEL=$(printf '\xee\xb0\x99')   # U+EC19  nf-md-chip
I_FOLDER=$(printf '\xef\x84\x95')  # U+F115  nf-fa-folder_open
I_BRANCH=$(printf '\xef\x84\xa6')  # U+F126  nf-fa-code_fork
I_CTX=$(printf '\xef\x87\x9a')     # U+F1DA  nf-fa-history
I_BOLT=$(printf '\xef\x83\xa7')    # U+F0E7  nf-fa-bolt (thinking)
I_SEP=$(printf '\xee\x82\xb1')     # U+E0B1  powerline thin separator
I_CLOCK=$(printf '\xef\x80\x97')   # U+F017  nf-fa-clock_o

# Define the color cycle
R=$'\e[0m'
C_MODEL=$'\e[38;2;255;113;206m'    # Pink
C_THINK=$'\e[38;2;1;205;254m'      # Cyan
C_PATH=$'\e[38;2;5;255;161m'       # Mint
C_GIT=$'\e[38;2;185;103;255m'      # Purple
C_CTX=$'\e[38;2;255;251;150m'      # Yellow
C_CTX_WARN=$'\e[38;2;255;113;206m' # Pink above 70%
C_CTX_ERR=$'\e[38;2;255;60;60m'    # Red above 90%
C_RATE=$'\e[38;2;255;160;50m'      # Orange for quota buckets
C_SEP=$'\e[38;2;130;80;180m'       # Purple for separators

# Format the effort label
think_label() {
    case "$1" in
        low)    echo "low"  ;;
        medium) echo "med"  ;;
        high)   echo "high" ;;
        xhigh)  echo "xhi"  ;;
        max)    echo "max"  ;;
        *)      echo "off"  ;;
    esac
}

# Format a compact quota bucket label
quota_label() {
    case "$1" in
        *-5h|*five_hour*)   echo "5h" ;;
        *-daily)            echo "1d" ;;
        *-weekly|*seven_day*) echo "7d" ;;
        *)                  echo "$1" ;;
    esac
}

# Build an integer percentage bar
fill_bar() {
    local pct=${1:-0} width=${2:-8}
    [ "$pct" -lt 0 ] && pct=0
    [ "$pct" -gt 100 ] && pct=100
    local filled=$(( (pct * width + 50) / 100 ))
    [ "$filled" -gt "$width" ] && filled=$width
    local bar="" i
    for ((i=0;      i<filled; i++)); do bar+="█"; done
    for ((i=filled; i<width;  i++)); do bar+="░"; done
    printf '%s' "$bar"
}

# Format compact token counts
fmt_tokens() {
    local n=$1
    if   [ "$n" -ge 1000000 ]; then printf '%sM' "$(( n / 1000000 ))"
    elif [ "$n" -ge 1000 ];    then printf '%sk' "$(( n / 1000 ))"
    else                            printf '%s'  "$n"
    fi
}

SEP=" ${C_SEP}${I_SEP}${R} "

# Build visible status segments
parts=()

# Add the model
[ -n "$model" ] && parts+=("${C_MODEL}${I_MODEL} ${model}${R}")

# Add the reported effort level
if [ -n "$effort" ]; then
    tl=$(think_label "$effort")
    parts+=("${C_THINK}${I_BOLT} think:${tl}${R}")
fi

# Add the working folder
[ -n "$folder" ] && parts+=("${C_PATH}${I_FOLDER} ${folder}${R}")

# Add the Git branch with optional dirty marker
if [ -n "$branch" ]; then
    branch_str="$branch"
    [ "$dirty" = "true" ] && branch_str+="*"
    parts+=("${C_GIT}${I_BRANCH} ${branch_str}${R}")
fi

# Add context usage with warning thresholds
if [ -n "$ctx_pct" ]; then
    ctx_int=$(printf '%.0f' "$ctx_pct")
    if   [ "$ctx_int" -gt 90 ]; then cc="$C_CTX_ERR"
    elif [ "$ctx_int" -gt 70 ]; then cc="$C_CTX_WARN"
    else                             cc="$C_CTX"
    fi
    bar=$(fill_bar "$ctx_int" 8)
    ctx_str=$(printf '%.1f%%' "$ctx_pct")
    [ -n "$ctx_total" ] && ctx_str+="/$(fmt_tokens "$ctx_total")"
    parts+=("${cc}${I_CTX} ${bar} ${ctx_str}${R}")
fi

# Add active model pool quota buckets from remaining_fraction or used_percentage
model_lower=$(printf '%s' "$raw_model" | tr '[:upper:]' '[:lower:]')
model_family="${model_lower%% *}"
quota_pool=""
if [ -n "$model_lower" ]; then
    case "$model_lower" in
        *gemini*) quota_pool="gemini" ;;
        *)        quota_pool="3p" ;;
    esac
fi

quota_rows=$(printf '%s' "$input" | jq -r --arg family "$model_family" --arg pool "$quota_pool" '
    [
        (.quota // {}) | to_entries[]
        | select(.value | type == "object")
        | if .value.remaining_fraction != null then
            {key: .key, used: ((1 - .value.remaining_fraction) * 100)}
          elif .value.used_percentage != null then
            {key: .key, used: .value.used_percentage}
          else empty end
    ] as $all
    | (if $family != "" then [$all[] | select(.key | startswith($family + "-"))] else [] end) as $by_family
    | (if $pool != "" then [$all[] | select(.key | startswith($pool + "-"))] else [] end) as $by_pool
    | (if ($by_family | length) > 0 then $by_family
       elif ($by_pool | length) > 0 then $by_pool
       else $all end)[]
    | "\(.key)\t\(.used)"
')
if [ -n "$quota_rows" ]; then
    first_quota=1
    while IFS=$'\t' read -r bucket used_pct; do
        [ -z "$bucket" ] && continue
        ri=$(printf '%.0f' "$used_pct")
        [ "$ri" -lt 0 ] && ri=0
        [ "$ri" -gt 100 ] && ri=100
        label=$(quota_label "$bucket")
        prefix=""
        if [ "$first_quota" -eq 1 ]; then
            prefix="${I_CLOCK} "
            first_quota=0
        fi
        parts+=("${C_RATE}${prefix}${label}:$(fill_bar "$ri" 6) ${ri}%${R}")
    done <<< "$quota_rows"
fi

# Join and print the segments
result=""
for part in "${parts[@]}"; do
    [ -z "$result" ] && result="$part" || result="${result}${SEP}${part}"
done
printf '%s\n' "$result"
