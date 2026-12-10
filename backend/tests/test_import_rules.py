"""Company import rules: course from the stream (CSE / CS / AIML / Data Science / ...Engineering -> B.Tech when no
course is given), batch from the file's name or title when a row has none, a range 2023-2027 / 2023-27 -> 2027,
heading lines inside a table are not candidates, and a PDF table split in two halves is joined side by side."""
import io
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import importer as im
from app.services.normalize import extract_passing_year, normalize_qualification


@pytest.mark.parametrize("stream,expected", [
    ("CSE", "B.Tech"), ("cs", "B.Tech"), ("AIML", "B.Tech"), ("AI & ML", "B.Tech"), ("Data Science", "B.Tech"),
    ("Computer Science & Engineering", "B.Tech"), ("Mechanical Engineering", "B.Tech"),
    ("CSE/IT - B.Tech CSE/IT", "B.Tech"), ("M.Tech CSE", "Others"), ("BSc Computer Science", "Others"),
    ("MBA (Data Science)", "MBA"), ("Law - LLB", "Others"),
    # engineering branch codes count too
    ("IT", "B.Tech"), ("ECE", "B.Tech"), ("EE", "B.Tech"), ("ME", "B.Tech"), ("CE", "B.Tech"), ("CHE", "B.Tech"),
    ("ETC", "B.Tech"), ("MME", "B.Tech"), ("Civil", "B.Tech"), ("Information Technology", "B.Tech"),
    ("M.E. Structural", "Others"), ("B.Sc IT", "Others"), ("Pharmacy - B.Pharm", "Others"), ("MBA IT", "MBA"),
])
def test_course_from_stream(stream, expected):
    assert normalize_qualification(stream) == expected


def test_row_rules():
    mapping = {"Name": "full_name", "Email": "email", "Course": "qualification", "Branch": "stream", "Batch": "passing_year"}
    # no course, engineering stream -> B.Tech (noted); no batch -> the file's year (noted)
    d, iss = im.normalize_row({"Name": "A", "Email": "a@example.org", "Course": "", "Branch": "AIML", "Batch": ""},
                              mapping, "x", 2027)
    assert d["qualification"] == "B.Tech" and d["passing_year"] == 2027
    assert "course_from_stream" in iss and "batch_from_file" in iss and "missing_batch" not in iss
    # a course given wins over the stream; a batch range -> its end year
    d, iss = im.normalize_row({"Name": "B", "Email": "b@example.org", "Course": "BCA", "Branch": "CSE", "Batch": "2023-27"},
                              mapping, "x", 2030)
    assert d["qualification"] == "BCA" and d["passing_year"] == 2027 and "course_from_stream" not in iss
    # non-engineering stream without a course -> its own course (B.Com -> Others), not Unknown
    d, _ = im.normalize_row({"Name": "C", "Email": "c@example.org", "Course": "", "Branch": "Commerce - B.Com", "Batch": "2026"},
                            mapping, "x", None)
    assert d["qualification"] == "Others"
    assert extract_passing_year("2023-2027") == 2027 and extract_passing_year("2023-27") == 2027


def test_mapping_graduation_and_stream_columns():
    m = im.suggest_mapping(["Candidate Full Name", "Email-id (Gmail preferred)", "Graduation - (e.g. B.Tech, BCA etc.)",
                            "Graduation Stream / Specializations"])
    assert m["Graduation - (e.g. B.Tech, BCA etc.)"] == "qualification"
    assert m["Graduation Stream / Specializations"] == "stream"


@pytest.mark.parametrize("name,expected", [
    ("Batch 2023-27 candidates.xlsx", 2027), ("ilide.info-kpit2026-pr_a7fe32926b65640363c85c98f5940db6.pdf", 2026),
    ("1st-Year-Student-List.pdf", None), ("GD-Schedule-KL-University-19th-June.pdf", None),
])
def test_year_from_file_name(name, expected):
    assert im.description_year(SimpleNamespace(original_filename=name, sheet_name=None, file_type="xlsx",
                                               stored_path="")) == expected


def _split_pdf(path):
    """A grid PDF in two halves: page 1 = Name + Stream, page 2 = Contact No + Email ID for the same people."""
    import fitz
    doc = fitz.open()

    def grid(page, rows, xs):
        y = 60
        for row in rows:
            for x0, x1, text in zip(xs, xs[1:], row):
                page.draw_rect(fitz.Rect(x0, y, x1, y + 18), color=(0, 0, 0), width=0.5)
                page.insert_text((x0 + 3, y + 13), text, fontsize=9)
            y += 18
    grid(doc.new_page(width=600, height=400), [["Sr.no", "Student Name", "Streamname"], ["1", "Ankit Ranjan", "CSE"],
                                               ["2", "Riya Sen", "Law - LLB"]], [40, 100, 300, 500])
    grid(doc.new_page(width=600, height=400), [["Contact No", "Email ID"], ["8603995362", "ankit.r@example.org"],
                                               ["8160093054", "riya.sen@example.org"]], [40, 200, 450])
    doc.save(str(path))


def test_split_pdf_halves_joined(tmp_path):
    p = tmp_path / "kpit2026 list.pdf"
    _split_pdf(p)
    df = im.read_pdf(Path(p))
    assert list(df.columns) == ["Sr.no", "Student Name", "Streamname", "Contact No", "Email ID"]
    assert list(df["Student Name"]) == ["Ankit Ranjan", "Riya Sen"]
    assert list(df["Email ID"]) == ["ankit.r@example.org", "riya.sen@example.org"]


def test_split_pdf_end_to_end_with_rules(client, admin, tmp_path):
    p = tmp_path / "kpit2026 list.pdf"
    _split_pdf(p)
    r = client.post("/api/imports", headers=admin, files={"file": ("kpit2026 list.pdf", p.read_bytes(), "application/pdf")})
    for _ in range(100):
        j = client.get(f"/api/imports/{r.json()['id']}", headers=admin).json()
        if j["status"] in ("previewed", "failed"):
            break
        time.sleep(0.05)
    assert j["status"] == "previewed", j
    assert j["stats"]["total_records"] == 2 and j["stats"]["batch_from_file"] == 2026
    rows = {x["data"]["full_name"]: x for x in client.get(f"/api/imports/{j['id']}/rows", headers=admin).json()["items"]}
    ankit = rows["Ankit Ranjan"]
    assert ankit["data"]["email"] == "ankit.r@example.org" and ankit["data"]["mobile"] == "+918603995362"
    assert ankit["data"]["qualification"] == "B.Tech" and ankit["data"]["passing_year"] == 2026
    assert {"course_from_stream", "batch_from_file"} <= set(ankit["issues"])
    assert rows["Riya Sen"]["data"]["qualification"] == "Others"


def test_heading_lines_are_not_candidates(client, admin):
    csv = "Name,Email,Course\nSlot - 1,,\nHead Line One,head.one@example.org,B.Tech\n,,\nSection B,,\nHead Line Two,head.two@example.org,MBA\n"
    r = client.post("/api/imports", headers=admin, files={"file": ("slots.csv", io.BytesIO(csv.encode()), "text/csv")})
    for _ in range(100):
        j = client.get(f"/api/imports/{r.json()['id']}", headers=admin).json()
        if j["status"] in ("previewed", "failed"):
            break
        time.sleep(0.05)
    # "Slot - 1" / "Section B" fill only the name column: they stay, but a fully empty line is dropped
    names = [x["data"]["full_name"] for x in client.get(f"/api/imports/{j['id']}/rows", headers=admin).json()["items"]]
    assert None not in names and "Head Line One" in names and "Head Line Two" in names
