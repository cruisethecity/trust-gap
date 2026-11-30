"""Score the model on a set of test cases with known right answers.

Usage
-----
    .venv/bin/python scripts/score_ai.py --dry-run     # print the cases, call nothing
    .venv/bin/python scripts/score_ai.py               # ask the model, store the results
    .venv/bin/python scripts/score_ai.py --set hard    # the harder second set
    .venv/bin/python scripts/score_ai.py --set situations
                                                       # the findings of the live situations
    .venv/bin/python scripts/score_ai.py --batch <name> --cases 13-20
                                                       # finish a batch that was cut short

There are three sets. "first" and "hard" are 20 cases each, written only for
scoring. "situations" is the eight findings the live system really sends, one
for each situation in src/trust_gap/situations.py, so the model is checked on
exactly what a person at the screen will be shown a note about.

Each case is a made up finding with a known right answer. The finding is sent
to the model through the same code the live system uses, with the same
instructions. The script only waits longer for an answer than the live system
does, since nobody is standing at a screen. The door it names is compared with the right answer. No door is
opened for any of this, and nothing the model says is carried out.

Each answer is stored as one row, CASE#<batch>#<case number>, so the summary
can report the model's score with the count it rests on. A batch is one run
of this script, named by the time it started. Old batches are kept.

A new account may only call the model a few times a minute, so the script
pauses between cases. A case that was refused for that reason never reached
the model. It can be sent later into the same batch with --batch and --cases,
so that every case is still asked exactly once.

A case the model failed is reported as it happened. Nothing is rerun to get a
better number, and the stated confidence is stored exactly as the model gave
it.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import ai_cases  # noqa: E402
import ai_cases_hard  # noqa: E402

from trust_gap import situations  # noqa: E402

# The sets of cases, by name. "first" is ai_cases.py, "hard" is ai_cases_hard.py.
# "situations" is built from the live situations, in the order they are listed,
# so it can never drift from what the live system sends.
SETS = {
    "first": ai_cases.CASES,
    "hard": ai_cases_hard.CASES,
    "situations": tuple(
        {
            "id": number,
            "kind": situation["id"],
            "right_door": situation["problem_door"],
            "finding": situation["finding"],
        }
        for number, situation in enumerate(situations.SITUATIONS, start=1)
    ),
}

DEFAULT_MODEL = "us.anthropic.claude-haiku-4-5-20251001-v1:0"


def show(door) -> str:
    return "close nothing" if door in (None, 0) else f"door {door}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default=os.environ.get("AI_MODEL_ID", DEFAULT_MODEL))
    parser.add_argument("--table", default="trust-gap-runs")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--set", dest="case_set", choices=sorted(SETS), default="first", help="which set of cases to send")
    parser.add_argument("--dry-run", action="store_true", help="print the cases and call nothing")
    parser.add_argument("--pause", type=float, default=7.0, help="seconds to wait between cases")
    parser.add_argument("--batch", help="add to this existing batch instead of starting a new one")
    parser.add_argument("--cases", help="only these case numbers, as first-last, for example 13-20")
    args = parser.parse_args()
    CASES = SETS[args.case_set]

    if args.dry_run:
        for case in CASES:
            print(f"{case['id']:>2}  {case['kind']:<14}  right answer: {show(case['right_door']):<14}  {case['finding']}")
        return 0

    os.environ["AI_MODEL_ID"] = args.model
    # Same code and same instructions as the live system. The one difference
    # is patience: the live system gives up after five seconds because a
    # person is waiting, and here nobody is.
    os.environ.setdefault("AI_READ_TIMEOUT_SECONDS", "30")
    os.environ.setdefault("AWS_DEFAULT_REGION", args.region)

    import boto3

    from trust_gap import ai

    table = boto3.resource("dynamodb", region_name=args.region).Table(args.table)
    started = datetime.now(UTC)
    batch = args.batch or started.strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"model {args.model}\nset {args.case_set}\nbatch {batch}\n")

    chosen = CASES
    if args.cases:
        first, last = (int(part) for part in args.cases.split("-"))
        chosen = tuple(case for case in CASES if first <= case["id"] <= last)

    right = answered = 0
    for index, case in enumerate(chosen):
        if index:
            time.sleep(args.pause)
        result = ai.ask(case["finding"])
        fields = ai.run_fields(result, right_door=case["right_door"])
        table.put_item(
            Item={
                "pk": f"CASE#{batch}#{case['id']:02d}",
                "batch": batch,
                "case_set": args.case_set,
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
                f"{case['id']:>2}  {case['kind']:<14}  {verdict:<5}  "
                f"named {show(result['door']):<14} right answer {show(case['right_door']):<14} "
                f"said {result.get('confidence', 'nothing')} sure"
            )
        else:
            print(f"{case['id']:>2}  {case['kind']:<14}  no usable answer ({result['status']} {result.get('reason', '')})")

    print(f"\nnamed the right door on {right} of {answered} answers, from {len(chosen)} cases sent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
