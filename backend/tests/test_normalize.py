from datetime import datetime

import pytest

from app.services.normalize import (
    extract_passing_year, normalize_email, normalize_phone, normalize_qualification,
)
from app.services.importer import suggest_mapping
from app.services.assignment import AssignmentError, plan_distribution


@pytest.mark.parametrize("raw,expected", [
    ("BTech", "B.Tech"), ("B.Tech", "B.Tech"), ("Bachelor of Technology", "B.Tech"), ("B. Tech (CSE)", "B.Tech"),
    ("b.tech", "B.Tech"), ("MBA", "MBA"), ("M.B.A", "MBA"), ("Master of Business Administration", "MBA"),
    ("MBA (Finance)", "MBA"), ("BCA", "BCA"), ("Bachelor of Computer Applications", "BCA"), ("BBA", "BBA"),
    ("MCA", "MCA"), ("M.C.A", "MCA"), ("M.Tech", "Others"), ("B.Sc", "Others"), ("B.E.", "Others"),
    ("", "Unknown"), (None, "Unknown"), ("N/A", "Unknown"), ("Embassy staff", "Others"), ("MBBS", "Others"),
])
def test_qualification(raw, expected):
    assert normalize_qualification(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("2023", 2023), (2023, 2023), (2023.0, 2023), ("2023.0", 2023), ("Batch 2019-2023", 2023),
    ("2020 - 2024", 2024), ("2023-24", 2024), ("Class of 2024", 2024),  # company rule: a range -> its end year
    # Real-world formats from the Azisly.ai data collection sheet
    ("Passout 2025", 2025), ("Passout 2026 (2025 Assessment)", 2026), ("2026 Passout (2022 Admission)", 2026),
    ("Passout 2027 (Batch 2023-27)", 2027), ("1st Year (Batch 2023-27)", 2027), ("Admission 2024 (Batch 2024-28)", 2028),
    ("3rd Year (Div A, Batch 2022-26)", 2026), ("Graduated 2020 (MIB 2023-25)", 2025), ("2022(Pass out)", 2022),
    ("BE pass-out 2024", 2024), ("Graduating 2022", 2022), ("Batch 2029", 2029), ("Placement 2026 batch (per file title)", 2026),
    ("2nd Year (AY 2025-26)", 2026), ("3rd Year / V Sem (Batch 2023-2024)", 2024), ("2024-25", 2025),
    ("2023-2027", 2027), ("2023-27", 2027), ("Batch 2023 – 27", 2027),
    ("Session 2022-23", 2023), ("Admission 2022", None), ("2025 admission", None), ("FE 2026 (per file title)", None),
    ("First Year Student", None), ("IV B.Tech", None), ("Semester I – 2022", None), ("V Sem (AY 2025-26)", 2026),
    ("2020–2022 / 2021–2023 / 2022–2024 cohorts", None), ("BE pass-out NA", None), ("'25", 2025), ("Passed out in 2022", 2022),
    (datetime(2024, 6, 1), 2024), ("15/06/2024", 2024), ("2021 or 2022", None), ("", None), (None, None),
    ("23", None), ("final year", None),
])
def test_passing_year(raw, expected):
    assert extract_passing_year(raw) == expected


def test_email_phone():
    assert normalize_email(" John.Doe@Example.COM ") == ("john.doe@example.com", True)
    assert normalize_email("not-an-email")[1] is False
    assert normalize_email("") == (None, True)
    assert normalize_phone("9876543210") == ("+919876543210", True)
    assert normalize_phone("+91 98765 43210") == ("+919876543210", True)
    assert normalize_phone("09876543210") == ("+919876543210", True)
    assert normalize_phone(919876543210.0) == ("+919876543210", True)
    assert normalize_phone("12345")[1] is False
    assert normalize_phone("5876543210")[1] is False  # Indian mobiles start 6-9


def test_column_mapping():
    m = suggest_mapping(["Student Name", "Email ID", "Contact No", "Degree", "College/University",
                         "Year of Passing", "City", "Random"])
    assert m == {"Student Name": "full_name", "Email ID": "email", "Contact No": "mobile", "Degree": "qualification",
                 "College/University": "college", "Year of Passing": "passing_year", "City": "location",
                 "Random": None}


def test_distribution_methods():
    leads = list(range(1, 1001))
    emps = [1, 2, 3, 4]
    eq = plan_distribution(leads, emps, "equal")
    assert [len(v) for v in eq.values()] == [250, 250, 250, 250]
    custom = plan_distribution(leads, emps, "custom", {1: 300, 2: 200, 3: 250, 4: 250})
    assert [len(v) for v in custom.values()] == [300, 200, 250, 250]
    rr = plan_distribution(list(range(10)), emps, "round_robin")
    assert [len(v) for v in rr.values()] == [3, 3, 2, 2]
    all_ids = [i for v in custom.values() for i in v]
    assert len(all_ids) == len(set(all_ids)) == 1000  # no lead in two buckets
    with pytest.raises(AssignmentError):
        plan_distribution(leads[:10], emps, "custom", {1: 11})
    with pytest.raises(AssignmentError):
        plan_distribution(leads, [1, 2], "bulk")
    with pytest.raises(AssignmentError):
        plan_distribution([1, 2, 3], [1, 2], "manual", manual={1: [1, 2], 2: [2]})


@pytest.mark.parametrize("raw,expected", [
    ("hridaychawla.pott@gnail.com", "hridaychawla.pott@gmail.com"),
    ("someone@gmial.com", "someone@gmail.com"),
    ("someone@gamil.com", "someone@gmail.com"),
    ("someone@gmail.co", "someone@gmail.com"),
    ("someone@gmail.con", "someone@gmail.com"),
    ("someone@gmail.cm", "someone@gmail.com"),
    ("someone@gmail.comm", "someone@gmail.com"),
    ("someone@gmailcom", "someone@gmail.com"),
    ("someone@gmai.com", "someone@gmail.com"),
    ("someone@gmaill.com", "someone@gmail.com"),
    ("Some.One@GMAIL.COM.", "some.one@gmail.com"),
    # real other domains are never changed
    ("someone@mail.com", "someone@mail.com"),
    ("someone@email.com", "someone@email.com"),
    ("someone@ymail.com", "someone@ymail.com"),
    ("someone@gmx.com", "someone@gmx.com"),
    ("someone@googlemail.com", "someone@googlemail.com"),
    ("someone@bmu.edu.in", "someone@bmu.edu.in"),
    ("someone@azisly.ai", "someone@azisly.ai"),
    ("someone@outlook.com", "someone@outlook.com"),
    ("someone@yahoo.co.in", "someone@yahoo.co.in"),
])
def test_gmail_typos_corrected(raw, expected):
    from app.services.normalize import normalize_email
    email, ok = normalize_email(raw)
    assert email == expected and ok
