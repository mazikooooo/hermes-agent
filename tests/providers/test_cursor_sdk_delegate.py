from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest


@dataclass
class FakeRunResult:
    id: str = "run-123"
    status: str = "finished"
    result: str = "done"
    duration_ms: int = 42
    model: object = None
    git: object = None


class FakeRun:
    id = "run-123"
    agent_id = "agent-123"

    def __init__(self):
        self.wait_called = False

    def wait(self):
        self.wait_called = True
        return FakeRunResult(model={"id": "composer-2.5"}, git={"branches": []})


class FakeAgentInstance:
    agent_id = "agent-123"

    def __init__(self):
        self.sent = []
        self.closed = False
        self.run = FakeRun()

    def send(self, message, options=None):
        self.sent.append((message, options))
        return self.run

    def close(self):
        self.closed = True


class FakeAgentFactory:
    def __init__(self):
        self.created = []
        self.git_env_seen = []
        self.instance = FakeAgentInstance()

    def create(self, **kwargs):
        self.created.append(kwargs)
        self.git_env_seen.append({key: os.environ.get(key) for key in ("GIT_DIR", "GIT_WORK_TREE")})
        return self.instance


class FakeLocalAgentOptions:
    def __init__(self, cwd):
        self.cwd = cwd


class FakeCloudRepository:
    def __init__(self, url, starting_ref=None):
        self.url = url
        self.starting_ref = starting_ref


class FakeCloudAgentOptions:
    def __init__(self, repos=None, auto_create_pr=None, skip_reviewer_request=None):
        self.repos = repos or []
        self.auto_create_pr = auto_create_pr
        self.skip_reviewer_request = skip_reviewer_request


class FakeSdk:
    def __init__(self):
        self.Agent = FakeAgentFactory()
        self.LocalAgentOptions = FakeLocalAgentOptions
        self.CloudAgentOptions = FakeCloudAgentOptions
        self.CloudRepository = FakeCloudRepository


class FailingAgentInstance(FakeAgentInstance):
    def __init__(self, message):
        super().__init__()
        self.message = message

    def send(self, message, options=None):
        raise RuntimeError(self.message)


class FailingSdk(FakeSdk):
    def __init__(self, message):
        super().__init__()
        self.Agent.instance = FailingAgentInstance(message)


def init_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    (repo / "README.md").write_text("# test\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return repo


def test_missing_cursor_api_key_fails_closed_before_importing_sdk(tmp_path, monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_local_task

    repo = init_git_repo(tmp_path)
    monkeypatch.delenv("CURSOR_API_KEY", raising=False)

    def import_sdk():  # pragma: no cover - should not be called
        raise AssertionError("SDK import should not run without auth")

    result = run_cursor_sdk_local_task(
        goal="summarize repo",
        workdir=str(repo),
        import_sdk=import_sdk,
    )

    assert result["status"] == "error"
    assert result["error_code"] == "missing_cursor_api_key"
    assert result["modified_files"] == []


def test_rejects_non_git_workdir_by_default(tmp_path, monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_local_task

    workdir = tmp_path / "not-a-repo"
    workdir.mkdir()
    monkeypatch.setenv("CURSOR_API_KEY", "crsr_test")

    result = run_cursor_sdk_local_task(
        goal="change files",
        workdir=str(workdir),
        import_sdk=lambda: FakeSdk(),
    )

    assert result["status"] == "error"
    assert result["error_code"] == "workdir_not_git_repo"


def test_rejects_fake_dot_git_directory_before_importing_sdk(tmp_path, monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_local_task

    workdir = tmp_path / "fake-repo"
    workdir.mkdir()
    (workdir / ".git").mkdir()
    monkeypatch.setenv("CURSOR_API_KEY", "crsr_test")
    import_called = False

    def import_sdk():  # pragma: no cover - should not be called
        nonlocal import_called
        import_called = True
        return FakeSdk()

    result = run_cursor_sdk_local_task(
        goal="change files",
        workdir=str(workdir),
        import_sdk=import_sdk,
    )

    assert result["status"] == "error"
    assert result["error_code"] == "workdir_not_git_repo"
    assert import_called is False


def test_rejects_git_env_spoofed_workdir_before_importing_sdk(tmp_path, monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_local_task

    real_repo = init_git_repo(tmp_path)
    fake_workdir = tmp_path / "fake-worktree"
    fake_workdir.mkdir()
    monkeypatch.setenv("CURSOR_API_KEY", "crsr_test")
    monkeypatch.setenv("GIT_DIR", str(real_repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(fake_workdir))
    import_called = False

    def import_sdk():  # pragma: no cover - should not be called
        nonlocal import_called
        import_called = True
        return FakeSdk()

    result = run_cursor_sdk_local_task(
        goal="change files",
        workdir=str(fake_workdir),
        import_sdk=import_sdk,
    )

    assert result["status"] == "error"
    assert result["error_code"] == "workdir_not_git_repo"
    assert import_called is False


def test_local_sdk_delegate_runs_agent_and_returns_git_state(tmp_path, monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_local_task

    repo = init_git_repo(tmp_path)
    monkeypatch.setenv("CURSOR_API_KEY", "crsr_test")
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    fake_sdk = FakeSdk()
    commands = []

    def git_runner(args, cwd):
        commands.append((tuple(args), str(cwd)))
        if args == ["status", "--short"]:
            return " M file.py\n"
        if args == ["diff", "--stat"]:
            return " file.py | 2 ++\n"
        if args == ["rev-parse", "HEAD"]:
            return "abc123\n"
        raise AssertionError(args)

    result = run_cursor_sdk_local_task(
        goal="Implement the feature",
        context="Use TDD.",
        workdir=str(repo),
        model="composer-2.5",
        mode="agent",
        import_sdk=lambda: fake_sdk,
        git_runner=git_runner,
    )

    assert result["status"] == "finished"
    assert result["agent_id"] == "agent-123"
    assert result["run_id"] == "run-123"
    assert result["result"] == "done"
    assert result["modified_files"] == ["file.py"]
    assert result["git_status_before"] == " M file.py\n"
    assert result["git_status_after"] == " M file.py\n"
    assert result["git_diff_stat"] == " file.py | 2 ++\n"
    trace = result["trace"]
    assert trace["provider"] == "cursor"
    assert trace["route"] == "cursor-sdk"
    assert trace["runtime"] == "local"
    assert trace["auth_source"] == "CURSOR_API_KEY"
    assert trace["model"] == "composer-2.5"
    assert trace["mode"] == "agent"
    assert trace["agent_id"] == "agent-123"
    assert trace["run_id"] == "run-123"
    assert trace["workdir"] == str(repo.resolve())
    assert trace["git_head_before"] == "abc123"
    assert trace["modified_files"] == ["file.py"]
    assert "crsr_test" not in str(trace)
    assert fake_sdk.Agent.created[0]["api_key"] == "crsr_test"
    assert fake_sdk.Agent.created[0]["model"] == "composer-2.5"
    assert fake_sdk.Agent.created[0]["local"].cwd == str(repo.resolve())
    assert fake_sdk.Agent.instance.sent == [("Implement the feature\n\nContext:\nUse TDD.", {"mode": "agent"})]
    assert fake_sdk.Agent.instance.closed is True
    assert fake_sdk.Agent.git_env_seen == [{"GIT_DIR": None, "GIT_WORK_TREE": None}]
    assert (("rev-parse", "HEAD"), str(repo.resolve())) in commands


def test_cloud_sdk_delegate_runs_agent_with_cloud_options(monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_cloud_task

    monkeypatch.setenv("CURSOR_API_KEY", "crsr_test")
    monkeypatch.setenv("GIT_DIR", "/tmp/spoofed-git-dir")
    fake_sdk = FakeSdk()

    result = run_cursor_sdk_cloud_task(
        goal="Do cloud work",
        context="Use the disposable branch only.",
        repo_url="https://github.com/example/repo",
        starting_ref="cursor-smoke",
        model="composer-2.5",
        mode="agent",
        auto_create_pr=False,
        import_sdk=lambda: fake_sdk,
    )

    assert result["status"] == "finished"
    assert result["agent_id"] == "agent-123"
    assert result["repo_url"] == "https://github.com/example/repo"
    assert result["starting_ref"] == "cursor-smoke"
    assert result["auto_create_pr"] is False
    trace = result["trace"]
    assert trace["provider"] == "cursor"
    assert trace["route"] == "cursor-sdk"
    assert trace["runtime"] == "cloud"
    assert trace["auth_source"] == "CURSOR_API_KEY"
    assert trace["model"] == "composer-2.5"
    assert trace["mode"] == "agent"
    assert trace["agent_id"] == "agent-123"
    assert trace["run_id"] == "run-123"
    assert trace["repo_url"] == "https://github.com/example/repo"
    assert trace["starting_ref"] == "cursor-smoke"
    assert trace["auto_create_pr"] is False
    assert "crsr_test" not in str(trace)
    assert fake_sdk.Agent.created[0]["api_key"] == "crsr_test"
    assert fake_sdk.Agent.created[0]["model"] == "composer-2.5"
    cloud = fake_sdk.Agent.created[0]["cloud"]
    assert cloud.auto_create_pr is False
    assert cloud.skip_reviewer_request is True
    assert cloud.repos[0].url == "https://github.com/example/repo"
    assert cloud.repos[0].starting_ref == "cursor-smoke"
    assert fake_sdk.Agent.instance.sent == [("Do cloud work\n\nContext:\nUse the disposable branch only.", {"mode": "agent"})]
    assert fake_sdk.Agent.git_env_seen == [{"GIT_DIR": None, "GIT_WORK_TREE": None}]


def test_cloud_sdk_delegate_redacts_api_key_on_failure(monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_cloud_task

    api_key = "crsr_secret_test_key"
    monkeypatch.setenv("CURSOR_API_KEY", api_key)

    result = run_cursor_sdk_cloud_task(
        goal="Do cloud work",
        repo_url="https://github.com/example/repo",
        starting_ref="cursor-smoke",
        import_sdk=lambda: FailingSdk(f"boom {api_key}"),
    )

    assert result["status"] == "error"
    assert result["error_code"] == "cursor_sdk_cloud_run_failed"
    assert api_key not in result["message"]
    assert "[REDACTED]" in result["message"]
    trace = result["trace"]
    assert trace["route"] == "cursor-sdk"
    assert trace["runtime"] == "cloud"
    assert trace["status"] == "error"
    assert trace["error_code"] == "cursor_sdk_cloud_run_failed"
    assert trace["auth_source"] == "CURSOR_API_KEY"
    assert api_key not in str(trace)


def test_cloud_sdk_delegate_passes_through_auto_create_pr(monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_cloud_task

    monkeypatch.setenv("CURSOR_API_KEY", "crsr_test")
    fake_sdk = FakeSdk()

    result = run_cursor_sdk_cloud_task(
        goal="Do cloud work",
        repo_url="https://github.com/example/repo",
        starting_ref="cursor-smoke",
        auto_create_pr=True,
        import_sdk=lambda: fake_sdk,
    )

    assert result["status"] == "finished"
    assert result["auto_create_pr"] is True
    assert fake_sdk.Agent.created[0]["cloud"].auto_create_pr is True


def test_cloud_sdk_delegate_requires_repo_and_ref_before_importing_sdk(monkeypatch):
    from providers.cursor_sdk_delegate import run_cursor_sdk_cloud_task

    monkeypatch.setenv("CURSOR_API_KEY", "crsr_test")
    import_called = False

    def import_sdk():  # pragma: no cover - should not be called
        nonlocal import_called
        import_called = True
        return FakeSdk()

    result = run_cursor_sdk_cloud_task(
        goal="Do cloud work",
        repo_url="https://github.com/example/repo",
        starting_ref="",
        import_sdk=import_sdk,
    )

    assert result["status"] == "error"
    assert result["error_code"] == "missing_starting_ref"
    assert import_called is False


def test_cursor_delegate_tool_returns_json(monkeypatch, tmp_path):
    from tools import cursor_delegate_tool

    repo = init_git_repo(tmp_path)

    def fake_local_runner(**kwargs):
        assert kwargs["goal"] == "Do work"
        assert kwargs["workdir"] == str(repo)
        return {"status": "finished", "result": "local ok"}

    def fake_cloud_runner(**kwargs):
        assert kwargs["goal"] == "Do cloud work"
        assert kwargs["repo_url"] == "https://github.com/example/repo"
        assert kwargs["starting_ref"] == "cursor-smoke"
        assert kwargs["auto_create_pr"] is False
        return {"status": "finished", "result": "cloud ok"}

    monkeypatch.setattr(cursor_delegate_tool, "run_cursor_sdk_local_task", fake_local_runner)
    monkeypatch.setattr(cursor_delegate_tool, "run_cursor_sdk_cloud_task", fake_cloud_runner)
    local_payload = cursor_delegate_tool.cursor_delegate_task_tool(
        goal="Do work",
        workdir=str(repo),
    )
    cloud_payload = cursor_delegate_tool.cursor_delegate_task_tool(
        goal="Do cloud work",
        runtime="cloud",
        repo_url="https://github.com/example/repo",
        starting_ref="cursor-smoke",
    )

    assert json.loads(local_payload) == {"status": "finished", "result": "local ok"}
    assert json.loads(cloud_payload) == {"status": "finished", "result": "cloud ok"}


def test_cursor_delegate_tool_registers_in_delegation_toolset():
    import tools.cursor_delegate_tool  # noqa: F401
    from tools.registry import registry

    entry = registry.get_entry("cursor_delegate_task")

    assert entry is not None
    assert entry.toolset == "delegation"
    assert entry.requires_env == ["CURSOR_API_KEY"]
    assert "cursor_delegate_task" in registry.get_tool_names_for_toolset("delegation")
