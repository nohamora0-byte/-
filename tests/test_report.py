"""Tests for running one WhatsApp conversations report session."""

from pathlib import Path
from types import SimpleNamespace

from reporter.report import INPUT_DIR, run_report


def event(event_id, event_type, **fields):
    """Build a session event the way the SDK exposes it, by attribute."""
    return SimpleNamespace(id=event_id, type=event_type, processed_at="2026-12-23T00:00:00Z", **fields)


def idle(event_id, reason):
    """Build a session.status_idle event with the given stop reason."""
    return event(event_id, "session.status_idle", stop_reason=SimpleNamespace(type=reason), stop_details=None)


class FakeStream:
    """A context manager that yields a fixed list of events."""

    def __init__(self, events):
        self.events = events

    def __enter__(self):
        return iter(self.events)

    def __exit__(self, *exc):
        return False


class FakeClient:
    """Records what the report run sends and serves scripted streams."""

    def __init__(self, streams, outputs):
        self.streams = list(streams)
        self.outputs = outputs
        self.sent = []
        self.created = None
        self.uploaded = None
        self.beta = SimpleNamespace(
            files=SimpleNamespace(upload=self.upload, list=self.list_files, download=self.download),
            sessions=SimpleNamespace(
                create=self.create,
                events=SimpleNamespace(stream=self.stream, list=lambda session_id: [], send=self.send),
            ),
        )

    def upload(self, file):
        self.uploaded = Path(file.name).name
        return SimpleNamespace(id="file_in")

    def create(self, **kwargs):
        self.created = kwargs
        return SimpleNamespace(id="sesn_1")

    def stream(self, session_id):
        return FakeStream(self.streams.pop(0))

    def send(self, session_id, events):
        self.sent.extend(events)

    def list_files(self, scope_id, betas):
        files = [SimpleNamespace(id="file_in", filename="chats.csv", downloadable=False)]
        files += [SimpleNamespace(id=name, filename=name, downloadable=True) for name in self.outputs]
        return SimpleNamespace(data=files)

    def download(self, file_id):
        return SimpleNamespace(write_to_file=lambda path: Path(path).write_text(self.outputs[file_id]))


def start(client, tmp_path, approve=lambda call: False):
    """Run a report on a small export file with fixed settings."""
    export = tmp_path / "chats.csv"
    export.write_text("time,from,text\n")
    return run_report(
        client,
        agent_id="agent_1",
        environment_id="env_1",
        export_path=export,
        out_dir=tmp_path / "reports",
        period="2026-12",
        budget_cents=1500,
        approve=approve,
        log=lambda line: None,
        wait=lambda seconds: None,
    )


def test_report_session_mounts_export_and_saves_report(tmp_path):
    client = FakeClient([[idle("e1", "end_turn")]], {"report.docx": "report"})

    saved = start(client, tmp_path)

    assert client.uploaded == "chats.csv"
    assert client.created["async_tools"] == {"type": "enabled"}
    assert client.created["resources"] == [
        {"type": "file", "file_id": "file_in", "mount_path": f"{INPUT_DIR}/chats.csv"}
    ]
    assert client.created["budget"] == {"type": "limit", "max_list_cost": {"amount": "1500", "currency": "USD"}}
    assert [sent["type"] for sent in client.sent] == ["user.define_outcome"]
    assert "2026-12" in client.sent[0]["description"]
    assert saved == [tmp_path / "reports" / "sesn_1" / "report.docx"]
    assert saved[0].read_text() == "report"


def test_paused_tool_call_is_answered_and_run_waits_for_the_real_end(tmp_path):
    call = event("call_1", "agent.tool_use", name="bash", evaluated_permission="ask")
    client = FakeClient([[call, idle("e1", "requires_action"), idle("e2", "end_turn")]], {"report.docx": "r"})

    start(client, tmp_path, approve=lambda asked: asked.name != "bash")

    assert client.sent[1:] == [{"type": "user.tool_confirmation", "tool_use_id": "call_1", "result": "deny"}]


def test_stream_that_ends_early_is_reopened_without_a_second_kickoff(tmp_path):
    client = FakeClient([[], [idle("e1", "end_turn")]], {"report.docx": "r"})

    saved = start(client, tmp_path)

    assert [sent["type"] for sent in client.sent] == ["user.define_outcome"]
    assert len(saved) == 1
