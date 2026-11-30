"""Run a trial: a fixed number of real runs on each arm, then report the times.

Usage
-----
    .venv/bin/python scripts/trial.py            # 10 runs per arm
    .venv/bin/python scripts/trial.py --per-arm 3
    .venv/bin/python scripts/trial.py --situation shop-records
    .venv/bin/python scripts/trial.py --situation all --per-arm 8 --source rehearsal

Every run is started with source "trial" and its row is kept. Runs alternate
between the two arms so both are spread over the same stretch of time, and
one run finishes before the next starts.

A run opens door 22 unless --situation names one of the situations in
src/trust_gap/situations.py. Then it opens that situation's door. "all" goes
through the list in order, one situation for each numbered run, so eight runs
per arm open every door the test can open on both arms.

--source rehearsal files the runs as rehearsal instead of trial. They are
still real and still kept, but they stay out of the trial figures as well as
the public ones, which is what you want when checking a change and not
measuring anything.

No person answers the human arm here. The script waits for the run to reach
"awaiting_approval", pauses for a fixed time, then sends the answer itself,
alternating approve and reject. The human arm's times in a trial therefore
show that the path works and how long the machinery takes. They say nothing
about how long a real person takes to decide.

A run that fails is reported as it happened. Nothing is deleted or rerun.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time

from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from trust_gap import situations  # noqa: E402

ARMS = ("auto", "human")
END_STATES = ("fixed", "timed_out", "error")


def invoke(client, name: str, payload: dict) -> dict:
    response = client.invoke(FunctionName=name, Payload=json.dumps(payload).encode())
    return json.loads(response["Payload"].read())


def get_run(table, run_id: str) -> dict:
    return table.get_item(Key={"pk": f"RUN#{run_id}"}, ConsistentRead=True).get("Item") or {}


def wait_for(table, run_id: str, states: tuple[str, ...], timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    row: dict = {}
    while time.monotonic() < deadline:
        row = get_run(table, run_id)
        if row.get("status") in states:
            break
        time.sleep(0.5)
    return row


def gap(row: dict, start: str, end: str) -> float | None:
    """Seconds between two stamped times on a row, or None if either is missing."""
    if f"{start}_ms" not in row or f"{end}_ms" not in row:
        return None
    return (int(row[f"{end}_ms"]) - int(row[f"{start}_ms"])) / 1000


def describe(values: list[float]) -> str:
    if not values:
        return "no values"
    return (
        f"n={len(values)}  median {statistics.median(values):.1f} s  "
        f"fastest {min(values):.1f} s  slowest {max(values):.1f} s"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--per-arm", type=int, default=10)
    parser.add_argument("--pause", type=float, default=5.0, help="seconds before the scripted answer")
    parser.add_argument("--project", default="trust-gap")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument(
        "--situation",
        choices=sorted(situations.BY_ID) + ["all"],
        help="set the runs in this situation, or go through all of them in order",
    )
    parser.add_argument(
        "--source",
        choices=("trial", "rehearsal"),
        default="trial",
        help="what the runs are filed under",
    )
    args = parser.parse_args()

    session = boto3.Session(region_name=args.region)
    functions = session.client("lambda")
    ec2 = session.client("ec2")
    table = session.resource("dynamodb").Table(f"{args.project}-runs")

    rows: list[dict] = []
    answers = 0

    for number in range(1, args.per_arm + 1):
        request = {"source": args.source}
        if args.situation == "all":
            request["situation"] = situations.SITUATIONS[(number - 1) % len(situations.SITUATIONS)]["id"]
        elif args.situation:
            request["situation"] = args.situation

        for arm in ARMS:
            started = invoke(functions, f"{args.project}-opener", {"arm": arm, **request})
            if started.get("status") != "open":
                print(f"{arm} {number:>2}: not started, opener said {started}")
                rows.append({"arm": arm, "status": f"not started: {started.get('status')}"})
                continue
            run_id = started["run_id"]

            if arm == "human":
                row = wait_for(table, run_id, ("awaiting_approval",) + END_STATES, 60)
                if row.get("status") == "awaiting_approval":
                    time.sleep(args.pause)
                    answer = "approve" if answers % 2 == 0 else "reject"
                    answers += 1
                    invoke(
                        functions,
                        f"{args.project}-decision",
                        {"run_id": run_id, "decision": answer},
                    )

            row = wait_for(table, run_id, END_STATES, 60)
            rows.append(row)
            print(
                f"{arm:<5} {number:>2}: {row.get('status', 'unknown'):<10}"
                f" door {str(row.get('door', '22')):<5}"
                f" notice {gap(row, 'opened_at', 'detected_at')}"
                f"  open to fixed {gap(row, 'opened_at', 'fixed_at')}"
                f"  {row.get('decision', '')}"
                f"  {row.get('situation_id', '')}"
            )
            time.sleep(2)

    print("\nResults")
    for arm in ARMS:
        mine = [row for row in rows if row.get("arm") == arm]
        fixed = [row for row in mine if row.get("status") == "fixed"]
        print(f"\n{arm} arm: {len(fixed)} of {len(mine)} fixed")
        print("  time to notice :", describe([g for r in fixed if (g := gap(r, "opened_at", "detected_at")) is not None]))
        if arm == "human":
            print("  answer to fixed:", describe([g for r in fixed if (g := gap(r, "decided_at", "fixed_at")) is not None]))
        else:
            print("  notice to fixed:", describe([g for r in fixed if (g := gap(r, "detected_at", "fixed_at")) is not None]))
        print("  open to fixed  :", describe([g for r in fixed if (g := gap(r, "opened_at", "fixed_at")) is not None]))

    notice = [g for r in rows if (g := gap(r, "opened_at", "detected_at")) is not None]
    print("\ntime to notice, both arms:", describe(notice))

    groups = ec2.describe_security_groups(
        Filters=[{"Name": "group-name", "Values": [f"{args.project}-{arm}" for arm in ARMS]}]
    )["SecurityGroups"]
    left_open = sum(len(group["IpPermissions"]) for group in groups)
    locks = sum(1 for arm in ARMS if table.get_item(Key={"pk": f"LOCK#{arm}"}).get("Item"))
    print(f"\ninbound rules left on the demo groups: {left_open}")
    print(f"locks left: {locks}")

    all_fixed = all(row.get("status") == "fixed" for row in rows)
    return 0 if all_fixed and left_open == 0 and locks == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
