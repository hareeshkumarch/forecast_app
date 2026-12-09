#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

FULL_SHA = re.compile(r"[0-9a-f]{40}")
PLAIN_REF = re.compile(r"(?!-)(?!.*\.\.)[A-Za-z0-9._/-]+")


@dataclass(frozen=True)
class Decision:
    ready: bool
    sha: str = ""
    reason: str = ""


@dataclass(frozen=True)
class Request:
    event: str
    repository: str
    release_branch: str = "main"
    workflow_ref: str = ""
    run_conclusion: str = ""
    run_event: str = ""
    run_branch: str = ""
    run_repository: str = ""
    run_sha: str = ""
    requested_ref: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Request:
        return cls(
            event=env.get("EVENT", ""),
            repository=env.get("REPOSITORY", ""),
            release_branch=env.get("RELEASE_BRANCH") or "main",
            workflow_ref=env.get("WORKFLOW_REF", ""),
            run_conclusion=env.get("RUN_CONCLUSION", ""),
            run_event=env.get("RUN_EVENT", ""),
            run_branch=env.get("RUN_BRANCH", ""),
            run_repository=env.get("RUN_REPOSITORY", ""),
            run_sha=env.get("RUN_SHA", ""),
            requested_ref=env.get("INPUT_REF", ""),
        )


def _refuse(reason: str) -> Decision:
    return Decision(ready=False, reason=reason)


def decide(
    request: Request,
    resolve: Callable[[str], str | None],
    released: Callable[[str], bool],
    ci_passed: Callable[[str], bool],
) -> Decision:
    branch = request.release_branch

    if request.event == "workflow_run":
        if request.run_conclusion != "success":
            return _refuse(f"CI concluded '{request.run_conclusion}'.")
        if request.run_event != "push":
            return _refuse(
                f"CI ran for a {request.run_event or 'unknown'} event, not a push."
            )
        if request.run_repository != request.repository:
            return _refuse(
                f"CI ran on {request.run_repository or 'an unknown repository'}."
            )
        if request.run_branch != branch:
            return _refuse(f"CI ran on '{request.run_branch}', not '{branch}'.")
        candidate = request.run_sha
    elif request.event == "workflow_dispatch":
        if request.workflow_ref != f"refs/heads/{branch}":
            return _refuse(
                f"Manual deploys run from '{branch}' only, not {request.workflow_ref}."
            )
        ref = request.requested_ref or branch
        if not PLAIN_REF.fullmatch(ref):
            return _refuse(f"'{ref}' is not a plain git ref.")
        candidate = resolve(ref) or ""
        if not candidate:
            return _refuse(f"'{ref}' does not name a commit in this repository.")
    else:
        return _refuse(f"'{request.event}' never deploys.")

    if not FULL_SHA.fullmatch(candidate):
        return _refuse(f"'{candidate}' is not a full commit id.")
    if not released(candidate):
        return _refuse(f"{candidate} is not in the history of '{branch}'.")
    if request.event == "workflow_dispatch" and not ci_passed(candidate):
        return _refuse(f"CI has not passed for {candidate} on a push to '{branch}'.")
    return Decision(ready=True, sha=candidate)


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def git_resolve() -> Callable[[str], str | None]:
    def resolve(ref: str) -> str | None:
        for name in (f"refs/remotes/origin/{ref}", ref):
            found = _git("rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
            if found.returncode == 0:
                return found.stdout.strip()
        return None

    return resolve


def git_released(release_branch: str) -> Callable[[str], bool]:
    def released(sha: str) -> bool:
        tip = f"refs/remotes/origin/{release_branch}"
        return _git("merge-base", "--is-ancestor", sha, tip).returncode == 0

    return released


def github_ci_passed(
    repository: str, release_branch: str, token: str, workflow: str = "ci.yml"
) -> Callable[[str], bool]:
    def ci_passed(sha: str) -> bool:
        query = urllib.parse.urlencode(
            {
                "head_sha": sha,
                "event": "push",
                "branch": release_branch,
                "status": "success",
                "per_page": "1",
            }
        )
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repository}/actions/workflows/{workflow}/runs?{query}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            runs = json.load(response).get("workflow_runs", [])
        return any(
            run.get("head_sha") == sha
            and run.get("conclusion") == "success"
            and (run.get("head_repository") or {}).get("full_name") == repository
            for run in runs
        )

    return ci_passed


def _write(path: str | None, lines: list[str]) -> None:
    if path:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write("".join(f"{line}\n" for line in lines))


def main(env: Mapping[str, str]) -> int:
    request = Request.from_env(env)
    decision = decide(
        request,
        git_resolve(),
        git_released(request.release_branch),
        github_ci_passed(
            request.repository, request.release_branch, env.get("GITHUB_TOKEN", "")
        ),
    )

    _write(
        env.get("GITHUB_OUTPUT"),
        [f"ready={str(decision.ready).lower()}", f"ref={decision.sha}"],
    )
    if decision.ready:
        print(f"Deploying {decision.sha}")
        _write(env.get("GITHUB_STEP_SUMMARY"), [f"Deploying `{decision.sha}`."])
        return 0

    print(f"Not deploying: {decision.reason}")
    _write(env.get("GITHUB_STEP_SUMMARY"), ["### Not deploying", "", decision.reason])
    return 1 if request.event == "workflow_dispatch" else 0


if __name__ == "__main__":
    sys.exit(main(os.environ))
