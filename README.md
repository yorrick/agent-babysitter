# Claude Action Monitor

Deterministic Claude Code action detection and notification hooks.

This repo contains only the core monitoring and notification system:

- `hooks/claude_action_monitor.py` normalizes Claude Code hook payloads into an event stream.
- `actions.d/10-macos-notify.py` plays a sound and displays a macOS notification for actionable states.

It does not include workflow-driving or command-sending logic.

## What It Detects

The monitor marks `action_required: true` for states where Claude Code needs human attention:

- `PreToolUse` for `AskUserQuestion`
- `PreToolUse` for `ExitPlanMode`
- `PermissionRequest`
- `Elicitation`
- `StopFailure`
- `Notification` with `idle_prompt`, `permission_prompt`, or `elicitation_dialog`
- `Stop` with `background_tasks: []`, `session_crons: []`, no open Monitor tasks, and no queued task notifications

For `Stop` and `Notification: idle_prompt`, the hook also parses the Claude transcript for:

- open Monitor tasks created by Claude Code's `Monitor` tool
- queued `<task-notification>` entries that have not been consumed yet

If either is present, the event is recorded as non-actionable because Claude can still wake itself.

## Event Data

Each normalized event is written to:

```text
<monitor-dir>/events.jsonl
<monitor-dir>/state.json
```

Action scripts in `<monitor-dir>/actions.d/` receive the normalized event JSON on stdin.

Each event includes repo, tmux, and terminal metadata when available:

```json
{
  "action_required": true,
  "reason": "main_turn_finished_idle",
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

## Install

Choose a monitor directory:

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

Install globally rather than per project if you want coverage when Claude moves between repos and Claude-managed worktrees.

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

Executable files in `actions.d/` run only when `action_required` is true.

The included notifier:

```text
actions.d/10-macos-notify.py
```

uses `afplay` and `osascript` to play a louder local sound and display a macOS notification.

Non-executable files are ignored.
