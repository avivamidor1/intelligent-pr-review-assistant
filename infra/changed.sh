#!/usr/bin/env bash
# Did BASE..HEAD change the infrastructure? (docs/avivops/phase-2/08-m14-plan.md decision 2)
# Exit 0: yes; 1: no; 2: usage or git error. Used by infra.yml (PR plans) and deploy.yml
# (apply on merge), so the list below is the only one.
#   infra/**                       both Terraform roots
#   deploy/monitoring/**           the alert policies' JSON, read by infra/production/monitoring.tf
#   .github/workflows/infra.yml    the workflow that plans and applies them
# An empty or all-zero BASE (a manual run, a new branch) counts as changed.
set -euo pipefail

if [ "$#" -ne 2 ] || [ -z "$2" ]; then
    echo "usage: $0 BASE HEAD" >&2
    exit 2
fi
base=$1
head=$2

if [ -z "$base" ] || [[ "$base" =~ ^0+$ ]]; then
    echo "infra changed: yes (no base to compare with)"
    exit 0
fi

files=$(git diff --name-only "$base" "$head") || exit 2
# A here-string, not a pipe into grep -q: under pipefail an early-exit reader fails the pipeline.
if matched=$(grep -E '^(infra/|deploy/monitoring/|\.github/workflows/infra\.yml$)' <<<"$files"); then
    echo "infra changed: yes"
    sed 's/^/  /' <<<"$matched"
    exit 0
fi
echo "infra changed: no"
exit 1
