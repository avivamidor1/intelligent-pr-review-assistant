#!/usr/bin/env python3
"""The plan guard (docs/avivops/phase-2/08-m14-plan.md decision 4).

Reads `terraform show -json tfplan` on stdin. Fails (exit 1) if any resource change is not one
of the allowed actions: no delete, no replace (either order), no forget. `prevent_destroy`
doesn't cover a block removed from the code; this does. Also fails if the plan errored.

Writes a Markdown summary to $GITHUB_STEP_SUMMARY when set (else to stdout): counts per action,
then each resource's address and actions, and the addresses Terraform saw drift on. Addresses
and actions only, never attribute values: the repository and its logs are public.

Standard library only, so CI runs it with the runner's own python3.
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from typing import Any

ALLOWED = {("no-op",), ("read",), ("create",), ("update",)}


def _label(actions: tuple[str, ...]) -> str:
    if set(actions) == {"delete", "create"}:
        return "replace"
    return "+".join(actions)


def check(plan: dict[str, Any]) -> tuple[list[str], str]:
    """Return (refusals, summary markdown) for a plan in Terraform's JSON format."""
    refusals: list[str] = []
    rows: list[str] = []
    counts: Counter[str] = Counter()

    if plan.get("errored"):
        refusals.append("the plan errored")

    for change in plan.get("resource_changes", []):
        address = change["address"]
        actions = tuple(change["change"]["actions"])
        label = _label(actions)
        counts[label] += 1
        if actions not in ALLOWED:
            refusals.append(f"{address}: {label}")
        if label == "no-op" and not change["change"].get("importing"):
            continue  # nothing happens to it; only counted
        note = " (importing)" if change["change"].get("importing") else ""
        rows.append(f"| `{address}` | {label}{note} |")

    drift = [item["address"] for item in plan.get("resource_drift", [])]

    lines = ["### Terraform plan (production)", ""]
    if counts:
        lines.append(", ".join(f"{label}: {n}" for label, n in sorted(counts.items())))
    else:
        lines.append("No resources in the plan.")
    if rows:
        lines += ["", "| Resource | Action |", "|---|---|", *rows]
    else:
        lines += ["", "**No changes.**"]
    if drift:
        lines += ["", "Changed outside Terraform (drift):", *(f"- `{address}`" for address in drift)]
    if refusals:
        lines += ["", "**Refused: this plan deletes, replaces or forgets something.**", *(f"- {r}" for r in refusals)]
    return refusals, "\n".join(lines) + "\n"


def main() -> int:
    refusals, summary = check(json.load(sys.stdin))
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(summary)
    else:
        sys.stdout.write(summary)
    for refusal in refusals:
        print(f"::error::refused: {refusal}")
    return 1 if refusals else 0


if __name__ == "__main__":
    sys.exit(main())
