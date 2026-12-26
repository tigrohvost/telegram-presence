from telegram_presence import diagnostics as d


def test_local_probes():
    report = d.self_check()
    assert report["checked"] >= 59 and report["failed"] == [] and report["status"] == "ok"


def test_diagnostic_reproduces_both_original_losses(monkeypatch):
    render = d.reader.render_message

    def broken(msg):
        if msg.get("text", "").startswith("/"):
            return msg["text"]
        return render(msg)

    monkeypatch.setattr(d.reader, "render_message", broken)
    monkeypatch.setattr(d.reader, "slash_metadata", lambda *_: {})
    result = d.self_check()
    assert set(result["failed"]) == {"path", "root", "slashes", "rich_only", "literal_code"}
    assert result["status"] == "review"


def test_diagnostic_survives_an_exception(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("PRIVATE")
    monkeypatch.setattr(d, "candidates_from_packet", broken)
    report = d.self_check()
    assert report["status"] == "review" and "PRIVATE" not in str(report)
    assert "rich_only" in report["failed"]


def test_diagnostic_reports_entity_overflow_and_lost_cutoff(monkeypatch):
    monkeypatch.setattr(d.reader, "is_raw_command", lambda *_: True)
    monkeypatch.setattr(d.reader, "inbox_text", lambda *_: {})
    assert set(d.self_check()["failed"]) == {"entity_limit", "source_cutoff"}
