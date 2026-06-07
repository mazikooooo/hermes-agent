"""Cursor SDK delegation helpers.

This module intentionally keeps Cursor SDK support out of core imports. The SDK
is optional, requires Cursor API-key auth, and can edit files in the target
workspace, so callers get a small fail-closed wrapper with explicit git-state
capture around every local run.
"""

from __future__ import annotations

import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Mapping


DEFAULT_MODEL = "composer-2.5"
DEFAULT_MODE = "agent"
_UNSAFE_GIT_ENV_VARS = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_NAMESPACE",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
}


def _clean_git_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in _UNSAFE_GIT_ENV_VARS}


@contextmanager
def _without_unsafe_git_env():
    saved = {key: os.environ.get(key) for key in _UNSAFE_GIT_ENV_VARS}
    try:
        for key in _UNSAFE_GIT_ENV_VARS:
            os.environ.pop(key, None)
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _safe_error_message(exc: Exception, api_key: str | None = None) -> str:
    message = str(exc)
    if api_key:
        message = message.replace(api_key, "[REDACTED]")
    return message


def _default_import_sdk() -> Any:
    try:
        from cursor_sdk import Agent, CloudAgentOptions, CloudRepository, LocalAgentOptions  # type: ignore
    except ModuleNotFoundError:
        from tools.lazy_deps import FeatureUnavailable, ensure

        try:
            ensure("tool.cursor_sdk", prompt=False)
            from cursor_sdk import Agent, CloudAgentOptions, CloudRepository, LocalAgentOptions  # type: ignore
        except FeatureUnavailable:
            raise
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Cursor SDK is not installed. Install with: pip install cursor-sdk==0.1.7"
            ) from exc
    return _SdkModule(
        Agent=Agent,
        LocalAgentOptions=LocalAgentOptions,
        CloudAgentOptions=CloudAgentOptions,
        CloudRepository=CloudRepository,
    )


class _SdkModule:
    def __init__(
        self,
        *,
        Agent: Any,
        LocalAgentOptions: Any,
        CloudAgentOptions: Any,
        CloudRepository: Any,
    ):
        self.Agent = Agent
        self.LocalAgentOptions = LocalAgentOptions
        self.CloudAgentOptions = CloudAgentOptions
        self.CloudRepository = CloudRepository


def _default_git_runner(args: list[str], cwd: Path) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=_clean_git_env(),
        check=False,
        text=True,
        capture_output=True,
        timeout=30,
    )
    if completed.returncode != 0:
        return completed.stderr or completed.stdout
    return completed.stdout


def _is_git_repo(path: Path) -> bool:
    completed = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=str(path),
        env=_clean_git_env(),
        check=False,
        text=True,
        capture_output=True,
        timeout=10,
    )
    return completed.returncode == 0 and completed.stdout.strip() == "true"


def _modified_files(status: str) -> list[str]:
    files: list[str] = []
    for line in status.splitlines():
        if not line.strip():
            continue
        candidate = line[3:] if len(line) > 3 else line.strip()
        if " -> " in candidate:
            candidate = candidate.rsplit(" -> ", 1)[1]
        candidate = candidate.strip()
        if candidate:
            files.append(candidate)
    return files


def _result_attr(result: Any, key: str, default: Any = None) -> Any:
    if isinstance(result, Mapping):
        return result.get(key, default)
    return getattr(result, key, default)


def _normalize_model(model: Any) -> Any:
    if isinstance(model, Mapping):
        return dict(model)
    if hasattr(model, "to_json"):
        return model.to_json()
    if hasattr(model, "id"):
        return {"id": getattr(model, "id")}
    return model


def _build_prompt(goal: str, context: str | None) -> str:
    prompt = goal.strip()
    if context and context.strip():
        prompt += "\n\nContext:\n" + context.strip()
    return prompt


def _validate_goal_mode_auth(
    *, goal: str, mode: str, api_key: str | None
) -> tuple[dict[str, Any] | None, str | None]:
    if not goal or not goal.strip():
        return {"status": "error", "error_code": "missing_goal", "modified_files": []}, None
    if mode not in {"agent", "plan"}:
        return {"status": "error", "error_code": "invalid_mode", "modified_files": []}, None
    resolved_api_key = api_key or os.environ.get("CURSOR_API_KEY")
    if not resolved_api_key:
        return (
            {
                "status": "error",
                "error_code": "missing_cursor_api_key",
                "message": "Set CURSOR_API_KEY to use Cursor SDK delegation.",
                "modified_files": [],
            },
            None,
        )
    return None, resolved_api_key


def _auth_source(api_key: str | None) -> str:
    return "argument" if api_key else "CURSOR_API_KEY"


def _cursor_sdk_trace(
    *,
    runtime: str,
    model: str,
    mode: str,
    auth_source: str,
    status: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    error_code: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    trace: dict[str, Any] = {
        "provider": "cursor",
        "route": "cursor-sdk",
        "runtime": runtime,
        "model": model,
        "mode": mode,
        "auth_source": auth_source,
    }
    if status is not None:
        trace["status"] = status
    if agent_id is not None:
        trace["agent_id"] = agent_id
    if run_id is not None:
        trace["run_id"] = run_id
    if error_code is not None:
        trace["error_code"] = error_code
    trace.update({k: v for k, v in extra.items() if v is not None})
    return trace


def _run_agent_and_wait(
    *,
    sdk: Any,
    model: str,
    api_key: str,
    goal: str,
    context: str | None,
    mode: str,
    create_options: dict[str, Any],
) -> tuple[Any, Any, Any]:
    agent = sdk.Agent.create(model=model, api_key=api_key, **create_options)
    try:
        run = agent.send(_build_prompt(goal, context), {"mode": mode})
        result = run.wait()
    finally:
        close = getattr(agent, "close", None)
        if callable(close):
            close()
    return agent, run, result


def run_cursor_sdk_local_task(
    *,
    goal: str,
    workdir: str,
    context: str | None = None,
    model: str = DEFAULT_MODEL,
    mode: str = DEFAULT_MODE,
    allow_non_git: bool = False,
    api_key: str | None = None,
    import_sdk: Callable[[], Any] | None = None,
    git_runner: Callable[[list[str], Path], str] | None = None,
) -> dict[str, Any]:
    """Run one local Cursor SDK agent task and return final text plus git state.

    The wrapper performs validation before importing the SDK so missing auth or
    unsafe workdirs fail without side effects.
    """
    error, resolved_api_key = _validate_goal_mode_auth(goal=goal, mode=mode, api_key=api_key)
    if error:
        return error
    assert resolved_api_key is not None
    auth_source = _auth_source(api_key)

    path = Path(workdir).expanduser().resolve()
    if not path.exists() or not path.is_dir():
        return {
            "status": "error",
            "error_code": "workdir_not_found",
            "workdir": str(path),
            "modified_files": [],
        }
    if path == Path(path.anchor) or path == Path.home().resolve():
        return {
            "status": "error",
            "error_code": "unsafe_workdir",
            "workdir": str(path),
            "modified_files": [],
        }
    if not allow_non_git and not _is_git_repo(path):
        return {
            "status": "error",
            "error_code": "workdir_not_git_repo",
            "workdir": str(path),
            "modified_files": [],
        }

    runner = git_runner or _default_git_runner
    before_head = runner(["rev-parse", "HEAD"], path)
    before_status = runner(["status", "--short"], path)

    try:
        with _without_unsafe_git_env():
            sdk = (import_sdk or _default_import_sdk)()
            agent, run, result = _run_agent_and_wait(
                sdk=sdk,
                model=model,
                api_key=resolved_api_key,
                goal=goal,
                context=context,
                mode=mode,
                create_options={"local": sdk.LocalAgentOptions(cwd=str(path))},
            )
    except Exception as exc:
        after_status = runner(["status", "--short"], path)
        return {
            "status": "error",
            "error_code": "cursor_sdk_run_failed",
            "message": _safe_error_message(exc, resolved_api_key),
            "workdir": str(path),
            "git_head_before": before_head.strip(),
            "git_status_before": before_status,
            "git_status_after": after_status,
            "modified_files": _modified_files(after_status),
            "trace": _cursor_sdk_trace(
                runtime="local",
                model=model,
                mode=mode,
                auth_source=auth_source,
                status="error",
                error_code="cursor_sdk_run_failed",
                workdir=str(path),
                git_head_before=before_head.strip(),
                git_status_before=before_status,
                git_status_after=after_status,
                modified_files=_modified_files(after_status),
            ),
        }

    after_status = runner(["status", "--short"], path)
    diff_stat = runner(["diff", "--stat"], path)
    result_status = _result_attr(result, "status", "finished")
    result_model = _normalize_model(_result_attr(result, "model"))
    agent_id = getattr(agent, "agent_id", getattr(run, "agent_id", None))
    run_id = _result_attr(result, "id", getattr(run, "id", None))
    modified_files = _modified_files(after_status)
    return {
        "status": result_status,
        "agent_id": agent_id,
        "run_id": run_id,
        "result": _result_attr(result, "result", ""),
        "duration_ms": _result_attr(result, "duration_ms", _result_attr(result, "durationMs")),
        "model": result_model,
        "git": _result_attr(result, "git"),
        "workdir": str(path),
        "git_head_before": before_head.strip(),
        "git_status_before": before_status,
        "git_status_after": after_status,
        "git_diff_stat": diff_stat,
        "modified_files": modified_files,
        "trace": _cursor_sdk_trace(
            runtime="local",
            model=model,
            mode=mode,
            auth_source=auth_source,
            status=result_status,
            agent_id=agent_id,
            run_id=run_id,
            workdir=str(path),
            git_head_before=before_head.strip(),
            git_status_before=before_status,
            git_status_after=after_status,
            git_diff_stat=diff_stat,
            modified_files=modified_files,
        ),
    }


def run_cursor_sdk_cloud_task(
    *,
    goal: str,
    repo_url: str,
    starting_ref: str,
    context: str | None = None,
    model: str = DEFAULT_MODEL,
    mode: str = DEFAULT_MODE,
    auto_create_pr: bool = False,
    skip_reviewer_request: bool = True,
    api_key: str | None = None,
    import_sdk: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Run one Cursor SDK cloud agent task against a GitHub-backed repository.

    Cloud mode is intentionally explicit: callers must pass repo_url and
    starting_ref, and PR creation stays opt-in via auto_create_pr.
    """
    error, resolved_api_key = _validate_goal_mode_auth(goal=goal, mode=mode, api_key=api_key)
    if error:
        return error
    assert resolved_api_key is not None
    auth_source = _auth_source(api_key)

    if not repo_url or not repo_url.strip():
        return {"status": "error", "error_code": "missing_repo_url", "modified_files": []}
    if not starting_ref or not starting_ref.strip():
        return {"status": "error", "error_code": "missing_starting_ref", "modified_files": []}

    try:
        with _without_unsafe_git_env():
            sdk = (import_sdk or _default_import_sdk)()
            cloud_options = sdk.CloudAgentOptions(
                repos=[
                    sdk.CloudRepository(
                        url=repo_url.strip(),
                        starting_ref=starting_ref.strip(),
                    )
                ],
                auto_create_pr=auto_create_pr,
                skip_reviewer_request=skip_reviewer_request,
            )
            agent, run, result = _run_agent_and_wait(
                sdk=sdk,
                model=model,
                api_key=resolved_api_key,
                goal=goal,
                context=context,
                mode=mode,
                create_options={"cloud": cloud_options},
            )
    except Exception as exc:
        return {
            "status": "error",
            "error_code": "cursor_sdk_cloud_run_failed",
            "message": _safe_error_message(exc, resolved_api_key),
            "repo_url": repo_url,
            "starting_ref": starting_ref,
            "modified_files": [],
            "trace": _cursor_sdk_trace(
                runtime="cloud",
                model=model,
                mode=mode,
                auth_source=auth_source,
                status="error",
                error_code="cursor_sdk_cloud_run_failed",
                repo_url=repo_url,
                starting_ref=starting_ref,
                auto_create_pr=auto_create_pr,
                skip_reviewer_request=skip_reviewer_request,
            ),
        }

    git_info = _result_attr(result, "git")
    result_status = _result_attr(result, "status", "finished")
    agent_id = getattr(agent, "agent_id", getattr(run, "agent_id", None))
    run_id = _result_attr(result, "id", getattr(run, "id", None))
    return {
        "status": result_status,
        "agent_id": agent_id,
        "run_id": run_id,
        "result": _result_attr(result, "result", ""),
        "duration_ms": _result_attr(result, "duration_ms", _result_attr(result, "durationMs")),
        "model": _normalize_model(_result_attr(result, "model")),
        "git": str(git_info) if git_info is not None else None,
        "repo_url": repo_url,
        "starting_ref": starting_ref,
        "auto_create_pr": auto_create_pr,
        "skip_reviewer_request": skip_reviewer_request,
        "modified_files": [],
        "trace": _cursor_sdk_trace(
            runtime="cloud",
            model=model,
            mode=mode,
            auth_source=auth_source,
            status=result_status,
            agent_id=agent_id,
            run_id=run_id,
            repo_url=repo_url,
            starting_ref=starting_ref,
            auto_create_pr=auto_create_pr,
            skip_reviewer_request=skip_reviewer_request,
            git=str(git_info) if git_info is not None else None,
        ),
    }
