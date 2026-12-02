#!/usr/bin/env bash
# Persist only generated research files. Run from the repository root.
set -euo pipefail

operation=$1
storage=$2
ref=refs/heads/etf-research-state
content="$storage/content"
base_path="$storage/base"
mkdir -p "$content"

if [[ "$operation" == load ]]; then
    if git ls-remote --exit-code origin "$ref" >/dev/null; then
        git fetch --no-tags origin "$ref"
        base=$(git rev-parse FETCH_HEAD)
        git show "$base:state.json" > "$content/state.json"
    else
        status=$?
        if [[ "$status" != 2 ]]; then
            exit "$status"
        fi
        base=''
    fi
    printf '%s\n' "$base" > "$base_path"
    exit
fi

[[ "$operation" == publish ]]
[[ -s "$content/state.json" ]]
base=$(cat "$base_path")
export GIT_INDEX_FILE="$storage/state.index"
parent=()
if [[ -n "$base" ]]; then
    git read-tree "$base"
    parent=(-p "$base")
else
    git read-tree --empty
fi
for path in "$content/state.json" "$content/daily.md" "$content"/month-????-??-??.md; do
    [[ -f "$path" ]] || continue
    blob=$(git hash-object -w "$path")
    git update-index --add --cacheinfo "100644,$blob,${path##*/}"
done
tree=$(git write-tree)
if [[ -n "$base" && "$tree" == "$(git rev-parse "$base^{tree}")" ]]; then
    exit
fi
commit=$(git -c user.name='ETF research monitor' -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
    commit-tree "$tree" "${parent[@]}" -m 'Update cloud research state')
# The lease checks the exact base, including branch creation. The candidate is a direct child.
git push "--force-with-lease=$ref:$base" origin "$commit:$ref"
printf '%s\n' "$commit" > "$base_path"
