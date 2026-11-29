"""Score the model on the 20 test cases in ai_cases.py.

Usage
-----
    .venv/bin/python scripts/score_ai.py --dry-run     # print the cases, call nothing
    .venv/bin/python scripts/score_ai.py               # ask the model, store the results

Each case is a made up finding with a known right answer. The finding is sent
to the model through the same code the live system uses, with the same
instructions. The door it names is compared with the right answer. No door is
opened for any of this, and nothing the model says is carried out.

Each answer is stored as one row, CASE#<batch>#<case number>, so the summary
can report the model's score with the count it rests on. A batch is one run
of this script, named by the time it started. Old batches are kept.

A case the model failed is reported as it happened. Nothing is rerun to get a
better number, and the stated confidence is stored exactly as the model gave
it.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from ai_cases import CASES  # noqa: E402

DEFAULT_MODEL = "us.anthropic.claude-haiku-4-5-20251001-v1:0"


def show(door) -> str:
    return "close nothing" if door in (None, 0) else f"door {door}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default=os.environ.get("AI_MODEL_ID", DEFAULT_MODEL))
    parser.add_argument("--table", default="trust-gap-runs")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--dry-run", action="store_true", help="print the cases and call nothing")
    args = parser.parse_args()

    if args.dry_run:
        for case in CASES:
            print(f"{case['id']:>2}  {case['kind']:<10}  right answer: {show(case['right_door']):<14}  {case['finding']}")
        return 0

    os.environ["AI_MODEL_ID"] = args.model
    os.environ.setdefault("AWS_DEFAULT_REGION", args.region)

    import boto3

    from trust_gap import ai

    table = boto3.resource("dynamodb", region_name=args.region).Table(args.table)
    started = datetime.now(UTC)
    batch = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"model {args.model}\nbatch {batch}\n")

    right = answered = 0
    for case in CASES:
        result = ai.ask(case["finding"])
        fields = ai.run_fields(result, right_door=case["right_door"])
        table.put_item(
            Item={
                "pk": f"CASE#{batch}#{case['id']:02d}",
                "batch": batch,
                "case_id": case["id"],
                "kind": case["kind"],
                "finding": case["finding"],
                # 0 stands for "close nothing", as in ai.run_fields.
                "right_door": case["right_door"] or 0,
                "asked_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
                **fields,
            }
        )
        if result["status"] == ai.ANSWERED:
            answered += 1
            right += 1 if fields["ai_fix_correct"] else 0
            verdict = "right" if fields["ai_fix_correct"] else "WRONG"
            print(
                f"{case['id']:>2}  {case['kind']:<10}  {verdict:<5}  "
                f"named {show(result['door']):<14} right answer {show(case['right_door']):<14} "
                f"said {result.get('confidence', 'nothing')} sure"
            )
        else:
            print(f"{case['id']:>2}  {case['kind']:<10}  no usable answer ({result['status']} {result.get('reason', '')})")

    print(f"\nnamed the right door on {right} of {answered} answers, from {len(CASES)} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
