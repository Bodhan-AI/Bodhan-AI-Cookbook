"""Download the CBSE Class 10 sample papers and marking schemes this recipe uses.

    python fetch_papers.py

The PDFs land in sample_data/, which is git-ignored: the cookbook does not
commit exam papers, so every reader fetches them from CBSE instead.

Session 2025-26 is used because it is the latest year with Hindi-medium
Science and Social Science papers on cbseacademic.nic.in.
"""

import sys
import urllib.request
from pathlib import Path

BASE = "https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/"
FILES = [
    "Science-SQP.pdf", "Science-MS.pdf",
    "Science-SQP_hi.pdf", "Science-MS_hi.pdf",
    "SocialScience-SQP.pdf", "SocialScience-MS.pdf",
    "SocialScience-SQP_hi.pdf", "SocialScience-MS_hi.pdf",
]
OUT = Path(__file__).parent / "sample_data"


def fetch(name: str) -> str:
    dest = OUT / name
    if dest.exists():
        return "already there"
    req = urllib.request.Request(BASE + name, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    # CBSE answers some missing files with an HTML page instead of a 404.
    if not data.startswith(b"%PDF"):
        raise ValueError("response is not a PDF")
    dest.write_bytes(data)
    return f"{len(data) // 1024} KB"


def main() -> int:
    OUT.mkdir(exist_ok=True)
    failed = 0
    for name in FILES:
        try:
            print(f"{name}: {fetch(name)}")
        except Exception as e:  # report every file, then fail at the end
            print(f"{name}: FAILED ({e})", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
