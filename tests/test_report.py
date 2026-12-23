"""Tests for running one WhatsApp conversations report session."""

from pathlib import Path
from types import SimpleNamespace

from reporter.report import INPUT_DIR, ReportRequest, run_report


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
        self.streamed = []
        self.calls = {}
        self.beta = SimpleNamespace(
            files=SimpleNamespace(upload=self.upload, list=self.list_files, download=self.download),
            sessions=SimpleNamespace(
                create=self.create,
                events=SimpleNamespace(stream=self.stream, list=lambda session_id: [], send=self.send),
            ),
        )

    def upload(self, file):
        """Record the uploaded file's name."""
        self.calls["upload"] = Path(file.name).name
        return SimpleNamespace(id="file_in")

    def create(self, **kwargs):
        """Record the session create request."""
        self.calls["create"] = kwargs
        return SimpleNamespace(id="sesn_1")

    def stream(self, session_id):
        """Serve the next scripted stream for the session."""
        self.streamed.append(session_id)
        return FakeStream(self.streams.pop(0))

    def send(self, session_id, events):
        """Record the events sent, with the session they went to."""
        self.sent.extend({"session": session_id, **sent} for sent in events)

    def list_files(self, **query):
        """List the mounted input and the outputs the session wrote."""
        self.calls["list"] = query
        files = [SimpleNamespace(id="file_in", filename="chats.csv", downloadable=False)]
        files += [SimpleNamespace(id=name, filename=name, downloadable=True) for name in self.outputs]
        return SimpleNamespace(data=files)

    def download(self, file_id):
        """Serve an output file's content."""
        return SimpleNamespace(
            write_to_file=lambda path: Path(path).write_text(self.outputs[file_id], encoding="utf-8")
        )


def start(client, tmp_path, approve=lambda call: False):
    """Run a report on a small export file with fixed settings."""
    export = tmp_path / "chats.csv"
    export.write_text("time,from,text\n", encoding="utf-8")
    request = ReportRequest(
        agent_id="agent_1",
        environment_id="env_1",
        export_path=export,
        out_dir=tmp_path / "reports",
        period="2026-12",
        budget_cents=1500,
    )
    return run_report(client, request, approve, log=lambda line: None, wait=lambda seconds: None)


def test_report_session_mounts_export_and_saves_report(tmp_path):
    """The export is mounted, the outcome starts the run and the written report is saved locally."""
    client = FakeClient([[idle("e1", "end_turn")]], {"report.docx": "report"})

    saved = start(client, tmp_path)

    assert client.calls["upload"] == "chats.csv"
    assert client.calls["create"]["async_tools"] == {"type": "enabled"}
    assert client.calls["create"]["resources"] == [
        {"type": "file", "file_id": "file_in", "mount_path": f"{INPUT_DIR}/chats.csv"}
    ]
    assert client.calls["create"]["budget"] == {"type": "limit", "max_list_cost": {"amount": "1500", "currency": "USD"}}
    assert [(sent["session"], sent["type"]) for sent in client.sent] == [("sesn_1", "user.define_outcome")]
    assert "2026-12" in client.sent[0]["description"]
    assert client.calls["list"]["scope_id"] == "sesn_1"
    assert saved == [tmp_path / "reports" / "sesn_1" / "report.docx"]
    assert saved[0].read_text(encoding="utf-8") == "report"


def test_paused_tool_call_is_answered_and_run_waits_for_the_real_end(tmp_path):
    """A paused call gets the approver's answer, and a requires_action idle does not end the run."""
    call = event("call_1", "agent.tool_use", name="bash", evaluated_permission="ask")
    client = FakeClient([[call, idle("e1", "requires_action"), idle("e2", "end_turn")]], {"report.docx": "r"})

    start(client, tmp_path, approve=lambda asked: asked.name != "bash")

    assert client.sent[1:] == [
        {"session": "sesn_1", "type": "user.tool_confirmation", "tool_use_id": "call_1", "result": "deny"}
    ]


def test_stream_that_ends_early_is_reopened_without_a_second_kickoff(tmp_path):
    """A stream that closes before the turn ends is reopened, and the outcome is sent only once."""
    client = FakeClient([[], [idle("e1", "end_turn")]], {"report.docx": "r"})

    saved = start(client, tmp_path)

    assert client.streamed == ["sesn_1", "sesn_1"]
    assert [sent["type"] for sent in client.sent] == ["user.define_outcome"]
    assert len(saved) == 1
