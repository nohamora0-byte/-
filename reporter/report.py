"""Runs one WhatsApp conversations report session on Claude Managed Agents."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import Any

INPUT_DIR = "/mnt/session/inputs"
MAX_ITERATIONS = 5
OUTPUT_LIST_ATTEMPTS = 3
CONSOLE_URL = "https://platform.claude.com/workspaces/default/agents/sessions/{session_id}"
TOOL_USE_EVENTS = ("agent.tool_use", "agent.mcp_tool_use", "agent.custom_tool_use")

# Starter rubric: tune the criteria to what management wants to see.
RUBRIC = """# معايير تقرير المحادثات (مبدئية، قابلة للتعديل)
- ملف واحد اسمه report.docx في /mnt/session/outputs/ ومكتوب بالعربية.
- يبدأ بملخص تنفيذي لا يتجاوز 150 كلمة، فيه أهم ثلاث نتائج.
- يذكر عدد المحادثات وعدد الرسائل في الفترة، مع جدول أو رسم حسب اليوم وحسب ساعة اليوم.
- يذكر متوسط زمن أول رد ووسيطه، لكل موظف إن كان اسم الموظف موجودا في البيانات.
- يصنف المحادثات حسب الموضوع ويعرض أكثر عشرة مواضيع مع عدد كل منها.
- يسرد المحادثات التي بقيت بلا رد من الشركة، مع عددها.
- يصنف نبرة العملاء (راض، محايد، غاضب) مع نسبة كل فئة ومثالين على الأقل للشكاوى.
- لا يظهر فيه أي رقم هاتف كامل: الأرقام مقنعة مثل 9665******12.
- يختم بخمس توصيات عملية على الأكثر، كل منها مبنية على رقم ورد في التقرير.
- كل رقم في التقرير محسوب من ملف البيانات، ويذكر التقرير عدد الصفوف التي لم تقرأ وسبب ذلك.
"""


@dataclass(frozen=True)
class ReportRequest:
    """What one report run needs: the stored agent and environment, the export and the limits."""

    agent_id: str
    environment_id: str
    export_path: Path
    out_dir: Path
    period: str
    budget_cents: int


def outcome_event(export_name: str, period: str) -> dict[str, Any]:
    """Build the user.define_outcome event that starts the report."""
    return {
        "type": "user.define_outcome",
        "description": (
            f"اكتب تقريرا عن جميع محادثات واتساب في الملف {INPUT_DIR}/{export_name} "
            f"للفترة: {period}. احفظ التقرير باسم report.docx في /mnt/session/outputs/."
        ),
        "rubric": {"type": "text", "content": RUBRIC},
        "max_iterations": MAX_ITERATIONS,
    }


def turn_over(event: Any) -> bool:
    """Tell whether an event ends the session's turn (a requires_action idle does not)."""
    if event.type == "session.status_idle":
        return event.stop_reason.type != "requires_action"
    return event.type == "session.status_terminated"


def run_report(
    client: Any,
    request: ReportRequest,
    approve: Callable[[Any], bool],
    log: Callable[[str], None] = print,
    wait: Callable[[float], None] = time.sleep,
) -> list[Path]:
    """Upload the chat export, run the report session to its end and save the files it wrote."""
    with request.export_path.open("rb") as export:
        uploaded = client.beta.files.upload(file=export)
    session = client.beta.sessions.create(
        agent=request.agent_id,
        environment_id=request.environment_id,
        async_tools={"type": "enabled"},
        title=f"WhatsApp report: {request.period}",
        resources=[{"type": "file", "file_id": uploaded.id, "mount_path": f"{INPUT_DIR}/{request.export_path.name}"}],
        budget={"type": "limit", "max_list_cost": {"amount": str(request.budget_cents), "currency": "USD"}},
    )
    log(f"Session: {CONSOLE_URL.format(session_id=session.id)}")

    follower = _Follower(client, session.id, approve, log)
    kicked_off = False
    while True:
        with client.beta.sessions.events.stream(session.id) as stream:
            if not kicked_off:
                kickoff = outcome_event(request.export_path.name, request.period)
                client.beta.sessions.events.send(session.id, events=[kickoff])
                kicked_off = True
            history = [past for past in client.beta.sessions.events.list(session.id) if past.processed_at]
            if follower.follow(chain(history, stream)):
                break
        log("Stream ended before the report was done, reconnecting")
        wait(1)
    return _save_outputs(client, session.id, request.out_dir / session.id, log, wait)


@dataclass
class _Follower:
    """Reads one session's events, each once, answering paused tool calls and logging progress."""

    client: Any
    session_id: str
    approve: Callable[[Any], bool]
    log: Callable[[str], None]
    seen: set[str] = field(default_factory=set)

    def follow(self, events: Iterable[Any]) -> bool:
        """Handle each event once (history and stream overlap) and return True when the turn is over."""
        for event in events:
            if event.id not in self.seen:
                self.seen.add(event.id)
                self.handle(event)
                if turn_over(event):
                    return True
        return False

    def handle(self, event: Any) -> None:
        """Answer a paused tool call, or log what the session reports."""
        if event.type in TOOL_USE_EVENTS and event.evaluated_permission == "ask":
            result = "allow" if self.approve(event) else "deny"
            self.log(f"Tool call {event.name} paused for approval: {result}")
            confirmation = {"type": "user.tool_confirmation", "tool_use_id": event.id, "result": result}
            self.client.beta.sessions.events.send(self.session_id, events=[confirmation])
        elif event.type == "agent.message":
            for block in event.content:
                if block.type == "text":
                    self.log(block.text)
        elif event.type == "span.outcome_evaluation_end":
            self.log(f"Grader, iteration {event.iteration}: {event.result}. {event.explanation}")
        elif event.type == "session.error":
            self.log(f"Session error: {event.error.message}")
        elif event.type == "session.status_idle" and event.stop_details:
            self.log(f"Stopped early: {event.stop_details.type}")


def _save_outputs(
    client: Any, session_id: str, target: Path, log: Callable[[str], None], wait: Callable[[float], None]
) -> list[Path]:
    """Download every file the session wrote to /mnt/session/outputs/."""
    for attempt in range(1, OUTPUT_LIST_ATTEMPTS + 1):
        listed = client.beta.files.list(scope_id=session_id, betas=["managed-agents-2026-04-01"])
        outputs = [listed_file for listed_file in listed.data if listed_file.downloadable]
        if outputs:
            break
        log(f"No output files listed yet (attempt {attempt} of {OUTPUT_LIST_ATTEMPTS})")
        wait(2)
    else:
        raise RuntimeError(f"Session {session_id} ended without writing a report to /mnt/session/outputs/")
    target.mkdir(parents=True, exist_ok=True)
    saved = []
    for output in outputs:
        path = target / Path(output.filename).name
        client.beta.files.download(output.id).write_to_file(path)
        log(f"Saved {path}")
        saved.append(path)
    return saved
