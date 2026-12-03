"""Generate docs/API.md from the FastAPI OpenAPI schema. Run: python scripts/gen_api_docs.py"""
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DATABASE_URL", "sqlite://")
from app.main import app  # noqa: E402

spec = app.openapi()
groups = defaultdict(list)
for path, ops in spec["paths"].items():
    for method, op in ops.items():
        groups[(op.get("tags") or ["other"])[0]].append((path, method.upper(), op))

out = ["# Azisly.ai Platform – REST API Reference", "",
       "Generated from the live OpenAPI schema (`python backend/scripts/gen_api_docs.py`).",
       "Interactive documentation: `/docs` (Swagger UI) and `/redoc`. Raw schema: `/openapi.json`.", "",
       "Authentication: `POST /api/auth/login` returns a bearer token; send `Authorization: Bearer <token>`.",
       "Roles: **admin** (everything), **manager** (students, leads, assignment, campaigns, analytics), "
       "**employee** (only their own assigned leads, follow-ups and notifications).", ""]
for tag in sorted(groups):
    out += [f"## {tag.title()}", "", "| Method | Path | Summary |", "|---|---|---|"]
    for path, method, op in sorted(groups[tag]):
        summary = (op.get("description") or op.get("summary") or "").strip().splitlines()[0] if (op.get("description") or op.get("summary")) else ""
        out.append(f"| {method} | `{path}` | {summary.replace('|', '/')} |")
    out.append("")
dest = Path(__file__).resolve().parent.parent.parent / "docs" / "API.md"
dest.parent.mkdir(exist_ok=True)
dest.write_text("\n".join(out), encoding="utf-8")
print(f"wrote {dest} ({sum(len(v) for v in groups.values())} endpoints)")
