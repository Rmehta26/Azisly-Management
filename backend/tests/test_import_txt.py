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


def _borderless_pdf(path, title=True):
    """A PDF table with no grid lines: columns only lined up (like many college lists)."""
    import fitz
    doc = fitz.open()
    page = doc.new_page(width=800, height=400)
    xs = [40, 190, 300, 420, 640]
    if title:
        page.insert_text((300, 40), "1st Year Candidate List", fontsize=12)
    lines = [["Name", "Reg. Number", "Mobile Number", "Email ID", "Branch"],
             ["Amit Kumar Behera", "2202031118", "8984657467", "amit.b@example.org", "CE"],
             ["Riya Sen", "2202030049", "7978922519", "riya.sen@example.org", "IT"],
             ["Swapna Sarthak Mohapatra", "2202020028", "7011861348", "swapna.m@example.org", "CHE"]]
    for n, row in enumerate(lines):
        for x, text in zip(xs, row):
            page.insert_text((x, 80 + n * 18), text, fontsize=9)
    doc.save(str(path))


def test_borderless_pdf_table(tmp_path):
    from app.services.importer import read_pdf
    p = tmp_path / "list.pdf"
    _borderless_pdf(p)
    df = read_pdf(Path(p))
    assert list(df.columns) == ["Name", "Reg. Number", "Mobile Number", "Email ID", "Branch"]
    assert list(df["Name"]) == ["Amit Kumar Behera", "Riya Sen", "Swapna Sarthak Mohapatra"]
    assert list(df["Email ID"]) == ["amit.b@example.org", "riya.sen@example.org", "swapna.m@example.org"]


def test_download_as_excel(client, admin, tmp_path):
    from openpyxl import load_workbook
    p = tmp_path / "college list.pdf"
    _borderless_pdf(p)
    r = client.post("/api/imports", headers=admin, files={"file": ("college list.pdf", p.read_bytes(), "application/pdf")})
    for _ in range(100):
        j = client.get(f"/api/imports/{r.json()['id']}", headers=admin).json()
        if j["status"] in ("previewed", "failed"):
            break
        time.sleep(0.05)
    assert j["status"] == "previewed", j
    x = client.get(f"/api/imports/{j['id']}/excel", headers=admin)
    assert x.status_code == 200 and 'filename="college_list.xlsx"' in x.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(x.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0] == ("Name", "Reg. Number", "Mobile Number", "Email ID", "Branch") and len(rows) == 4
    assert rows[3][0] == "Swapna Sarthak Mohapatra" and rows[3][4] == "CHE"
