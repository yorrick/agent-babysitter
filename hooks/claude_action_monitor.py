#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any


ACTION_TOOL_NAMES = {
    "AskUserQuestion": "structured_user_question",
    "ExitPlanMode": "plan_approval",
}

ACTION_NOTIFICATION_TYPES = {
    "idle_prompt": "idle_prompt",
    "permission_prompt": "permission_prompt",
    "elicitation_dialog": "elicitation_dialog",
}

TASK_NOTIFICATION_RE = re.compile(r"<task-notification>.*?</task-notification>", re.DOTALL)
TASK_FIELD_RE = re.compile(r"<(?P<name>task-id|tool-use-id|status|summary)>(?P<value>.*?)</(?P=name)>", re.DOTALL)
TTY_RE = re.compile(r"^/dev/tty[a-zA-Z0-9]+$")


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def default_monitor_dir() -> Path:
    override = os.environ.get("CLAUDE_ACTION_MONITOR_DIR")
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[1] / "action-monitor"


def read_json_stdin() -> dict[str, Any]:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Claude hook payload must be a JSON object")
    return value


def as_list(value: Any) -> list[Any] | None:
    return value if isinstance(value, list) else None


def compact_text(value: Any, limit: int = 220) -> str:
    if value is None:
        return ""
    text = str(value).replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 3]}..."


def run_text(command: list[str], *, timeout: float = 1.0, stdin: str | None = None) -> str | None:
    try:
        result = subprocess.run(
            command,
            input=stdin,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    text = result.stdout.strip()
    return text or None


def repo_metadata(cwd: Any) -> dict[str, Any]:
    if not cwd:
        return {"root": None, "branch": None, "git_common_dir": None}
    cwd_text = str(cwd)
    root = run_text(["git", "-C", cwd_text, "rev-parse", "--show-toplevel"])
    branch = run_text(["git", "-C", cwd_text, "rev-parse", "--abbrev-ref", "HEAD"])
    common_dir = run_text(["git", "-C", cwd_text, "rev-parse", "--git-common-dir"])
    return {
        "root": root,
        "branch": branch,
        "git_common_dir": common_dir,
    }


def tmux_metadata() -> dict[str, Any]:
    pane_env = os.environ.get("TMUX_PANE")
    if not pane_env:
        return {
            "target": None,
            "pane": None,
            "pane_tty": None,
            "client_tty": None,
            "selected_client": None,
            "clients": [],
        }

    fmt = "\t".join(
        [
            "#{session_name}",
            "#{window_index}",
            "#{pane_index}",
            "#{pane_id}",
            "#{pane_tty}",
            "#{pane_current_path}",
            "#{pane_current_command}",
            "#{window_name}",
            "#{pane_title}",
        ]
    )
    output = run_text(["tmux", "display-message", "-t", pane_env, "-p", fmt])
    if not output:
        return {
            "target": None,
            "pane": pane_env,
            "pane_tty": None,
            "client_tty": None,
            "selected_client": None,
            "clients": [],
        }

    parts = output.split("\t")
    while len(parts) < 9:
        parts.append("")
    session_name, window_index, pane_index, pane_id, pane_tty, pane_path, pane_command, window_name, pane_title = parts[:9]
    target = f"{session_name}:{window_index}.{pane_index}" if session_name else None

    clients: list[dict[str, Any]] = []
    client_output = run_text(
        ["tmux", "list-clients", "-t", session_name, "-F", "#{client_tty}\t#{client_pid}\t#{client_termname}"]
    )
    if client_output:
        for line in client_output.splitlines():
            client_tty, client_pid, client_termname = (line.split("\t") + ["", "", ""])[:3]
            if client_tty:
                clients.append(
                    {
                        "tty": client_tty,
                        "pid": client_pid or None,
                        "termname": client_termname or None,
                    }
                )

    selected_client = clients[0] if clients else None
    return {
        "target": target,
        "pane": pane_id or pane_env,
        "pane_tty": pane_tty or None,
        "pane_current_path": pane_path or None,
        "pane_current_command": pane_command or None,
        "window_name": window_name or None,
        "pane_title": pane_title or None,
        "client_tty": selected_client.get("tty") if selected_client else None,
        "selected_client": selected_client,
        "clients": clients,
    }


def parse_key_values(line: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for chunk in line.strip().split("\t"):
        if "=" not in chunk:
            continue
        key, value = chunk.split("=", 1)
        values[key] = value
    return values


def iterm_metadata(client_tty: str | None) -> dict[str, Any]:
    terminal = {
        "app": os.environ.get("LC_TERMINAL") or os.environ.get("TERM_PROGRAM"),
        "iterm_session_id": os.environ.get("ITERM_SESSION_ID") or os.environ.get("TERM_SESSION_ID"),
        "window_id": None,
        "window_index": None,
        "tab_index": None,
        "session_index": None,
        "tty": client_tty,
        "selection_policy": "first_matching_iterm_session_by_tty",
    }
    if not client_tty or not TTY_RE.match(client_tty):
        return terminal

    script = f'''
tell application "iTerm2"
  repeat with wi from 1 to count of windows
    set w to window wi
    repeat with ti from 1 to count of tabs of w
      set t to tab ti of w
      repeat with si from 1 to count of sessions of t
        set s to session si of t
        try
          set stty to tty of s
        on error
          set stty to ""
        end try
        if stty is "{client_tty}" then
          return "window_index=" & (wi as text) & "\\twindow_id=" & (id of w as text) & "\\ttab_index=" & (ti as text) & "\\tsession_index=" & (si as text) & "\\ttty=" & stty
        end if
      end repeat
    end repeat
  end repeat
end tell
'''
    output = run_text(["osascript"], timeout=1.5, stdin=script)
    if not output:
        return terminal
    values = parse_key_values(output)
    for key in ("window_id", "window_index", "tab_index", "session_index", "tty"):
        if values.get(key):
            terminal[key] = values[key]
    return terminal


def context_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    repo = repo_metadata(payload.get("cwd"))
    tmux = tmux_metadata()
    terminal = iterm_metadata(tmux.get("client_tty"))
    return {
        "repo": repo,
        "tmux": tmux,
        "terminal": terminal,
    }


def parse_task_notification(content: Any) -> dict[str, Any] | None:
    if not isinstance(content, str):
        return None
    match = TASK_NOTIFICATION_RE.search(content)
    if not match:
        return None
    fields: dict[str, str] = {}
    for field in TASK_FIELD_RE.finditer(match.group(0)):
        fields[field.group("name").replace("-", "_")] = field.group("value").strip()
    task_id = fields.get("task_id")
    if not task_id:
        return None
    return {
        "task_id": task_id,
        "tool_use_id": fields.get("tool_use_id"),
        "status": fields.get("status"),
        "summary": compact_text(fields.get("summary"), limit=240),
    }


def message_content_as_text(message: Any) -> str:
    if isinstance(message, str):
        return message
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                value = item.get("content") or item.get("text")
                if isinstance(value, str):
                    parts.append(value)
        return "\n".join(parts)
    return ""


def transcript_runtime_state(transcript_path: Any) -> dict[str, Any]:
    if not transcript_path:
        return {
            "pending_task_notifications": None,
            "open_monitor_tasks": None,
            "transcript_state_error": "missing_transcript_path",
        }
    path = Path(str(transcript_path)).expanduser()
    if not path.exists():
        return {
            "pending_task_notifications": None,
            "open_monitor_tasks": None,
            "transcript_state_error": "transcript_not_found",
        }

    pending: list[dict[str, Any]] = []
    open_tasks: dict[str, dict[str, Any]] = {}

    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue

                tool_result = item.get("toolUseResult")
                if isinstance(tool_result, dict) and tool_result.get("taskId"):
                    task_id = str(tool_result["taskId"])
                    open_tasks[task_id] = {
                        "task_id": task_id,
                        "timeout_ms": tool_result.get("timeoutMs"),
                    }

                if item.get("type") == "queue-operation":
                    operation = item.get("operation")
                    if operation == "enqueue":
                        notification = parse_task_notification(item.get("content"))
                        if notification:
                            pending.append(notification)
                            open_tasks.pop(str(notification["task_id"]), None)
                    elif operation == "dequeue" and pending:
                        pending.pop(0)

                content_text = message_content_as_text(item.get("message"))
                notification = parse_task_notification(content_text)
                if notification:
                    task_id = str(notification["task_id"])
                    pending = [entry for entry in pending if entry.get("task_id") != task_id]
                    open_tasks.pop(task_id, None)
    except OSError as exc:
        return {
            "pending_task_notifications": None,
            "open_monitor_tasks": None,
            "transcript_state_error": str(exc),
        }

    return {
        "pending_task_notifications": pending,
        "open_monitor_tasks": list(open_tasks.values()),
        "transcript_state_error": None,
    }


def classify(payload: dict[str, Any], label: str | None = None) -> dict[str, Any]:
    event_name = str(payload.get("hook_event_name") or payload.get("event") or "")
    tool_name = payload.get("tool_name")
    notification_type = payload.get("notification_type")
    context = context_metadata(payload)
    repo = context["repo"]
    tmux = context["tmux"]
    terminal = context["terminal"]
    runtime_state = (
        transcript_runtime_state(payload.get("transcript_path"))
        if event_name in {"Stop", "Notification"}
        else {}
    )
    pending_task_notifications = runtime_state.get("pending_task_notifications")
    open_monitor_tasks = runtime_state.get("open_monitor_tasks")
    action_required = False
    reason = "observed"
    deterministic = True
    summary = ""

    if event_name == "Stop":
        background_tasks = as_list(payload.get("background_tasks"))
        session_crons = as_list(payload.get("session_crons"))
        if background_tasks is None or session_crons is None:
            deterministic = False
            reason = "stop_missing_runtime_fields"
            summary = "Stop fired, but background_tasks/session_crons were not present."
        elif pending_task_notifications:
            reason = "main_turn_finished_pending_task_notification"
            summary = (
                "Stop fired, but Claude has queued task notification(s) that can wake "
                f"the session: {len(pending_task_notifications)} pending."
            )
        elif not background_tasks and not session_crons and open_monitor_tasks:
            reason = "main_turn_finished_waiting_transcript_task"
            summary = (
                "Stop fired with empty runtime arrays, but the transcript still shows "
                f"{len(open_monitor_tasks)} open monitor task(s)."
            )
        elif not background_tasks and not session_crons:
            action_required = True
            reason = "main_turn_finished_idle"
            summary = "Main Claude turn finished with no background tasks and no session crons."
        else:
            reason = "main_turn_finished_waiting_runtime_work"
            summary = (
                f"Stop fired with {len(background_tasks)} background task(s) and "
                f"{len(session_crons)} session cron(s) still registered."
            )
    elif event_name == "PreToolUse" and tool_name in ACTION_TOOL_NAMES:
        action_required = True
        reason = ACTION_TOOL_NAMES[str(tool_name)]
        summary = f"Claude is invoking {tool_name}, which requires user action."
    elif event_name == "PermissionRequest":
        action_required = True
        reason = "permission_request"
        summary = "Claude is waiting on a permission decision."
    elif event_name == "Elicitation":
        action_required = True
        reason = "elicitation"
        summary = "Claude or an MCP server is requesting user input."
    elif event_name == "Notification" and notification_type in ACTION_NOTIFICATION_TYPES:
        if notification_type == "idle_prompt" and pending_task_notifications:
            reason = "idle_prompt_pending_task_notification"
            summary = (
                "Claude Code emitted idle_prompt, but queued task notification(s) "
                f"can still wake the session: {len(pending_task_notifications)} pending."
            )
        elif notification_type == "idle_prompt" and open_monitor_tasks:
            reason = "idle_prompt_waiting_transcript_task"
            summary = (
                "Claude Code emitted idle_prompt, but the transcript still shows "
                f"{len(open_monitor_tasks)} open monitor task(s)."
            )
        else:
            action_required = True
            reason = ACTION_NOTIFICATION_TYPES[str(notification_type)]
            summary = f"Claude Code notification requires attention: {notification_type}."
    elif event_name == "StopFailure":
        action_required = True
        reason = "stop_failure"
        summary = "Claude turn failed before completing normally."
    else:
        if event_name == "PreToolUse":
            summary = f"Observed tool use: {tool_name or 'unknown'}."
        elif event_name == "Notification":
            summary = f"Observed notification: {notification_type or 'unknown'}."
        else:
            summary = f"Observed Claude hook event: {event_name or 'unknown'}."

    event_id = str(uuid.uuid4())
    return {
        "schema": "claude-action-monitor/v1",
        "id": event_id,
        "timestamp": utc_now(),
        "label": label or "",
        "action_required": action_required,
        "reason": reason,
        "deterministic": deterministic,
        "summary": summary,
        "hook_event_name": event_name,
        "tool_name": tool_name,
        "notification_type": notification_type,
        "session_id": payload.get("session_id"),
        "cwd": payload.get("cwd"),
        "repo_root": repo.get("root"),
        "git_branch": repo.get("branch"),
        "tmux_target": tmux.get("target"),
        "tmux_pane": tmux.get("pane"),
        "tmux_client_tty": tmux.get("client_tty"),
        "terminal": terminal,
        "context": context,
        "transcript_path": payload.get("transcript_path"),
        "background_task_count": len(payload.get("background_tasks") or [])
        if isinstance(payload.get("background_tasks"), list)
        else None,
        "session_cron_count": len(payload.get("session_crons") or [])
        if isinstance(payload.get("session_crons"), list)
        else None,
        "pending_task_notification_count": len(pending_task_notifications)
        if isinstance(pending_task_notifications, list)
        else None,
        "open_monitor_task_count": len(open_monitor_tasks)
        if isinstance(open_monitor_tasks, list)
        else None,
        "pending_task_notifications": pending_task_notifications,
        "open_monitor_tasks": open_monitor_tasks,
        "transcript_state_error": runtime_state.get("transcript_state_error"),
        "message": compact_text(
            payload.get("message")
            or payload.get("prompt")
            or payload.get("last_assistant_message")
            or payload.get("tool_input")
        ),
        "raw": payload,
    }


def append_jsonl(path: Path, event: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")


def write_state(path: Path, event: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f".{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(event, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def terminal_sequence(event: dict[str, Any]) -> str:
    title = "Claude Code needs action"
    body = f"{event.get('label') or 'session'}: {event['reason']}"
    text = f"{title}: {body}"
    return f"\x1b]777;notify;{title};{body}\x07\x1b]9;{text}\x07\x07"


def run_actions(actions_dir: Path, event: dict[str, Any], timeout: float) -> None:
    if not actions_dir.exists():
        return
    log_path = actions_dir.parent / "actions.log"
    payload = json.dumps(event, ensure_ascii=False) + "\n"
    env = os.environ.copy()
    env.update(
        {
            "CLAUDE_ACTION_MONITOR_EVENT_ID": str(event["id"]),
            "CLAUDE_ACTION_MONITOR_REASON": str(event["reason"]),
            "CLAUDE_ACTION_MONITOR_LABEL": str(event.get("label") or ""),
            "CLAUDE_ACTION_MONITOR_SESSION_ID": str(event.get("session_id") or ""),
        }
    )
    for action in sorted(actions_dir.iterdir()):
        if not action.is_file() or not os.access(action, os.X_OK):
            continue
        action_log = {
            "timestamp": utc_now(),
            "event_id": event["id"],
            "reason": event["reason"],
            "action": str(action),
            "status": "started",
        }
        append_jsonl(log_path, action_log)
        try:
            result = subprocess.run(
                [str(action)],
                input=payload,
                text=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
                env=env,
            )
            action_log = {
                "timestamp": utc_now(),
                "event_id": event["id"],
                "reason": event["reason"],
                "action": str(action),
                "status": "exited",
                "returncode": result.returncode,
                "stderr": compact_text(result.stderr, limit=500),
            }
            append_jsonl(log_path, action_log)
            if result.returncode != 0:
                detail = compact_text(result.stderr, limit=500)
                print(f"action exited {result.returncode}: {action} {detail}", file=sys.stderr)
        except subprocess.TimeoutExpired:
            action_log = {
                "timestamp": utc_now(),
                "event_id": event["id"],
                "reason": event["reason"],
                "action": str(action),
                "status": "timed_out",
                "timeout": timeout,
            }
            append_jsonl(log_path, action_log)
            print(f"action timed out after {timeout}s: {action}", file=sys.stderr)


def command_hook(args: argparse.Namespace) -> int:
    payload = read_json_stdin()
    label = args.label or os.environ.get("CLAUDE_ACTION_MONITOR_LABEL")
    event = classify(payload, label=label)

    monitor_dir = Path(args.monitor_dir).expanduser()
    append_jsonl(monitor_dir / "events.jsonl", event)
    write_state(monitor_dir / "state.json", event)

    if event["action_required"] and not args.no_actions:
        run_actions(Path(args.actions_dir).expanduser(), event, timeout=args.action_timeout)

    if event["action_required"] and not args.no_terminal_notify:
        print(json.dumps({"terminalSequence": terminal_sequence(event)}))

    return 0


def load_state(monitor_dir: Path) -> dict[str, Any] | None:
    path = monitor_dir / "state.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def print_event(event: dict[str, Any], *, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(event, ensure_ascii=False))
        return
    label = event.get("label") or "session"
    status = "ACTION" if event.get("action_required") else "observe"
    print(
        f"{event.get('timestamp')} [{status}] {label} "
        f"{event.get('reason')}: {event.get('summary')}"
    )


def command_status(args: argparse.Namespace) -> int:
    state = load_state(Path(args.monitor_dir).expanduser())
    if state is None:
        if args.json:
            print(json.dumps({"state": "unknown", "reason": "no_state"}))
        else:
            print("No monitor state has been written yet.")
        return 3 if args.exit_code else 0
    print_event(state, as_json=args.json)
    if args.exit_code and state.get("action_required"):
        return 10
    return 0


def iter_jsonl(path: Path, *, from_start: bool) -> Any:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=True)
    with path.open("r", encoding="utf-8") as handle:
        if not from_start:
            handle.seek(0, os.SEEK_END)
        while True:
            line = handle.readline()
            if not line:
                time.sleep(0.25)
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def command_watch(args: argparse.Namespace) -> int:
    events_path = Path(args.monitor_dir).expanduser() / "events.jsonl"
    for event in iter_jsonl(events_path, from_start=args.from_start):
        if args.actions_only and not event.get("action_required"):
            continue
        print_event(event, as_json=args.json)
        sys.stdout.flush()
    return 0


def command_wait(args: argparse.Namespace) -> int:
    monitor_dir = Path(args.monitor_dir).expanduser()
    if args.include_current:
        state = load_state(monitor_dir)
        if state and state.get("action_required"):
            print_event(state, as_json=args.json)
            return 0

    for event in iter_jsonl(monitor_dir / "events.jsonl", from_start=False):
        if event.get("action_required"):
            print_event(event, as_json=args.json)
            return 0
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Normalize Claude Code hook events into action-required monitor events.")
    parser.set_defaults(func=None)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--monitor-dir",
        default=str(default_monitor_dir()),
        help="Directory containing events.jsonl, state.json, and actions.d.",
    )

    hook = parser.add_subparsers(dest="command", required=True)

    hook_parser = hook.add_parser("hook", parents=[common], help="Claude Code hook entrypoint.")
    hook_parser.add_argument("--label", default="", help="Human-readable session label.")
    hook_parser.add_argument(
        "--actions-dir",
        default=None,
        help="Directory of executable action plugins. Defaults to <monitor-dir>/actions.d.",
    )
    hook_parser.add_argument("--action-timeout", type=float, default=10.0)
    hook_parser.add_argument("--no-actions", action="store_true")
    hook_parser.add_argument("--no-terminal-notify", action="store_true")
    hook_parser.set_defaults(func=command_hook)

    status_parser = hook.add_parser("status", parents=[common], help="Print the last observed state.")
    status_parser.add_argument("--json", action="store_true")
    status_parser.add_argument("--exit-code", action="store_true", help="Exit 10 when the last state requires action.")
    status_parser.set_defaults(func=command_status)

    watch_parser = hook.add_parser("watch", parents=[common], help="Tail monitor events.")
    watch_parser.add_argument("--from-start", action="store_true")
    watch_parser.add_argument("--actions-only", action="store_true", default=True)
    watch_parser.add_argument("--all", dest="actions_only", action="store_false")
    watch_parser.add_argument("--json", action="store_true")
    watch_parser.set_defaults(func=command_watch)

    wait_parser = hook.add_parser("wait", parents=[common], help="Block until the next action-required event.")
    wait_parser.add_argument("--include-current", action="store_true")
    wait_parser.add_argument("--json", action="store_true")
    wait_parser.set_defaults(func=command_wait)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "hook" and args.actions_dir is None:
        args.actions_dir = str(Path(args.monitor_dir).expanduser() / "actions.d")
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
