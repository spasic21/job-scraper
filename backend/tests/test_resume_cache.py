"""#13: the resume is parsed once and re-read only when the file changes."""

from job_scraper.config import get_settings
from job_scraper.llm import outreach


def test_resume_is_parsed_once_until_the_file_changes(tmp_path, monkeypatch):
    path = tmp_path / "resume.docx"
    path.write_bytes(b"v1")
    parsed: list[bytes] = []

    def fake_read_docx(p):
        parsed.append(p.read_bytes())
        return p.read_bytes().decode()

    monkeypatch.setattr(outreach, "_read_docx", fake_read_docx)
    outreach._read_resume.cache_clear()
    settings = get_settings().model_copy(update={"resume_path": path})

    assert outreach._load_resume(settings) == "v1"
    assert outreach._load_resume(settings) == "v1"
    assert parsed == [b"v1"]

    path.write_bytes(b"version 2")  # new size and mtime

    assert outreach._load_resume(settings) == "version 2"
    assert parsed == [b"v1", b"version 2"]
    outreach._read_resume.cache_clear()
