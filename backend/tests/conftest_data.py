"""Synthetic test/demo data (no side effects on import)."""
import random
from pathlib import Path


def make_sample_excel(path: Path, n_btech_2023: int = 230) -> dict:
    """Synthetic student file with realistic messiness. Returns expectations."""
    from openpyxl import Workbook
    rnd = random.Random(42)
    wb = Workbook()
    ws = wb.active
    ws.append(["Student Name", "Email ID", "Contact No", "Degree", "College/University", "Year of Passing", "City"])
    btech_variants = ["BTech", "B.Tech", "Bachelor of Technology", "B. Tech (CSE)", "b.tech"]
    year_variants = ["2023", 2023, "Batch 2019-2023", "Class of 2023", "'23"]
    rows = []
    for i in range(n_btech_2023):
        yv = year_variants[i % 5]
        rows.append([f"Btech Student {i}", f"btech{i}@example.com", f"98{rnd.randint(10000000, 99999999)}",
                     btech_variants[i % len(btech_variants)], f"College {i % 7}", yv, "Pune"])
    for i in range(20):
        rows.append([f"MBA Student {i}", f"mba{i}@example.com", f"+91 97{rnd.randint(10000000, 99999999)}",
                     "Master of Business Administration", "IIM X", 2024, "Delhi"])
    for i in range(10):
        rows.append([f"BCA Student {i}", f"bca{i}@example.com", f"0{rnd.randint(7000000000, 7999999999)}",
                     "BCA", "College B", "2022", "Mumbai"])
    rows.append(["MCA Person", "mca@example.com", "9876500000", "M.C.A", "College M", "2025", "Noida"])
    rows.append(["BBA Person", "bba@example.com", "9876500001", "bba", "College N", "2026", "Jaipur"])
    rows.append(["Other Degree", "other@example.com", "9876500002", "B.Sc Physics", "College O", "2024", "Agra"])
    rows.append(["No Qual", "noqual@example.com", "9876500003", "", "College O", "", "Agra"])
    rows.append(["Ambiguous Year", "amb@example.com", "9876500004", "MBA", "College O", "2021 or 2022", "Agra"])
    rows.append(["Bad Email", "not-an-email", "9876500005", "BCA", "College P", "2023", "Agra"])
    rows.append(["Bad Phone", "badphone@example.com", "12345", "BCA", "College P", "2023", "Agra"])
    rows.append(["Dup In File", "btech0@example.com", "9000000000", "BTech", "College 0", "2023", "Pune"])
    for r in rows:
        ws.append(r)
    wb.save(path)
    return {"total": len(rows), "btech_2023": n_btech_2023, "mba": 21, "in_file_dupes": 1}
