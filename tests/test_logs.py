import json
import re

from refund_agent.logs import log_event

REQUEST_ID = "req_8f3a21c0"
TS_PATTERN = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_one_call_writes_one_json_line(tmp_path, monkeypatch):
    path = tmp_path / "refund-agent.jsonl"
    monkeypatch.setenv("REFUND_LOG_PATH", str(path))
    log_event("tool_call", REQUEST_ID, name="get_order", status="ok")
    lines = read_lines(path)
    assert len(lines) == 1
    entry = lines[0]
    assert re.fullmatch(TS_PATTERN, entry.pop("ts"))
    assert entry == {
        "event": "tool_call",
        "request_id": REQUEST_ID,
        "name": "get_order",
        "status": "ok",
    }


def test_two_calls_append_two_lines(tmp_path, monkeypatch):
    path = tmp_path / "refund-agent.jsonl"
    monkeypatch.setenv("REFUND_LOG_PATH", str(path))
    log_event("request_start", REQUEST_ID)
    log_event("request_end", REQUEST_ID, status="done")
    lines = read_lines(path)
    assert [line["event"] for line in lines] == ["request_start", "request_end"]


def test_missing_parent_folder_is_created(tmp_path, monkeypatch):
    path = tmp_path / "nested" / "logs" / "refund-agent.jsonl"
    monkeypatch.setenv("REFUND_LOG_PATH", str(path))
    log_event("tool_call", REQUEST_ID)
    assert len(read_lines(path)) == 1
