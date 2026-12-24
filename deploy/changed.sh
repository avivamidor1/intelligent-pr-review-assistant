#!/usr/bin/env bash
# Did BASE..HEAD change what a deploy delivers? (docs/avivops/phase-2/10-m16-plan.md decision 7)
# Exit 0: yes; 1: no; 2: usage or git error. Used by deploy.yml, with the last successful run's
# commit as BASE. The sibling of infra/changed.sh.
#   src/**, pyproject.toml, uv.lock, Dockerfile, .dockerignore   the image
#   deploy/**                        the chart, its values and the scripts, except
#                                    deploy/monitoring/** (Terraform's) and *.md
#   .github/workflows/deploy.yml     the workflow that deploys them
# An empty or all-zero BASE counts as changed.
set -euo pipefail

if [ "$#" -ne 2 ] || [ -z "$2" ]; then
    echo "usage: $0 BASE HEAD" >&2
    exit 2
fi
base=$1
head=$2

if [ -z "$base" ] || [[ "$base" =~ ^0+$ ]]; then
    echo "app changed: yes (no base to compare with)"
    exit 0
fi

files=$(git diff --name-only "$base" "$head") || exit 2
if matched=$(grep -E '^(src/|deploy/|(pyproject\.toml|uv\.lock|Dockerfile|\.dockerignore|\.github/workflows/deploy\.yml)$)' <<<"$files" \
    | grep -vE '^deploy/(monitoring/|.*\.md$)'); then
    echo "app changed: yes"
    sed 's/^/  /' <<<"$matched"
    exit 0
fi
echo "app changed: no"
exit 1
