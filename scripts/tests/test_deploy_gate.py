from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import deploy_gate  # noqa: E402
from deploy_gate import Request, decide  # noqa: E402

RELEASE_CHECK = ROOT / "deploy" / "aws" / "release-commit.sh"
REPO = "acme/forecast_app"
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
}


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def commit(cwd: Path, name: str) -> str:
    (cwd / name).write_text(name)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", name)
    return git(cwd, "rev-parse", "HEAD")


class History:
    def __init__(self, tmp_path: Path) -> None:
        self.origin = tmp_path / "origin.git"
        author = tmp_path / "author"
        git(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(tmp_path, "clone", "-q", str(self.origin), str(author))
        git(author, "checkout", "-q", "-b", "main")
        self.older = commit(author, "first")
        self.tip = commit(author, "second")
        git(author, "push", "-q", "origin", "main")
        git(author, "checkout", "-q", "-b", "feature")
        self.unmerged = commit(author, "unreviewed")
        git(author, "push", "-q", "origin", "feature")

        self.checkout = tmp_path / "checkout"
        git(tmp_path, "clone", "-q", str(self.origin), str(self.checkout))


@pytest.fixture
def history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> History:
    built = History(tmp_path)
    monkeypatch.chdir(built.checkout)
    return built


def pushed(sha: str, **changes: str) -> Request:
    fields = {
        "event": "workflow_run",
        "repository": REPO,
        "run_conclusion": "success",
        "run_event": "push",
        "run_branch": "main",
        "run_repository": REPO,
        "run_sha": sha,
        **changes,
    }
    return Request(**fields)


def dispatched(ref: str = "", workflow_ref: str = "refs/heads/main") -> Request:
    return Request(
        event="workflow_dispatch",
        repository=REPO,
        workflow_ref=workflow_ref,
        requested_ref=ref,
    )


def judge(request: Request, ci_passed: bool = True) -> deploy_gate.Decision:
    return decide(
        request,
        deploy_gate.git_resolve(),
        deploy_gate.git_released("main"),
        lambda _sha: ci_passed,
    )


def test_a_green_push_to_main_ships_the_commit_ci_passed_on(history: History) -> None:
    decision = judge(pushed(history.tip))

    assert decision.ready
    assert decision.sha == history.tip


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        pytest.param({"run_conclusion": "failure"}, "concluded 'failure'", id="red CI"),
        pytest.param(
            {"run_event": "pull_request"}, "pull_request", id="pull request CI"
        ),
        pytest.param(
            {"run_event": "pull_request", "run_repository": "someone/fork"},
            "pull_request",
            id="fork pull request from a branch named main",
        ),
        pytest.param(
            {"run_repository": "someone/fork"}, "someone/fork", id="fork push"
        ),
        pytest.param({"run_branch": "feature"}, "'feature'", id="another branch"),
    ],
)
def test_ci_that_did_not_vet_main_never_deploys(
    history: History, changes: dict[str, str], why: str
) -> None:
    decision = judge(pushed(history.tip, **changes))

    assert not decision.ready
    assert why in decision.reason


def test_a_commit_outside_main_is_refused_even_when_ci_says_main(
    history: History,
) -> None:
    decision = judge(pushed(history.unmerged))

    assert not decision.ready
    assert "not in the history of 'main'" in decision.reason


def test_an_approved_manual_deploy_can_roll_back_to_an_older_release(
    history: History,
) -> None:
    decision = judge(dispatched(history.older))

    assert decision.ready
    assert decision.sha == history.older


def test_a_manual_deploy_without_a_ref_ships_the_tip_of_main(history: History) -> None:
    assert judge(dispatched()).sha == history.tip


@pytest.mark.parametrize(
    ("request_for", "why"),
    [
        pytest.param("unmerged", "not in the history", id="unmerged commit"),
        pytest.param("feature", "not in the history", id="unmerged branch"),
        pytest.param("main; reboot", "not a plain git ref", id="shell in the ref"),
        pytest.param("does-not-exist", "does not name a commit", id="unknown ref"),
    ],
)
def test_a_manual_deploy_of_anything_main_has_not_released_is_refused(
    history: History, request_for: str, why: str
) -> None:
    ref = history.unmerged if request_for == "unmerged" else request_for

    decision = judge(dispatched(ref))

    assert not decision.ready
    assert why in decision.reason


def test_a_manual_deploy_needs_green_ci_on_that_commit(history: History) -> None:
    decision = judge(dispatched(history.older), ci_passed=False)

    assert not decision.ready
    assert "CI has not passed" in decision.reason


def test_a_manual_run_started_from_another_branch_is_refused(history: History) -> None:
    decision = judge(dispatched(history.tip, workflow_ref="refs/heads/feature"))

    assert not decision.ready
    assert "from 'main' only" in decision.reason


def _ran(env: dict[str, str], tmp_path: Path) -> tuple[int, dict[str, str]]:
    output = tmp_path / "output"
    code = deploy_gate.main({**env, "GITHUB_OUTPUT": str(output)})
    pairs = [line.split("=", 1) for line in output.read_text().splitlines()]
    return code, dict(pairs)


def test_the_workflow_outputs_say_whether_to_deploy_and_what(
    history: History, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        deploy_gate, "github_ci_passed", lambda *_a, **_k: lambda _sha: True
    )
    base = {"REPOSITORY": REPO, "WORKFLOW_REF": "refs/heads/main"}

    code, outputs = _ran(
        {**base, "EVENT": "workflow_dispatch", "INPUT_REF": "main"}, tmp_path
    )
    assert (code, outputs) == (0, {"ready": "true", "ref": history.tip})

    code, outputs = _ran(
        {**base, "EVENT": "workflow_dispatch", "INPUT_REF": history.unmerged}, tmp_path
    )
    assert code == 1, "a refused manual request turns the run red"
    assert outputs["ready"] == "false"

    code, outputs = _ran(
        {
            **base,
            "EVENT": "workflow_run",
            "RUN_CONCLUSION": "failure",
            "RUN_SHA": history.tip,
        },
        tmp_path,
    )
    assert code == 0, "red CI is a reason to skip, not a failed deploy"
    assert outputs["ready"] == "false"


def test_ci_only_counts_when_it_ran_for_this_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sha = "a" * 40
    runs = {
        "workflow_runs": [
            {
                "head_sha": sha,
                "conclusion": "success",
                "head_repository": {"full_name": "x/fork"},
            }
        ]
    }
    monkeypatch.setattr(
        deploy_gate.urllib.request,
        "urlopen",
        lambda *_a, **_k: io.BytesIO(json.dumps(runs).encode()),
    )
    assert not deploy_gate.github_ci_passed(REPO, "main", "token")(sha)

    runs["workflow_runs"][0]["head_repository"] = {"full_name": REPO}
    assert deploy_gate.github_ci_passed(REPO, "main", "token")(sha)


def _on_the_box(history: History, ref: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(RELEASE_CHECK), ref],
        cwd=history.checkout,
        env=GIT_ENV,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("ref", ["main", "older"])
def test_the_instance_takes_a_commit_main_has_released(
    history: History, ref: str
) -> None:
    wanted = history.older if ref == "older" else history.tip

    done = _on_the_box(history, wanted if ref == "older" else ref)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == wanted


@pytest.mark.parametrize("ref", ["feature", "unmerged", "main;reboot", "-x", "a..b"])
def test_the_instance_refuses_what_main_has_not_released(
    history: History, ref: str
) -> None:
    done = _on_the_box(history, history.unmerged if ref == "unmerged" else ref)

    assert done.returncode != 0
    assert "Refusing" in done.stderr


def test_the_instance_check_works_from_a_shallow_checkout(
    history: History, tmp_path: Path
) -> None:
    shallow = tmp_path / "shallow"
    git(
        tmp_path,
        "clone",
        "-q",
        "--depth",
        "1",
        f"file://{history.origin}",
        str(shallow),
    )
    history.checkout = shallow

    done = _on_the_box(history, history.older)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == history.older
