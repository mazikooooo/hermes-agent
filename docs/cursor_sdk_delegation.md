# Cursor SDK Delegation

Hermes can use Cursor in two separate ways:

1. **Cursor provider / model routing** — Hermes calls `cursor-agent` as a model provider.
2. **Cursor SDK delegation** — Hermes gives a coding task to a Cursor agent that can work in a repository.

This document covers the second path.

## Scope

SDK delegation supports two explicit runtimes:

```text
local: Hermes → cursor_delegate_task → Cursor SDK local agent → target git workdir
cloud: Hermes → cursor_delegate_task → Cursor SDK cloud agent → GitHub repo/ref
```

Local runtime never commits, pushes, opens pull requests, restarts services, or changes approvals. It returns the Cursor run result plus git state so Hermes can inspect the diff and decide what to do next.

Cloud runtime is GitHub-backed. It requires an explicit `repo_url` and `starting_ref`. PR creation is opt-in via `auto_create_pr`; the default is `false`.

The delegated Cursor agent is not sandboxed from shell/git commands inside the chosen local workdir or cloud checkout. Treat returned diffs/results as untrusted until Hermes or a human reviews them.

## Requirements

Install/auth requirements differ from the CLI provider path:

- Python package: `cursor-sdk==0.1.7`
- Cursor API-key auth: `CURSOR_API_KEY`
- Local runtime: target workdir must be a git repository by default
- Cloud runtime: target GitHub repository/ref must be accessible to Cursor

The SDK does **not** use browser `cursor-agent login` credentials. Set:

```bash
export CURSOR_API_KEY=<cursor-api-key>
```

Hermes lazy-installs the SDK on first use when runtime lazy installs are enabled. Users who disable lazy installs can install explicitly:

```bash
pip install 'hermes-agent[cursor-sdk]'
# or
pip install cursor-sdk==0.1.7
```

## Tool

```text
cursor_delegate_task(
  goal,
  runtime?,
  workdir?,
  repo_url?,
  starting_ref?,
  context?,
  model?,
  mode?,
  allow_non_git?,
  auto_create_pr?
)
```

Defaults:

```text
runtime: local
model: composer-2.5
mode: agent
allow_non_git: false
auto_create_pr: false
```

Local example:

```text
cursor_delegate_task(
  goal="Implement X",
  workdir="/path/to/repo"
)
```

Cloud example:

```text
cursor_delegate_task(
  goal="Implement X on this branch",
  runtime="cloud",
  repo_url="https://github.com/org/repo",
  starting_ref="feature-branch",
  auto_create_pr=false
)
```

`mode="plan"` can be used for planning-style Cursor runs. `mode="agent"` may edit files. Hermes does not enforce read-only plan mode; that behavior is delegated to Cursor.

## Returned fields

Local runtime returns JSON with:

- `status`: Cursor run status or `error`
- `agent_id`
- `run_id`
- `result`: final assistant text
- `duration_ms`
- `model`
- `workdir`
- `git_head_before`
- `git_status_before`
- `git_status_after`
- `git_diff_stat`
- `modified_files`

Cloud runtime returns JSON with:

- `status`
- `agent_id`
- `run_id`
- `result`
- `duration_ms`
- `model`
- `git`: Cursor SDK git info string, when returned
- `repo_url`
- `starting_ref`
- `auto_create_pr`
- `skip_reviewer_request`

On failure it returns:

- `status: error`
- `error_code`
- `message` when available
- local git state when available

## Safety behavior

Fail-closed checks happen before SDK import/run:

- missing `CURSOR_API_KEY` → `missing_cursor_api_key`
- missing/non-directory local workdir → `workdir_not_found`
- `/` or home directory local workdir → `unsafe_workdir`
- non-git local workdir by default → `workdir_not_git_repo`
- missing cloud repo URL → `missing_repo_url`
- missing cloud starting ref → `missing_starting_ref`

Local runs capture pre/post git status. Hermes should review `modified_files` and `git_diff_stat` before claiming success or asking for commit/push GO.

Cloud runs may create remote commits on the selected ref. Use a disposable branch for smoke tests and keep `auto_create_pr=false` unless the user explicitly approves PR creation.
