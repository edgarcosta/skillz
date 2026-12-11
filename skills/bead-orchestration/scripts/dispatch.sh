#!/usr/bin/env bash
arguments=("$@")
bead=dispatch
while (($#)); do
    case "$1" in
        --max-live|--small-round-kind|--force|--author-family|--reviewed-family)
            shift
            (($#)) && shift
            ;;
        --) shift; bead=${1:-dispatch}; break ;;
        -*) shift ;;
        *) bead=$1; break ;;
    esac
done
[[ "$bead" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || bead=dispatch
directory=${ORCH_RUN_DIR:-${ORCH_WORKTREE:-$PWD}/docs/superpowers/bead-runs}
mkdir -p "$directory" || exit 2
error=$(mktemp "$directory/.dispatch.XXXXXX") || exit 2
trap 'rm -f "$error"' EXIT
python3 -B "$(dirname "$0")/runs.py" dispatch "${arguments[@]}" 2>"$error"
status=$?
cat "$error" >&2
if ((status == 2 || status == 6)); then
    mv -f "$error" "$directory/$bead.dispatch.err"
elif ((status == 0)); then
    rm -f "$directory/$bead.dispatch.err"
fi
exit "$status"
