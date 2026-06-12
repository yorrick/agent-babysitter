# Agent Babysitter

Deterministic action-required detection for terminal AI coding agents.

Agent Babysitter watches terminal AI coding agents while they work. It turns
agent lifecycle signals into a small local event stream, then runs notification
actions when a session genuinely needs human attention. The first adapter
targets Claude Code hooks. The project is structured so additional adapters,
such as Codex session monitoring, can emit the same event shape later.

This is a monitor and notification layer. It does not send prompts, choose
answers, approve permissions, or drive workflow commands.

## Why This Exists

Terminal agents often pause for different reasons:

- a turn finished and no background work remains
- a permission dialog is waiting
- a structured question is waiting
- a background monitor or queued task can still wake the session
- a task failed before reaching a clean idle state

Naive "the prompt is visible" checks produce false positives. Naive "no output
for N seconds" checks produce false negatives. This repo favors explicit runtime
signals, transcript inspection, and append-only logs so downstream tools can make
decisions from a stable local state file.

## Current Status

Supported today:

- Claude Code hook adapter
- macOS notification action
- tmux/iTerm2 metadata enrichment when available
- transcript parsing for Claude Code Monitor tasks and queued task notifications
- CLI commands to inspect, watch, or wait for actionable states

Planned shape:

- additional adapters that emit the same `agent-babysitter/v1` event model
- optional notification actions for other platforms

Out of scope:

- auto-answering questions
- approving permissions
- typing into agent sessions
- workflow-specific automation

## Repository Layout

```text
hooks/
  claude_action_monitor.py      # Claude Code hook adapter and CLI
actions.d/
  10-macos-notify.py            # macOS notification action
examples/
  claude-settings.snippet.json  # example Claude Code hook configuration
```

## Event Model

The monitor writes normalized JSON events to:

```text
<monitor-dir>/events.jsonl
<monitor-dir>/state.json
```

Each event has a stable high-level shape:

```json
{
  "schema": "claude-action-monitor/v1",
  "timestamp": "2026-06-12T19:00:00.000Z",
  "action_required": true,
  "reason": "main_turn_finished_idle",
  "deterministic": true,
  "summary": "Main Claude turn finished with no background tasks and no session crons.",
  "repo_root": "/path/to/repo",
  "git_branch": "main",
  "tmux_target": "project:0.0",
  "tmux_pane": "%327",
  "tmux_client_tty": "/dev/ttys015",
  "terminal": {
    "app": "iTerm2",
    "window_id": "101831",
    "tty": "/dev/ttys015"
  }
}
```

The current Claude adapter uses `claude-action-monitor/v1` as its schema name.
Future non-Claude adapters should preserve the same top-level fields and may use
their own adapter-specific schema names.

## Claude Code Signals

The Claude Code adapter marks `action_required: true` for:

- `PreToolUse` for `AskUserQuestion`
- `PreToolUse` for `ExitPlanMode`
- `PermissionRequest`
- `Elicitation`
- `StopFailure`
- `Notification` with `idle_prompt`, `permission_prompt`, or `elicitation_dialog`
- `Stop` with all of these true:
  - `background_tasks: []`
  - `session_crons: []`
  - no open Monitor tasks found in the transcript
  - no queued task notifications found in the transcript

For `Stop` and `Notification: idle_prompt`, the adapter parses the Claude
transcript to suppress false positives when Claude can still wake itself through:

- open Monitor tasks created by Claude Code's `Monitor` tool
- queued `<task-notification>` entries that have not been consumed yet

The adapter does not infer action from plain assistant prose.

## Install

Requirements:

- Python 3.11+
- `uv`
- Claude Code hooks
- macOS only for the included notification action

Clone or copy the repo, then install the hook and notifier:

```bash
mkdir -p ~/.claude/action-monitor/actions.d ~/.claude/hooks
cp hooks/claude_action_monitor.py ~/.claude/hooks/
cp actions.d/10-macos-notify.py ~/.claude/action-monitor/actions.d/
chmod +x ~/.claude/hooks/claude_action_monitor.py
chmod +x ~/.claude/action-monitor/actions.d/10-macos-notify.py
```

Add the hook command to the Claude Code events you want to monitor:

```bash
CLAUDE_ACTION_MONITOR_DIR=$HOME/.claude/action-monitor \
CLAUDE_ACTION_MONITOR_LABEL=global \
uv --quiet run --script $HOME/.claude/hooks/claude_action_monitor.py hook
```

Recommended Claude Code hook events:

- `Notification`
- `PreToolUse` with matcher `AskUserQuestion|ExitPlanMode`
- `Stop`
- `StopFailure`
- `PermissionRequest`
- `Elicitation`

Install globally rather than per project if you want coverage when Claude moves
between repos and Claude-managed worktrees.

## Commands

Show the latest state:

```bash
uv --quiet run --script hooks/claude_action_monitor.py \
  status --monitor-dir ~/.claude/action-monitor
```

Exit `10` when the latest state requires action:

```bash
uv --quiet run --script hooks/claude_action_monitor.py \
  status --exit-code --monitor-dir ~/.claude/action-monitor
```

Watch new actionable events:

```bash
uv --quiet run --script hooks/claude_action_monitor.py \
  watch --monitor-dir ~/.claude/action-monitor
```

Wait for the next actionable event and print JSON:

```bash
uv --quiet run --script hooks/claude_action_monitor.py \
  wait --json --monitor-dir ~/.claude/action-monitor
```

## Action Scripts

Executable files in `<monitor-dir>/actions.d/` run only when
`action_required` is true. Non-executable files are ignored.

Each action receives the normalized event JSON on stdin.

The included action:

```text
actions.d/10-macos-notify.py
```

uses `afplay` and `osascript` to play a louder local sound and display a macOS
notification.

## Safety

This repo intentionally separates detection from automation. The monitor can
tell another tool that attention is needed, but the included code does not act
inside the agent session.

That boundary keeps the core system useful for public reuse: notification,
dashboards, polling, logs, and integrations can all consume the same event
stream without inheriting workflow-specific behavior.

## License

MIT. See [LICENSE](LICENSE).
