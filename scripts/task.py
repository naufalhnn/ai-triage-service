"""Task tracker CLI.

State lives in docs/task-tracker.json. Every command re-renders docs/TASK_TRACKER.md and
syncs the status mark in docs/TASKS.md headings, so the tracker never needs hand edits.

Usage:
    python scripts/task.py start T-01 ["note"]     # IDs: S-xx (setup) or T-xx (backlog)
    python scripts/task.py done T-01 "result summary"
    python scripts/task.py block T-00 "reason"
    python scripts/task.py note T-01 "free-form log line"
    python scripts/task.py render      # re-read TASKS.md, re-render the tracker
    python scripts/task.py status      # print the table
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS_MD = ROOT / "docs" / "TASKS.md"
STATE_JSON = ROOT / "docs" / "task-tracker.json"
TRACKER_MD = ROOT / "docs" / "TASK_TRACKER.md"

HEADING = re.compile(r"^## ([A-Z]+-\d+) · (.+?) · owner: (.+?) · `\[(.)\]`", re.MULTILINE)
MARK_TO_STATUS = {" ": "todo", "~": "in_progress", "x": "done", "!": "blocked"}
STATUS_TO_MARK = {v: k for k, v in MARK_TO_STATUS.items()}
STATUS_LABEL = {
    "todo": "TODO",
    "in_progress": "IN PROGRESS",
    "done": "DONE",
    "blocked": "BLOCKED",
}
EVENT_LABEL = {
    "start": "mulai",
    "restart": "mulai ulang",
    "done": "selesai",
    "block": "blocked",
    "note": "catatan",
}


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="minutes")


def parse_tasks_md() -> list[dict]:
    text = TASKS_MD.read_text(encoding="utf-8")
    return [
        {"id": m[1], "title": m[2].strip(), "owner": m[3].strip(), "status": MARK_TO_STATUS[m[4]]}
        for m in HEADING.finditer(text)
    ]


def load_state() -> dict:
    if STATE_JSON.exists():
        return json.loads(STATE_JSON.read_text(encoding="utf-8"))
    return {"tasks": {}, "events": []}


def save_state(state: dict) -> None:
    STATE_JSON.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def sync_from_tasks_md(state: dict) -> None:
    """Title/owner come from TASKS.md; new tasks enter with the status their heading shows."""
    for t in parse_tasks_md():
        entry = state["tasks"].setdefault(
            t["id"],
            {"status": t["status"], "started_at": None, "finished_at": None, "result": None},
        )
        entry["title"] = t["title"]
        entry["owner"] = t["owner"]


def sync_marks_to_tasks_md(state: dict) -> None:
    text = TASKS_MD.read_text(encoding="utf-8")

    def repl(m: re.Match) -> str:
        task = state["tasks"].get(m[1])
        mark = STATUS_TO_MARK[task["status"]] if task else m[4]
        return f"## {m[1]} · {m[2]} · owner: {m[3]} · `[{mark}]`"

    TASKS_MD.write_text(HEADING.sub(repl, text), encoding="utf-8")


def task_order(item: tuple[str, dict]) -> tuple[int, int]:
    prefix, num = item[0].split("-")
    return (0 if prefix == "S" else 1, int(num))


def duration(start: str | None, end: str | None) -> str:
    if not start or not end:
        return "-"
    minutes = int(
        (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() // 60
    )
    hours, mins = divmod(minutes, 60)
    return f"{hours}j {mins}m" if hours else f"{mins}m"


def short(ts: str | None) -> str:
    return ts[:16].replace("T", " ") if ts else "-"


def cell(text: str | None) -> str:
    return (text or "-").replace("|", "\\|").replace("\n", " ")


def render(state: dict) -> None:
    tasks = sorted(state["tasks"].items(), key=task_order)
    total = len(tasks)
    counts = {s: sum(1 for _, t in tasks if t["status"] == s) for s in STATUS_LABEL}
    pct = round(100 * counts["done"] / total) if total else 0
    bar = "█" * (pct // 5) + "░" * (20 - pct // 5)

    lines = [
        "# Task Tracker",
        "",
        "> Di-generate otomatis oleh `scripts/task.py` dari `docs/task-tracker.json`.",
        "> Jangan diedit manual. Pakai `make task-start T=T-01`,",
        '> `make task-done T=T-01 R="hasil"`, `make task-block T=T-01 R="alasan"`,',
        '> `make task-note T=T-01 R="catatan"`.',
        "",
        f"Terakhir diperbarui: {short(now())}",
        "",
        f"**Progress:** `{bar}` {counts['done']}/{total} selesai ({pct}%) · "
        f"in progress {counts['in_progress']} · blocked {counts['blocked']} · "
        f"todo {counts['todo']}",
        "",
        "| ID | Task | Owner | Status | Mulai | Selesai | Durasi | Hasil / alasan |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for tid, t in tasks:
        lines.append(
            f"| {tid} | {cell(t['title'])} | {cell(t['owner'])} | {STATUS_LABEL[t['status']]} | "
            f"{short(t['started_at'])} | {short(t['finished_at'])} | "
            f"{duration(t['started_at'], t['finished_at'])} | {cell(t['result'])} |"
        )

    lines += ["", "## Timeline", "", "Urut dari paling awal. Satu baris per kejadian.", ""]
    if not state["events"]:
        lines.append("_Belum ada kejadian._")
    for e in state["events"]:
        note = f" · {e['note']}" if e.get("note") else ""
        lines.append(f"- `{short(e['at'])}` **{e['task']}** {EVENT_LABEL[e['event']]}{note}")

    TRACKER_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def log(state: dict, task_id: str, event: str, note: str | None) -> None:
    state["events"].append({"at": now(), "task": task_id, "event": event, "note": note})


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return 0

    command, args = argv[0], argv[1:]
    state = load_state()
    sync_from_tasks_md(state)

    if command in {"start", "done", "block", "note"}:
        if not args:
            print(f"error: {command} needs a task id", file=sys.stderr)
            return 2
        task_id, text = args[0], " ".join(args[1:]) or None
        task = state["tasks"].get(task_id)
        if task is None:
            print(f"error: {task_id} not found in {TASKS_MD.relative_to(ROOT)}", file=sys.stderr)
            return 2
        if command in {"done", "block"} and not text:
            print(f"error: {command} needs a result/reason text", file=sys.stderr)
            return 2

        if command == "start":
            event = "restart" if task["started_at"] else "start"
            task["started_at"] = task["started_at"] or now()
            task["finished_at"] = None
            task["status"] = "in_progress"
        elif command == "done":
            event = "done"
            task["started_at"] = task["started_at"] or now()
            task["finished_at"] = now()
            task["status"] = "done"
            task["result"] = text
        elif command == "block":
            event = "block"
            task["status"] = "blocked"
            task["result"] = text
        else:
            event = "note"
        log(state, task_id, event, text)
    elif command not in {"render", "status"}:
        print(f"error: unknown command {command!r}", file=sys.stderr)
        return 2

    save_state(state)
    sync_marks_to_tasks_md(state)
    render(state)

    if command == "status":
        table = TRACKER_MD.read_text(encoding="utf-8").split("## Timeline")[0]
        print(table.split("\n", 7)[-1].strip())
    else:
        print(f"tracker updated: {TRACKER_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
