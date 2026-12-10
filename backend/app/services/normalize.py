"""Normalization of raw student data. When a value is missing or ambiguous we return Unknown/None
rather than guessing."""
from __future__ import annotations

import re
from datetime import date, datetime

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
EMPTY_TOKENS = {"", "na", "n/a", "nil", "none", "null", "-", "--", "nan", "not available", "unknown"}

# Order matters: more specific patterns first. Matching is done on a lower-case, letters-only string.
_QUAL_PATTERNS: list[tuple[str, list[str]]] = [
    ("B.Tech", ["btech", "bacheloroftechnology"]),
    ("MCA", ["mca", "masterofcomputerapplication", "masterscomputerapplication"]),
    ("BCA", ["bca", "bachelorofcomputerapplication"]),
    ("MBA", ["mba", "masterofbusinessadministration", "mastersofbusinessadministration",
             "mastersinbusinessadministration"]),
    ("BBA", ["bba", "bachelorofbusinessadministration"]),
]


def is_empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and value != value:  # NaN
        return True
    return str(value).strip().lower() in EMPTY_TOKENS


def clean_str(value) -> str | None:
    if is_empty(value):
        return None
    s = re.sub(r"\s+", " ", str(value)).strip()
    return s or None


def normalize_qualification(value) -> str:
    """Map free-text qualification to B.Tech/MBA/BCA/BBA/MCA/Others, or Unknown when missing.
    Company rule: with no course named, an engineering stream (CSE, CS, AIML, Data Science, Computer Science,
    ...Engineering) means B.Tech."""
    if is_empty(value):
        return "Unknown"
    compact = re.sub(r"[^a-z]", "", str(value).lower())
    if not compact:
        return "Unknown"
    for label, patterns in _QUAL_PATTERNS:
        for p in patterns:
            if p in compact:
                # Guard short codes against being part of an unrelated word ("embassy", "mbbs" etc.)
                if len(p) <= 5 and not _token_match(str(value), p):
                    continue
                return label
    if is_engineering_stream(value):
        return "B.Tech"
    return "Others"


# Streams that mean B.Tech when no course is given (company rule). Short codes must be whole words.
_STREAM_WORDS = ("cse", "cs", "aiml", "aids", "ai ml", "ai & ml", "ai&ml", "ai/ml", "ai-ml", "ai and ml",
                 # engineering branch codes (company rule): IT, ECE, EEE, EE, EC, EIE, ETC, ENTC, ME, MECH, CE,
                 # CIVIL, CHE, MME, MTE, AE, AERO, AUTO, IPE, BT, ICE, EN
                 "it", "ece", "eee", "ee", "ec", "eie", "etc", "entc", "extc", "me", "mech", "ce", "civil", "che",
                 "mme", "mte", "ae", "aero", "auto", "ipe", "bt", "ice", "en")
_STREAM_PHRASES = ("data science", "computer science", "artificial intelligence", "machine learning", "engineering",
                   "information technology", "electronics", "electrical", "mechanical", "mechatronics",
                   "instrumentation", "telecommunication", "metallurg", "aeronautic", "automobile", "biotechnology")
# ...but never when another (non-B.Tech) degree is named. "M.E" needs the dot/space: plain "ME" is Mechanical.
_OTHER_DEGREE = re.compile(r"\b(m\.?\s?tech|m\.\s?e\b|m\s+e\b|m\.?\s?sc|b\.?\s?sc|master|phd|ph\.?d|diploma|mba|bba|"
                           r"bca|mca|llb|b\.?\s?com|b\.?\s?a\b|m\.?\s?a\b|polytechnic)", re.I)


def is_engineering_stream(value) -> bool:
    """True for CSE / CS / AIML / Data Science / Computer Science / ...Engineering streams (no other degree named)."""
    if is_empty(value):
        return False
    s = str(value).lower()
    if _OTHER_DEGREE.search(s):
        return False
    if any(p in s for p in _STREAM_PHRASES):
        return True
    return any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", s) for w in _STREAM_WORDS)


def _token_match(raw: str, code: str) -> bool:
    """True if the short code appears as its own token: dots removed, single letters joined
    ("B. Tech" -> btech, "M.B.A" / "M B A" -> mba), other words left apart ("B.Tech CSE" stays "btech cse")."""
    s = raw.lower().replace(".", " ")
    s = re.sub(r"\b([a-z])\s+(?=tech\b|com\b|sc\b)", r"\1", s)  # b tech -> btech, b com, b sc
    s = re.sub(r"\b([a-z])\s+(?=[a-z]\b)", r"\1", s)             # m b a -> mba
    s = re.sub(r"\b([a-z])\s+(?=[a-z]\b)", r"\1", s)
    return re.search(rf"(?<![a-z]){code}(?![a-z])", s) is not None


_YEAR_RE = re.compile(r"(?<!\d)(19[89]\d|20[0-4]\d)(?!\d)")
_SHORT_YEAR_RE = re.compile(r"['’](\d{2})(?!\d)")
_RANGE_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*(?:-|–|—|to|/)\s*((?:19|20)?\d{2})(?!\d)")
_PASS_KW = r"(?:pass(?:ed)?\s*-?\s*out|passing|graduating|class\s+of)"
_PASS_AFTER_RE = re.compile(_PASS_KW + r"[^0-9(]{0,15}((?:19|20)\d{2})(?!\d)")  # never reach into "(...)"
_PASS_BEFORE_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*\(?\s*" + _PASS_KW)
# Phrases describing the CURRENT year of study or admission - these don't give a graduation year on their own
_STUDY_RE = re.compile(r"\b(?:1st|2nd|3rd|4th|first|second|third|fourth|final|i{1,3}|iv|v|vi)\s+(?:year|sem)\b|"
                       r"\bsem(?:ester)?\b|\ba\.?\s?y\.?\b|\b(?:fe|se|te)\b|\badmission\b|\bsession\b|\byear\s+student\b")


def extract_passing_year(value, min_year: int = 1990, max_year: int = 2040) -> int | None:
    """Extract a graduation year. Returns None (Unknown) if missing or ambiguous."""
    if is_empty(value):
        return None
    if isinstance(value, (datetime, date)):
        return value.year if min_year <= value.year <= max_year else None
    if isinstance(value, (int, float)):
        n = int(value)
        if n == value and min_year <= n <= max_year:
            return n
        return None
    s = str(value).strip()
    if re.fullmatch(r"\d{4}\.0+", s):
        s = s.split(".")[0]
    low = s.lower()
    # 1. Explicit pass-out / graduating year wins: "Passout 2026 (2025 Assessment)", "2026 Passout (2022 Admission)"
    explicit = {int(m.group(1)) for rx in (_PASS_AFTER_RE, _PASS_BEFORE_RE) for m in rx.finditer(low)}
    explicit = {y for y in explicit if min_year <= y <= max_year}
    if len(explicit) == 1:
        return explicit.pop()
    if len(explicit) > 1:
        return None
    # 2. Company rule: a year range gives the pass-out year as its END year: "2023-2027" / "2023-27" -> 2027,
    #    "2025-26" -> 2026. Two different ranges in one value are ambiguous -> Unknown.
    ends = set()
    for m in _RANGE_RE.finditer(low):
        start, end = int(m.group(1)), m.group(2)
        end_year = int(end) if len(end) == 4 else int(m.group(1)[:2] + end)
        if start <= end_year:
            ends.add(end_year)
    if ends:
        ends = {e for e in ends if min_year <= e <= max_year}
        return ends.pop() if len(ends) == 1 else None
    # 3. Current year of study / semester / admission year alone -> Unknown (don't guess)
    if _STUDY_RE.search(low):
        return None
    years = {int(y) for y in _YEAR_RE.findall(s)}
    years = {y for y in years if min_year <= y <= max_year}
    if len(years) == 1:
        return years.pop()
    if len(years) > 1:
        return None  # ambiguous
    m = _SHORT_YEAR_RE.search(s)  # "Batch of '24"
    if m:
        y = 2000 + int(m.group(1))
        return y if min_year <= y <= max_year else None
    return None


GMAIL = "gmail.com"
# Real email domains that look like a Gmail typo but are NOT one: never changed.
_NOT_GMAIL = {"gmail.com", "googlemail.com", "mail.com", "email.com", "ymail.com", "gmx.com", "gmx.net", "gmx.de",
              "hmail.com", "fmail.com", "zmail.com", "gamil.org"}


def _distance(a: str, b: str) -> int:
    """Edit distance counting a swap of two neighbouring letters as one change (gmial -> gmail = 1)."""
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[len(a)][len(b)]


def fix_gmail_domain(domain: str) -> str:
    """'gnail.com', 'gmial.com', 'gmail.co', 'gmail.con', 'gmailcom', 'gmail' ... -> 'gmail.com'.
    Only near-misses of gmail.com that start with 'g' (how these typos happen), never a real other domain."""
    d = domain.strip(".")
    if d in _NOT_GMAIL or not d.startswith("g"):
        return domain if d != GMAIL else GMAIL
    if d in ("gmail", "gmai", "gmal", "gmial", "gamil") or _distance(d, GMAIL) <= 2:
        return GMAIL
    return domain


def normalize_email(value) -> tuple[str | None, bool]:
    """Returns (normalized_email, is_valid). Missing -> (None, True). Misspelt Gmail addresses are corrected."""
    s = clean_str(value)
    if s is None:
        return None, True
    s = s.strip().strip("<>").lower().replace(" ", "")
    if s.startswith("mailto:"):
        s = s[7:]
    s = s.rstrip(".")
    if s.count("@") == 1:
        local, domain = s.split("@")
        s = f"{local}@{fix_gmail_domain(domain)}"
    return s, bool(EMAIL_RE.match(s))


def normalize_phone(value, default_country: str = "91") -> tuple[str | None, bool]:
    """Returns (E.164 phone, is_valid). Indian 10-digit mobiles are normalized to +91XXXXXXXXXX."""
    if is_empty(value):
        return None, True
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    raw = str(value).strip()
    if re.fullmatch(r"\d+\.0+", raw):
        raw = raw.split(".")[0]
    # If multiple numbers are given ("98xxx / 97xxx"), take the first
    raw = re.split(r"[,/;]| or ", raw)[0]
    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return raw, False
    if not has_plus:
        if len(digits) == 11 and digits.startswith("0"):
            digits = digits[1:]
        if len(digits) == 12 and digits.startswith(default_country):
            digits = digits[2:]
        if len(digits) == 10:
            valid = digits[0] in "6789"
            return f"+{default_country}{digits}", valid
        return digits, False
    if digits.startswith(default_country) and len(digits) == 12:
        return f"+{digits}", digits[2] in "6789"
    return f"+{digits}", 8 <= len(digits) <= 15
