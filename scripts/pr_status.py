#!/usr/bin/env python3
"""Print the state of many pull requests from one GraphQL request.

Usage: pr_status.py 1099-1134 1136 [--json] [--wait [--timeout SECONDS]]

A `gh pr view` per PR costs about a second each; one request here reads up to 50. Each line has
number, state, review decision, head SHA, CI state, checks that did not pass and title. `--json`
prints the raw fields instead, with the body and the base SHA. `--wait` asks again every
30 seconds until every open PR listed is settled, so one command follows a whole stack.

CI state is PASSED, FAILED or PENDING. GitHub creates a job only when the jobs it needs have
ended, so "no check is pending" can be true before the tests exist: a PR is PENDING until its
`Quality gate` check, which needs every other CI job, has completed, and no other check runs.

Exit status: 0 when every PR is PASSED, 1 when one is not, 2 when the request failed or a PR
does not exist. It only reads. Needs an authenticated `gh`.
"""

import argparse
import json
import subprocess
import sys
import time

BATCH = 50
FIELDS = """fragment F on PullRequest {
  number state title body url headRefOid baseRefOid headRefName baseRefName reviewDecision
  commits(last: 1) { nodes { commit { statusCheckRollup { state contexts(first: 100) {
    pageInfo { hasNextPage }
    nodes { __typename ... on CheckRun { name status conclusion }
            ... on StatusContext { context state } } } } } } }
}"""
PASSED = {"SUCCESS", "NEUTRAL", "SKIPPED"}
GATE = "Quality gate"
RETRIES = 5


class RequestFailed(Exception):
    pass


def numbers(values: list[str]) -> list[int]:
    found: dict[int, None] = {}
    for value in values:
        first, _, last = value.partition("-")
        span = range(int(first), int(last or first) + 1)
        if not span:
            raise ValueError(value)
        found.update(dict.fromkeys(span))
    return list(found)


def gh(*arguments: str) -> str:
    try:
        result = subprocess.run(["gh", *arguments], capture_output=True, text=True, check=False)
    except OSError as error:
        raise RequestFailed(str(error)) from error
    if result.returncode:
        raise RequestFailed(result.stderr.strip())
    return result.stdout


def fetch(owner: str, name: str, wanted: list[int]) -> list[dict]:
    pulls: list[dict] = []
    for start in range(0, len(wanted), BATCH):
        aliases = " ".join(
            f"p{number}: pullRequest(number: {number}) {{ ...F }}"
            for number in wanted[start : start + BATCH]
        )
        query = (
            "query($owner: String!, $name: String!) "
            f"{{ repository(owner: $owner, name: $name) {{ {aliases} }} }} {FIELDS}"
        )
        reply = gh(
            "api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}"
        )
        pulls += json.loads(reply)["data"]["repository"].values()
    for pull in pulls:
        rollup = pull.pop("commits")["nodes"][0]["commit"]["statusCheckRollup"]
        if rollup and rollup["contexts"]["pageInfo"]["hasNextPage"]:
            raise RequestFailed(f"#{pull['number']} has over 100 checks; use gh pr checks")
        pull["checks"] = [
            {"name": node["name"], "outcome": node["conclusion"] or "PENDING"}
            if node["__typename"] == "CheckRun"
            else {
                "name": node["context"],
                "outcome": "PENDING" if node["state"] == "EXPECTED" else node["state"],
            }
            for node in (rollup["contexts"]["nodes"] if rollup else [])
        ]
        outcomes = {check["outcome"] for check in pull["checks"]}
        if "PENDING" in outcomes or GATE not in {check["name"] for check in pull["checks"]}:
            pull["ci"] = "PENDING"
        else:
            pull["ci"] = "PASSED" if outcomes <= PASSED else "FAILED"
    return pulls


def fetch_patiently(owner: str, name: str, wanted: list[int]) -> list[dict]:
    """`fetch`, tried again after a failure, so a network error does not end a long wait."""
    for attempt in range(1, RETRIES):
        try:
            return fetch(owner, name, wanted)
        except RequestFailed as error:
            print(f"attempt {attempt} of {RETRIES}: {error}", file=sys.stderr, flush=True)
            time.sleep(10 * attempt)
    return fetch(owner, name, wanted)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pulls", nargs="+", help="PR numbers or ranges such as 1099-1134")
    parser.add_argument("--repo", help="OWNER/NAME (default: the current checkout's)")
    parser.add_argument("--json", action="store_true", help="print the raw fields")
    parser.add_argument("--wait", action="store_true", help="until every open PR is settled")
    parser.add_argument("--timeout", type=int, default=3600, help="seconds that --wait lasts")
    options = parser.parse_args()
    try:
        wanted = numbers(options.pulls)
    except ValueError:
        parser.error("a PR is a number or a range such as 1099-1134")
    if not wanted:
        parser.error("the range is empty")
    repo = options.repo or gh("repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")
    owner, _, name = repo.strip().partition("/")
    deadline = time.monotonic() + options.timeout
    pulls = fetch(owner, name, wanted)  # a wrong number fails at once, without retries
    while options.wait and time.monotonic() < deadline:
        pending = sum(pull["ci"] == "PENDING" and pull["state"] == "OPEN" for pull in pulls)
        if not pending:
            break
        print(f"{pending} of {len(pulls)} PRs are not settled", file=sys.stderr, flush=True)
        time.sleep(30)
        pulls = fetch_patiently(owner, name, wanted)
    if options.json:
        print(json.dumps(pulls, indent=2))
    else:
        for pull in pulls:
            row = (
                f"#{pull['number']}",
                pull["state"],
                pull["reviewDecision"] or "-",
                pull["headRefOid"][:8],
                pull["ci"],
                ",".join(
                    f"{check['name']}={check['outcome']}"
                    for check in pull["checks"]
                    if check["outcome"] not in PASSED
                )
                or "-",
                pull["title"],
            )
            print("\t".join(row))
    return 0 if all(pull["ci"] == "PASSED" for pull in pulls) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RequestFailed as error:
        print(f"gh failed: {error}", file=sys.stderr)
        sys.exit(2)
