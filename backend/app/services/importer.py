"""Student data import: parse -> map columns -> normalize -> validate -> detect duplicates -> stage
-> preview/correct -> commit in batches."""
from __future__ import annotations

import difflib
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ConsentRecord, ImportError, ImportJob, ImportRow, Student
from .normalize import (
    clean_str, extract_passing_year, is_engineering_stream, normalize_email, normalize_phone, normalize_qualification,
)

settings = get_settings()

STANDARD_FIELDS = [
    "full_name", "email", "mobile", "qualification", "stream", "college", "passing_year", "location",
    "skills", "data_source", "email_opt_in", "whatsapp_opt_in",
]

SYNONYMS: dict[str, list[str]] = {
    "full_name": ["name", "full name", "student name", "candidate name", "student", "candidate",
                  "applicant name", "fullname", "name of student", "name of candidate"],
    "first_name": ["first name", "firstname", "given name", "fname"],
    "last_name": ["last name", "lastname", "surname", "family name", "lname"],
    "email": ["email", "e-mail", "email id", "email address", "mail", "mail id", "emailid",
              "e mail", "personal email", "student email", "candidate email"],
    "mobile": ["mobile", "phone", "mobile number", "phone number", "contact", "contact number",
               "contact no", "mobile no", "phone no", "whatsapp", "whatsapp number", "cell", "telephone"],
    "qualification": ["qualification", "degree", "course", "education", "highest qualification",
                      "academic qualification", "program", "programme", "branch degree", "graduation",
                      "graduation degree", "ug degree", "ug course", "course name", "degree name"],
    # stream / branch: used for the course rule (CSE, AIML, Data Science, ...Engineering -> B.Tech)
    "stream": ["stream", "branch", "specialization", "specialisation", "specializations", "department", "dept",
               "discipline", "major", "streamname", "stream name", "graduation stream", "branch name"],
    "college": ["college", "university", "college name", "institute", "institution", "college/university",
                "university name", "school", "campus"],
    "passing_year": ["passing year", "year of passing", "batch", "graduation year", "passout year",
                     "pass out year", "passing batch", "yop", "graduation batch", "year", "passout"],
    "location": ["location", "city", "state", "address", "current location", "place", "district", "region"],
    "skills": ["skills", "skill set", "key skills", "technical skills", "skillset"],
    "data_source": ["source", "data source", "lead source"],
    "email_opt_in": ["email consent", "email opt in", "email optin", "email subscribed"],
    "whatsapp_opt_in": ["whatsapp consent", "whatsapp opt in", "whatsapp optin"],
}
_ALL_TARGETS = list(SYNONYMS.keys())


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/]+", " ", str(h).lower())).strip()


def suggest_mapping(columns: list[str]) -> dict[str, str | None]:
    """Map source column -> standard field (or None to ignore). Exact synonym match first, then fuzzy."""
    mapping: dict[str, str | None] = {}
    used: set[str] = set()
    lookup = {_norm_header(s): field for field, syns in SYNONYMS.items() for s in syns + [field]}
    for col in columns:
        h = _norm_header(col)
        field = lookup.get(h)
        if field and field not in used:
            mapping[col] = field
            used.add(field)
    # a column NAMED like a stream / branch / specialization is the stream, even when it also says "graduation"
    for col in columns:
        h = _norm_header(col).replace("/", " ")
        if col not in mapping and "stream" not in used and re.search(
                r"\b(stream|streamname|branch|speciali[sz]ations?|department|discipline)\b", h):
            mapping[col] = "stream"
            used.add("stream")
    for col in columns:
        if col in mapping:
            continue
        h = _norm_header(col)
        best, score = None, 0.0
        for cand, field in lookup.items():
            if field in used:
                continue
            s = difflib.SequenceMatcher(None, h, cand).ratio()
            if cand in h.split() or (len(cand) > 4 and cand in h):
                s = max(s, 0.85)
            if s > score:
                best, score = field, s
        if best and score >= 0.78:
            mapping[col] = best
            used.add(best)
        else:
            mapping[col] = None
    return mapping


# --------------------------------------------------------------------------- parsing
def store_upload(tenant_id: int, filename: str, fileobj) -> Path:
    ext = Path(filename).suffix.lower()
    dest_dir = Path(settings.storage_dir) / "imports" / str(tenant_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{uuid.uuid4().hex}{ext}"
    with dest.open("wb") as f:
        shutil.copyfileobj(fileobj, f)
    return dest


def list_sheets(path: Path) -> list[str]:
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return []
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def resolve_sheet(sheets: list[str], wanted: str | None) -> str | None:
    """Exact (case/space-insensitive) match first, then a unique prefix match ("final" -> "Final Sheet")."""
    if not wanted:
        return None
    w = wanted.strip().lower()
    exact = [s for s in sheets if s.strip().lower() == w]
    if exact:
        return exact[0]
    prefix = [s for s in sheets if s.strip().lower().startswith(w)]
    if len(prefix) == 1:
        return prefix[0]
    raise ValueError(f"Sheet '{wanted}' not found (or ambiguous). Available sheets: {', '.join(sheets)}")


def read_file(path: Path, sheet_name: str | None = None) -> pd.DataFrame:
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm") and sheet_name:
        return pd.read_excel(path, sheet_name=resolve_sheet(list_sheets(path), sheet_name), dtype=object)
    if ext in (".xlsx", ".xlsm"):
        frames = pd.read_excel(path, sheet_name=None, dtype=object)
        frames = [f for f in frames.values() if not f.dropna(how="all").empty]
        if not frames:
            return pd.DataFrame()
        # Sheets with identical headers are concatenated; otherwise the first non-empty sheet is used.
        first_cols = list(frames[0].columns)
        same = [f for f in frames if list(f.columns) == first_cols]
        return pd.concat(same, ignore_index=True)
    if ext in (".csv", ".txt"):
        return read_delimited(path)
    if ext == ".pdf":
        return read_pdf(path)
    raise ValueError(f"Unsupported file type: {ext}. Use .xlsx, .csv, .txt or .pdf")


SEPARATORS = [",", "\t", ";", "|"]


def _decode(raw: bytes) -> str:
    """Text of a .csv/.txt file. Excel's 'Unicode Text (.txt)' is UTF-16; others are UTF-8 or Windows text."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("Could not read the file's text (unknown character encoding)")


def detect_separator(text: str) -> str:
    """The column separator of a table in text form: comma, tab, semicolon or '|'. Picks the one that splits the
    first lines into the same number (>1) of columns; else the one most used in the header line."""
    import csv
    lines = [ln for ln in text.splitlines() if ln.strip()][:30]
    if not lines:
        return ","
    try:
        return csv.Sniffer().sniff("\n".join(lines), delimiters="".join(SEPARATORS)).delimiter
    except csv.Error:
        pass
    best = max(SEPARATORS, key=lambda s: (len({ln.count(s) for ln in lines}) == 1 and lines[0].count(s) > 0,
                                          lines[0].count(s)))
    return best if lines[0].count(best) else ","


def read_delimited(path: Path) -> pd.DataFrame:
    """A table saved as text (.csv or .txt), separated by commas, tabs, semicolons or '|' (detected)."""
    import io
    text = _decode(path.read_bytes())
    sep = detect_separator(text)
    return pd.read_csv(io.StringIO(text), sep=sep, dtype=object, keep_default_na=False, skipinitialspace=True,
                       skip_blank_lines=True)


def read_pdf(path: Path) -> pd.DataFrame:
    import pdfplumber

    # A PDF may hold the table in parts with their own header: the same columns repeated per page, or a wide
    # table split in two (pages 1-5: Name, Stream... / pages 6-10: Contact No, Email ID for the same people).
    parts: list[tuple[list[str], list[list[str]]]] = []
    with pdfplumber.open(path) as pdf:
        has_text = False
        for page in pdf.pages:
            if (page.extract_text() or "").strip():
                has_text = True
            for table in page.extract_tables():
                for r in table:
                    cells = [clean_str(c) or "" for c in r]
                    if not any(cells):
                        continue
                    known = next((p for p in parts if p[0] == cells), None)
                    if known is not None:
                        parts.remove(known)  # repeated header on a new page: continue that part
                        parts.append(known)
                    elif not parts or _looks_like_header(cells):
                        parts.append((cells, []))
                    else:
                        parts[-1][1].append(cells)
    parts = [p for p in parts if p[1]]
    header, rows = None, []
    if parts:
        header, rows = parts[0]
        for h, rs in parts[1:]:
            if len(rs) == len(rows):  # same people, more columns: join side by side
                w, hw = len(header), len(h)
                header = header + h
                rows = [(a + [""] * w)[:w] + (b + [""] * hw)[:hw] for a, b in zip(rows, rs)]
            else:  # another block of people with other columns: add below (columns matched by name)
                extra = [c for c in h if c not in header]
                header = header + extra
                rows = rows + [[r[h.index(c)] if c in h and h.index(c) < len(r) else "" for c in header] for r in rs]
    if header and rows:
        width = len(header)
        rows = [(r + [""] * width)[:width] for r in rows]
        return pd.DataFrame(rows, columns=[h or f"column_{i+1}" for i, h in enumerate(header)])
    if not has_text:
        return read_pdf_ocr(path)
    # a table without full grid lines (columns only lined up / separated by spacing): read it by word positions
    df = read_pdf_layout(path)
    if df is not None:
        return df
    raise ValueError("No table of candidates found in the PDF: it needs a header row (e.g. Name, Email, Mobile) "
                     "and one candidate per line.")


_HEADER_WORDS = ("name", "email", "e-mail", "mail", "mobile", "phone", "contact")


def _looks_like_header(cells: list[str]) -> bool:
    """A table row that is a header (column titles), not a candidate: names a contact/name column and holds no
    email address or long number."""
    text = " ".join(cells).lower()
    if "@" in text or re.search(r"\d{6,}", text):
        return False
    return sum(1 for c in cells if c) >= 2 and any(k in text for k in _HEADER_WORDS)


def _cluster(xs: list[float], tol: float = 3.0) -> list[float]:
    out: list[float] = []
    for x in sorted(xs):
        if not out or x - out[-1] > tol:
            out.append(x)
    return out


def _page_lines(page) -> list[list[dict]]:
    """Words of a page grouped into text lines (same vertical position), left to right."""
    lines: list[list[dict]] = []
    for w in sorted(page.extract_words(keep_blank_chars=False, use_text_flow=False), key=lambda w: (w["top"], w["x0"])):
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= 3:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(ln, key=lambda w: w["x0"]) for ln in lines]


def _ruled_edges(page) -> list[float]:
    """x positions of the column lines drawn on a page (thin vertical rects/lines, or the sides of header boxes)."""
    xs: list[float] = []
    for r in page.rects:
        if r["x1"] - r["x0"] < 3:
            xs.append((r["x0"] + r["x1"]) / 2)
        elif r["bottom"] - r["top"] < 40:  # a header/cell box: its sides are column borders
            xs += [r["x0"], r["x1"]]
    xs += [ln["x0"] for ln in page.lines if abs(ln["x1"] - ln["x0"]) < 1]
    return _cluster(xs)


def _gap_edges(lines: list[list[dict]], width: float) -> list[float]:
    """Column borders from spacing: x positions that (almost) no word covers on any data line."""
    if not lines:
        return []
    cover = [0] * (int(width) + 2)
    for ln in lines:
        for w in ln:
            for x in range(max(0, int(w["x0"])), min(len(cover), int(w["x1"]) + 1)):
                cover[x] += 1
    limit = max(1, len(lines) // 50)
    edges, start = [], None
    for x, c in enumerate(cover):
        if c < limit and start is None:
            start = x
        elif c >= limit and start is not None:
            if x - start >= 4:
                edges.append((start + x) / 2)
            start = None
    return edges


def _cells(line: list[dict], edges: list[float]) -> list[str]:
    import bisect
    cells = [""] * (len(edges) + 1)
    for w in line:
        i = bisect.bisect_right(edges, (w["x0"] + w["x1"]) / 2)
        cells[i] = f"{cells[i]} {w['text']}".strip()
    return cells


def read_pdf_layout(path: Path) -> pd.DataFrame | None:
    """Table in a text PDF without a full grid: find the header line (Name / Email / Mobile...), work out the column
    borders (drawn column lines, else the vertical gaps between columns) and put each word in its column."""
    import pdfplumber
    header: list[str] | None = None
    rows: list[list[str]] = []
    edges: list[float] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            lines = _page_lines(page)
            start = 0
            if header is None:
                for i, ln in enumerate(lines):
                    text = " ".join(w["text"] for w in ln).lower()
                    if len(ln) >= 3 and sum(k in text for k in _HEADER_WORDS) >= 2:
                        start = i + 1
                        hdr_line = ln
                        break
                else:
                    continue  # header not on this page yet (e.g. a cover page)
            page_edges = _ruled_edges(page)
            data = lines[start:]
            if len(page_edges) >= 3:
                edges = page_edges
            elif not edges or header is None:
                edges = _gap_edges(data, page.width)
            if header is None:
                header = _cells(hdr_line, edges)
            for ln in data:
                cells = _cells(ln, edges)
                if cells == header or sum(1 for c in cells if c) < 2:
                    continue
                rows.append(cells)
    if not header or not rows:
        return None
    keep = [i for i in range(len(header)) if header[i] or any(r[i] for r in rows)]
    names = [header[i] or f"column_{n + 1}" for n, i in enumerate(keep)]
    return pd.DataFrame([[r[i] for i in keep] for r in rows], columns=names)


def read_pdf_ocr(path: Path) -> pd.DataFrame:
    """OCR for scanned PDFs: render pages with PyMuPDF, OCR with Tesseract, parse whitespace tables."""
    try:
        import fitz  # PyMuPDF
        import pytesseract
        from PIL import Image
        pytesseract.get_tesseract_version()
    except Exception as exc:  # pragma: no cover - depends on system binary
        raise ValueError("This PDF appears to be scanned and OCR is unavailable "
                         "(install the Tesseract binary on the server).") from exc
    lines: list[str] = []
    doc = fitz.open(path)
    for page in doc:
        pix = page.get_pixmap(dpi=300)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        lines += [l for l in pytesseract.image_to_string(img).splitlines() if l.strip()]
    if len(lines) < 2:
        raise ValueError("OCR could not find any rows in the scanned PDF")
    split = [re.split(r"\s{2,}|\t|\|", l.strip()) for l in lines]
    header = split[0]
    data = [(r + [""] * len(header))[: len(header)] for r in split[1:]]
    return pd.DataFrame(data, columns=header)


# --------------------------------------------------------------------------- normalization
def _parse_bool(v) -> bool | None:
    s = (clean_str(v) or "").lower()
    if s in ("yes", "y", "true", "1", "opt in", "opted in", "subscribed"):
        return True
    if s in ("no", "n", "false", "0", "opt out", "opted out", "unsubscribed"):
        return False
    return None


def normalize_row(raw: dict, mapping: dict[str, str | None], data_source: str | None,
                  fallback_year: int | None = None) -> tuple[dict, list[str]]:
    """One file row -> candidate fields + issues. Company rules: no course but an engineering stream (CSE, CS,
    AIML, Data Science, ...Engineering) -> B.Tech; no batch in the row -> the year in the file's name / title
    (`fallback_year`); a range 2023-2027 / 2023-27 -> 2027."""
    vals: dict = {}
    for col, field in mapping.items():
        if field and col in raw:
            vals[field] = raw[col]
    issues: list[str] = []
    name = clean_str(vals.get("full_name"))
    if not name:
        fn, ln = clean_str(vals.get("first_name")), clean_str(vals.get("last_name"))
        name = " ".join(p for p in (fn, ln) if p) or None
    if not name:
        issues.append("missing_name")
    email, email_ok = normalize_email(vals.get("email"))
    mobile, mobile_ok = normalize_phone(vals.get("mobile"))
    if email and not email_ok:
        issues.append("invalid_email")
    raw_email = (clean_str(vals.get("email")) or "").strip().lower().rstrip(".")
    if email and email_ok and raw_email and raw_email.split("@")[-1] != email.split("@")[-1]:
        issues.append("email_corrected")  # e.g. @gnail.com -> @gmail.com (information only, not a problem)
    if mobile and not mobile_ok:
        issues.append("invalid_mobile")
    if not email and not mobile:
        issues.append("no_contact")
    qual_raw = clean_str(vals.get("qualification"))
    qual = normalize_qualification(qual_raw)
    stream = clean_str(vals.get("stream"))
    if stream and (qual == "Unknown" or (qual == "Others" and is_engineering_stream(stream)
                                         and (not qual_raw or is_engineering_stream(qual_raw)))):
        # no course given: the stream decides (CSE, AIML, Data Science, ...Engineering -> B.Tech; "B.Com" -> Others)
        qual, qual_raw = normalize_qualification(stream), qual_raw or stream
        issues.append("course_from_stream")
    if qual == "Unknown":
        issues.append("missing_qualification")
    year_raw = vals.get("passing_year")
    year = extract_passing_year(year_raw)
    if year is None and clean_str(year_raw) is None and fallback_year:
        year = fallback_year
        issues.append("batch_from_file")  # information only
    elif year is None:
        issues.append("missing_batch" if clean_str(year_raw) is None else "ambiguous_batch")
    data = {
        "full_name": name, "email": email, "email_valid": email_ok, "mobile": mobile,
        "mobile_valid": mobile_ok, "qualification": qual, "qualification_raw": qual_raw, "stream": stream,
        "college": clean_str(vals.get("college")), "passing_year": year,
        "passing_year_raw": clean_str(year_raw), "location": clean_str(vals.get("location")),
        "skills": clean_str(vals.get("skills")),
        "data_source": clean_str(vals.get("data_source")) or data_source,
        "email_opt_in": _parse_bool(vals.get("email_opt_in")),
        "whatsapp_opt_in": _parse_bool(vals.get("whatsapp_opt_in")),
    }
    return data, issues


def _jsonable(v):
    if v is None or (isinstance(v, float) and v != v):
        return None
    if isinstance(v, (datetime,)):
        return v.isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, (int, float, bool, str)):
        return v
    return str(v)


def description_year(job: ImportJob) -> int | None:
    """The batch named in the file's description: its name ("Batch 2023-27 list.xlsx", "kpit2026...pdf"),
    sheet name, or a PDF's title lines above the table. None when none (or several) is given."""
    stem = Path(job.original_filename or "").stem
    stem = re.sub(r"[A-Za-z0-9]{16,}", " ", stem)  # drop long codes / hashes that may hide digit runs
    texts = [stem.replace("_", " "), job.sheet_name or ""]
    if (job.file_type or "").lower() == "pdf":
        try:
            import pdfplumber
            with pdfplumber.open(job.stored_path) as pdf:
                first = (pdf.pages[0].extract_text() or "") if pdf.pages else ""
            for line in first.splitlines()[:4]:  # title lines; stop at the table header
                if sum(k in line.lower() for k in _HEADER_WORDS) >= 2:
                    break
                texts.append(line)
        except Exception:  # noqa: BLE001 - a title we can't read just gives no year
            pass
    for t in texts:
        y = extract_passing_year(t)
        if y and 2000 <= y <= 2040:
            return y
    return None


# --------------------------------------------------------------------------- staging / preview
def stage_import(db: Session, job: ImportJob, mapping: dict[str, str | None] | None = None,
                 chunk: int = 2000) -> ImportJob:
    """Parse the stored file, normalize and stage every row, then detect duplicates."""
    df = read_file(Path(job.stored_path), job.sheet_name)
    df = df.dropna(how="all")
    df.columns = [str(c).strip() for c in df.columns]
    df = df.loc[:, [c for c in df.columns if not (c.startswith("Unnamed:") and df[c].isna().all())]]
    job.source_columns = list(df.columns)
    job.column_mapping = mapping or suggest_mapping(list(df.columns))
    db.query(ImportRow).filter(ImportRow.import_job_id == job.id).delete()
    db.query(ImportError).filter(ImportError.import_job_id == job.id).delete()

    records = df.to_dict(orient="records")
    fallback_year = description_year(job)
    batch: list[ImportRow] = []
    for i, rec in enumerate(records, start=2):  # row 1 is the header in a spreadsheet
        raw = {k: _jsonable(v) for k, v in rec.items()}
        data, issues = normalize_row(raw, job.column_mapping, job.data_source, fallback_year)
        if not data["full_name"] and not data["email"] and not data["mobile"]:
            continue  # a heading / blank line inside the table ("Slot - 1", "Section B"...), not a candidate
        batch.append(ImportRow(import_job_id=job.id, row_number=i, raw=raw, data=data, issues=issues,
                               action="skip" if "missing_name" in issues else "create"))
        if len(batch) >= chunk:
            db.add_all(batch)
            db.flush()
            batch = []
    db.add_all(batch)
    db.flush()
    detect_duplicates(db, job)
    job.stats = {**compute_stats(db, job), "batch_from_file": fallback_year}
    job.status = "previewed"
    job.log = (job.log or []) + [f"{_now()} staged {len(records)} rows"]
    db.commit()
    return job


def detect_duplicates(db: Session, job: ImportJob) -> None:
    rows = db.scalars(select(ImportRow).where(ImportRow.import_job_id == job.id)
                      .order_by(ImportRow.row_number)).all()
    emails = {r.data.get("email") for r in rows if r.data.get("email")}
    mobiles = {r.data.get("mobile") for r in rows if r.data.get("mobile")}
    existing_email: dict[str, int] = {}
    existing_mobile: dict[str, int] = {}
    for chunk_vals, col, target in ((list(emails), Student.email, existing_email),
                                    (list(mobiles), Student.mobile, existing_mobile)):
        for i in range(0, len(chunk_vals), 900):
            part = chunk_vals[i:i + 900]
            for sid, val in db.execute(select(Student.id, col).where(
                    Student.tenant_id == job.tenant_id, col.in_(part))):
                target.setdefault(val, sid)
    seen_email: dict[str, int] = {}
    seen_mobile: dict[str, int] = {}
    seen_bad_email: set[str] = set()
    for r in rows:
        e, m = r.data.get("email"), r.data.get("mobile")
        # Only VALID contact details identify a person. Junk placeholders (e.g. one dummy number repeated on
        # thousands of rows) must not make different students look like duplicates.
        if e and not r.data.get("email_valid", True):
            if e in seen_bad_email or e in existing_email:
                # emails are unique per tenant: keep the row, drop the repeated invalid email (raw value is kept)
                r.data = {**r.data, "email": None, "email_valid": True}
                r.issues = sorted(set(r.issues or []) | {"invalid_email"})
            seen_bad_email.add(e)
            e = None
        if m and not r.data.get("mobile_valid", True):
            m = None
        if r.duplicate_type and r.action == "skip" and r.data.get("full_name"):
            r.action = "create"  # re-evaluated below; un-skips rows that are no longer duplicates
        r.duplicate_type, r.duplicate_student_id = None, None
        # Company rule: the EMAIL identifies a student. A different email = a new student, even when the mobile
        # number is the same (siblings / parents' numbers are shared). The mobile only identifies a row that has
        # no email at all.
        if e:
            existing_id, in_file = existing_email.get(e), e in seen_email
        else:
            existing_id, in_file = (existing_mobile.get(m), m in seen_mobile) if m else (None, False)
        if existing_id:
            r.duplicate_type = "existing"
            r.duplicate_student_id = existing_id
            if r.action == "create":
                r.action = "skip"  # default: don't overwrite; admin may switch to "update"
        elif in_file:
            r.duplicate_type = "in_file"
            r.action = "skip"
        if e and e not in seen_email:
            seen_email[e] = r.row_number
        if m and m not in seen_mobile:
            seen_mobile[m] = r.row_number


def compute_stats(db: Session, job: ImportJob) -> dict:
    rows = db.scalars(select(ImportRow).where(ImportRow.import_job_id == job.id)).all()
    s = {"total_records": len(rows), "new_records": 0, "duplicates": 0, "duplicates_in_file": 0,
         "duplicates_existing": 0, "invalid_emails": 0, "invalid_numbers": 0,
         "missing_qualifications": 0, "missing_batches": 0, "requires_review": 0,
         "to_create": 0, "to_update": 0, "to_skip": 0, "qualification_breakdown": {},
         "batch_breakdown": {}}
    for r in rows:
        iss = set(r.issues or [])
        if r.duplicate_type:
            s["duplicates"] += 1
            s["duplicates_in_file" if r.duplicate_type == "in_file" else "duplicates_existing"] += 1
        else:
            s["new_records"] += 1
        s["invalid_emails"] += "invalid_email" in iss
        s["invalid_numbers"] += "invalid_mobile" in iss
        s["missing_qualifications"] += "missing_qualification" in iss
        s["missing_batches"] += bool(iss & {"missing_batch", "ambiguous_batch"})
        s["requires_review"] += bool(iss & {"invalid_email", "invalid_mobile", "missing_name",
                                           "no_contact", "ambiguous_batch"})
        s[f"to_{r.action}"] += 1
        q = r.data.get("qualification") or "Unknown"
        s["qualification_breakdown"][q] = s["qualification_breakdown"].get(q, 0) + 1
        y = str(r.data.get("passing_year") or "Unknown")
        s["batch_breakdown"][y] = s["batch_breakdown"].get(y, 0) + 1
    s.update({k: v for k, v in (job.stats or {}).items() if k.startswith("committed_")})
    return s


def correct_row(db: Session, row: ImportRow, updates: dict, action: str | None) -> ImportRow:
    """Manual correction: re-run normalization on edited values."""
    data = dict(row.data)
    if "full_name" in updates:
        data["full_name"] = clean_str(updates["full_name"])
    if "email" in updates:
        data["email"], data["email_valid"] = normalize_email(updates["email"])
    if "mobile" in updates:
        data["mobile"], data["mobile_valid"] = normalize_phone(updates["mobile"])
    if "qualification" in updates:
        data["qualification_raw"] = clean_str(updates["qualification"])
        data["qualification"] = normalize_qualification(updates["qualification"])
    if "passing_year" in updates:
        data["passing_year_raw"] = clean_str(updates["passing_year"])
        data["passing_year"] = extract_passing_year(updates["passing_year"])
    for f in ("college", "location", "skills", "data_source"):
        if f in updates:
            data[f] = clean_str(updates[f])
    issues = []
    if not data.get("full_name"):
        issues.append("missing_name")
    if data.get("email") and not data.get("email_valid"):
        issues.append("invalid_email")
    if data.get("mobile") and not data.get("mobile_valid"):
        issues.append("invalid_mobile")
    if not data.get("email") and not data.get("mobile"):
        issues.append("no_contact")
    if data.get("qualification") == "Unknown":
        issues.append("missing_qualification")
    if data.get("passing_year") is None:
        issues.append("missing_batch" if not data.get("passing_year_raw") else "ambiguous_batch")
    # information notes stay while the field they describe wasn't edited
    old = set(row.issues or [])
    for note, field in (("email_corrected", "email"), ("course_from_stream", "qualification"),
                        ("batch_from_file", "passing_year")):
        if note in old and field not in updates:
            issues.append(note)
    row.data, row.issues = data, issues
    if action:
        if action not in ("create", "update", "skip"):
            raise ValueError("action must be create, update or skip")
        if action == "update" and not row.duplicate_student_id:
            raise ValueError("update is only possible for rows that match an existing candidate")
        row.action = action
    return row


# --------------------------------------------------------------------------- commit
_STUDENT_FIELDS = ["full_name", "email", "email_valid", "mobile", "mobile_valid", "qualification",
                   "qualification_raw", "college", "passing_year", "passing_year_raw", "location",
                   "skills", "data_source"]


def commit_import(db: Session, job: ImportJob, user_id: int | None, chunk: int = 1000) -> dict:
    job.status = "committing"
    db.commit()
    created = updated = skipped = failed = 0
    last_id = 0
    while True:
        rows = db.scalars(select(ImportRow).where(ImportRow.import_job_id == job.id,
                                                  ImportRow.id > last_id)
                          .order_by(ImportRow.id).limit(chunk)).all()
        if not rows:
            break
        last_id = rows[-1].id
        for r in rows:
            if r.result:  # already processed (resumable)
                continue
            d = r.data
            if r.action == "skip" or not d.get("full_name"):
                r.result = "skipped"
                skipped += 1
            elif r.action == "update" and r.duplicate_student_id:
                try:
                    with db.begin_nested():
                        st = db.get(Student, r.duplicate_student_id)
                        if not st or st.tenant_id != job.tenant_id:
                            raise ValueError("matched candidate not found")
                        for f in _STUDENT_FIELDS:  # fill only empty/unknown fields; never overwrite data
                            cur = getattr(st, f)
                            if d.get(f) is not None and (cur is None or cur == "Unknown"):
                                setattr(st, f, d[f])
                    r.result = "updated"
                    updated += 1
                except Exception as exc:
                    r.result = "failed"
                    failed += 1
                    db.add(ImportError(import_job_id=job.id, row_number=r.row_number, error=str(exc)[:500]))
        to_create = [r for r in rows if not r.result]
        # Fast path: insert the whole chunk at once. If any row violates a constraint (e.g. an email
        # inserted concurrently), fall back to row-by-row so only the bad rows fail.
        try:
            with db.begin_nested():
                pairs = [(r, _new_student(job, r)) for r in to_create]
                db.add_all([st for _, st in pairs])
                db.flush()
                for r, st in pairs:
                    _add_consents(db, job, r, st, user_id)
                    r.result = "created"
                db.flush()
            created += len(to_create)
        except Exception:
            for r in to_create:
                r.result = None
                try:
                    with db.begin_nested():
                        st = _new_student(job, r)
                        db.add(st)
                        db.flush()
                        _add_consents(db, job, r, st, user_id)
                    r.result = "created"
                    created += 1
                except Exception as exc:
                    r.result = "failed"
                    failed += 1
                    db.add(ImportError(import_job_id=job.id, row_number=r.row_number, error=str(exc)[:500]))
        db.commit()
    job.status = "committed"
    job.committed_at = datetime.now(timezone.utc)
    job.stats = {**(job.stats or {}), "committed_created": created, "committed_updated": updated,
                 "committed_skipped": skipped, "committed_failed": failed}
    job.log = (job.log or []) + [f"{_now()} committed: {created} created, {updated} updated, "
                                 f"{skipped} skipped, {failed} failed"]
    db.commit()
    return job.stats


def _new_student(job: ImportJob, r: ImportRow) -> Student:
    d = r.data
    st = Student(tenant_id=job.tenant_id, import_job_id=job.id, **{f: d.get(f) for f in _STUDENT_FIELDS})
    st.qualification = st.qualification or "Unknown"
    st.email_valid = bool(d.get("email_valid", True))
    st.mobile_valid = bool(d.get("mobile_valid", True))
    st.email_opt_in = True if d.get("email_opt_in") is None else d["email_opt_in"]
    st.whatsapp_opt_in = False if d.get("whatsapp_opt_in") is None else d["whatsapp_opt_in"]
    st.needs_review = bool(set(r.issues or []) & {"invalid_email", "invalid_mobile", "no_contact", "ambiguous_batch"})
    return st


def _add_consents(db: Session, job: ImportJob, r: ImportRow, st: Student, user_id: int | None) -> None:
    for ch in ("email", "whatsapp"):
        v = r.data.get(f"{ch}_opt_in")
        if v is not None:
            db.add(ConsentRecord(tenant_id=job.tenant_id, student_id=st.id, channel=ch,
                                 status="opt_in" if v else "opt_out", source="import", recorded_by=user_id,
                                 notes=f"import job {job.id} row {r.row_number}"))


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
