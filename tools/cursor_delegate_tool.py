"""Cursor SDK delegation tool.

Side-effectful by design: Cursor receives a workspace path and may edit files.
The tool never commits or pushes; it returns final text plus git status/diff
summary so Hermes can inspect and decide next steps.
"""

from __future__ import annotations

import json
from typing import Any

from providers.cursor_sdk_delegate import run_cursor_sdk_cloud_task, run_cursor_sdk_local_task
from tools.registry import registry, tool_error


CURSOR_DELEGATE_TASK_SCHEMA = {
    "name": "cursor_delegate_task",
    "description": (
        "Delegate a coding task to Cursor through the Cursor SDK. Runtime 'local' "
        "edits an explicit git workdir. Runtime 'cloud' runs a Cursor cloud agent "
        "against an explicit repo_url + starting_ref. Requires CURSOR_API_KEY. "
        "This tool never commits/pushes locally or restarts services; cloud PR "
        "creation is opt-in via auto_create_pr."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal": {
                "type": "string",
                "description": "The coding task Cursor should perform.",
            },
            "workdir": {
                "type": "string",
                "description": "Local runtime only: absolute or relative path to the target git repository.",
            },
            "runtime": {
                "type": "string",
                "enum": ["local", "cloud"],
                "description": "Cursor SDK runtime. Defaults to local.",
            },
            "repo_url": {
                "type": "string",
                "description": "Cloud runtime only: GitHub repository URL.",
            },
            "starting_ref": {
                "type": "string",
                "description": "Cloud runtime only: branch/ref for Cursor cloud to start from.",
            },
            "context": {
                "type": "string",
                "description": "Extra instructions, constraints, test commands, or file paths.",
            },
            "model": {
                "type": "string",
                "description": "Cursor model id, default composer-2.5.",
            },
            "mode": {
                "type": "string",
                "enum": ["agent", "plan"],
                "description": "Cursor conversation mode. Use agent for edits, plan for read-only planning.",
            },
            "allow_non_git": {
                "type": "boolean",
                "description": "Allow non-git workdirs. Defaults false for safety.",
            },
            "auto_create_pr": {
                "type": "boolean",
                "description": "Cloud runtime only: allow Cursor to create a PR. Defaults false.",
            },
        },
        "required": ["goal"],
    },
}


def cursor_delegate_task_tool(
    goal: str,
    workdir: str | None = None,
    context: str | None = None,
    model: str = "composer-2.5",
    mode: str = "agent",
    allow_non_git: bool = False,
    runtime: str = "local",
    repo_url: str | None = None,
    starting_ref: str | None = None,
    auto_create_pr: bool = False,
) -> str:
    if not goal or not str(goal).strip():
        return tool_error("goal is required")
    runtime = runtime or "local"
    if runtime not in {"local", "cloud"}:
        return tool_error("runtime must be 'local' or 'cloud'")

    if runtime == "cloud":
        if not repo_url or not str(repo_url).strip():
            return tool_error("repo_url is required for cloud runtime")
        if not starting_ref or not str(starting_ref).strip():
            return tool_error("starting_ref is required for cloud runtime")
        result = run_cursor_sdk_cloud_task(
            goal=goal,
            repo_url=repo_url,
            starting_ref=starting_ref,
            context=context,
            model=model or "composer-2.5",
            mode=mode or "agent",
            auto_create_pr=bool(auto_create_pr),
        )
        return json.dumps(result, ensure_ascii=False, default=str)

    if not workdir or not str(workdir).strip():
        return tool_error("workdir is required for local runtime")

    result = run_cursor_sdk_local_task(
        goal=goal,
        workdir=workdir,
        context=context,
        model=model or "composer-2.5",
        mode=mode or "agent",
        allow_non_git=bool(allow_non_git),
    )
    return json.dumps(result, ensure_ascii=False, default=str)


def check_cursor_delegate_requirements() -> bool:
    # The tool should remain visible so it can return a useful missing-auth or
    # missing-SDK error at call time. Cursor SDK is lazy-installed on first use.
    return True


registry.register(
    name="cursor_delegate_task",
    toolset="delegation",
    schema=CURSOR_DELEGATE_TASK_SCHEMA,
    handler=lambda args, **kw: cursor_delegate_task_tool(
        goal=args.get("goal", ""),
        workdir=args.get("workdir"),
        context=args.get("context"),
        model=args.get("model") or "composer-2.5",
        mode=args.get("mode") or "agent",
        allow_non_git=bool(args.get("allow_non_git", False)),
        runtime=args.get("runtime") or "local",
        repo_url=args.get("repo_url"),
        starting_ref=args.get("starting_ref"),
        auto_create_pr=bool(args.get("auto_create_pr", False)),
    ),
    check_fn=check_cursor_delegate_requirements,
    requires_env=["CURSOR_API_KEY"],
    description="Delegate a local or cloud coding task to Cursor via Cursor SDK.",
    emoji="⌘",
)
