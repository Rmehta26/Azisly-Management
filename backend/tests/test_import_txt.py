"""Import from text files: .txt (and .csv) tables separated by commas, tabs, semicolons or '|' — detected by
itself — including Excel's 'Unicode Text' (.txt, UTF-16, tab separated)."""
import io
import time
from pathlib import Path

import pytest

from app.services.importer import detect_separator, read_delimited

ROWS = [["Name", "Email", "Mobile", "Course", "Batch"],
        ["Txt One", "txt.one@example.org", "9811300001", "B.Tech", "2025"],
        ["Txt Two", "txt.two@example.org", "9811300002", "MBA", "2024"]]


@pytest.mark.parametrize("sep", [",", "\t", ";", "|"])
def test_separator_detected(sep, tmp_path):
    p = tmp_path / "people.txt"
    p.write_text("\n".join(sep.join(r) for r in ROWS) + "\n", encoding="utf-8")
    assert detect_separator(p.read_text(encoding="utf-8")) == sep
    df = read_delimited(p)
    assert list(df.columns) == ROWS[0] and df.iloc[1]["Email"] == "txt.two@example.org"


def test_excel_unicode_text_and_quoted_commas(tmp_path):
    p = tmp_path / "excel_unicode.txt"  # Excel: Save As -> Unicode Text = UTF-16, tabs
    p.write_bytes("\r\n".join("\t".join(r) for r in ROWS).encode("utf-16"))
    assert list(read_delimited(p)["Name"]) == ["Txt One", "Txt Two"]
    q = tmp_path / "quoted.txt"  # a comma inside a quoted name is not a new column
    q.write_text('Name,Email\n"Sharma, Riya",riya.s@example.org\n"Verma, Aman",aman.v@example.org\n', encoding="utf-8")
    df = read_delimited(q)
    assert list(df.columns) == ["Name", "Email"] and df.iloc[0]["Name"] == "Sharma, Riya"


def test_txt_upload_end_to_end(client, admin):
    body = "\n".join("\t".join(r) for r in ROWS).replace("txt.", "txtimport.")
    r = client.post("/api/imports", headers=admin, files={"file": ("candidates.txt", io.BytesIO(body.encode()), "text/plain")})
    assert r.status_code == 200, r.text
    for _ in range(100):
        j = client.get(f"/api/imports/{r.json()['id']}", headers=admin).json()
        if j["status"] in ("previewed", "failed"):
            break
        time.sleep(0.05)
    assert j["status"] == "previewed", j
    assert j["stats"]["total_records"] == 2 and j["column_mapping"]["Email"] == "email"
    bad = client.post("/api/imports", headers=admin, files={"file": ("x.doc", io.BytesIO(b"x"), "application/msword")})
    assert bad.status_code == 400 and ".txt" in bad.json()["detail"]
