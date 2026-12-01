"""Check publishable files and Git history for CJK characters and private identifiers."""

import argparse
import io
import json
import os
import re
import subprocess
import unicodedata
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import ParseError, fromstring
from zipfile import BadZipFile, ZipFile

from PIL import Image
from pypdf import PdfReader
from pypdf.errors import PdfReadError


CJK = re.compile(
    r"[\u1100-\u11ff\u2e80-\u2fdf\u2ff0-\u31ff\u3400-\u4dbf"
    r"\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff"
    r"\uff66-\uff9f\U00020000-\U0002ffff\U00030000-\U000323af]"
)
EMAIL = re.compile(r"(?<![\w@])[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
PRIVATE_PATH = re.compile(r"(?:/|%2f)(?:Users|home)(?:/|%2f)|[A-Za-z]:[\\/]Users[\\/]", re.IGNORECASE)
ALLOWED_EMAILS = {"noreply@example.com"}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def delimited(data: bytes) -> list[str]:
    return data.decode("utf-8").strip("\0").split("\0") if data else []


def extract_text(path: str, data: bytes) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        pages = (page.extract_text() or "" for page in reader.pages)
        return "\n".join([str(reader.metadata), *pages])
    if suffix == ".xlsx":
        with ZipFile(io.BytesIO(data)) as workbook:
            text = []
            for name in workbook.namelist():
                if name.endswith((".xml", ".rels")):
                    root = fromstring(workbook.read(name))
                    text.extend(root.itertext())
                    for item in root.iter():
                        text.extend(item.attrib.values())
            return "\n".join(text)
    if suffix == ".png":
        with Image.open(io.BytesIO(data)) as picture:
            return "\n".join(str(value) for value in picture.info.values() if isinstance(value, str))
    if suffix == ".json":
        return json.dumps(json.loads(data), ensure_ascii=False)
    return data.decode("utf-8")


def verify(include_history: bool, private_terms: list[str]) -> int:
    counts: Counter = Counter()
    terms = [unicodedata.normalize("NFKC", term).casefold() for term in private_terms if term.strip()]

    def check(label: str, body: str) -> None:
        value = f"{label}\n{body}"
        folded = unicodedata.normalize("NFKC", value).casefold()
        counts.update({
            "CJK": len(CJK.findall(value)),
            "private paths": len(PRIVATE_PATH.findall(value)),
            "unexpected emails": sum(email.casefold() not in ALLOWED_EMAILS for email in EMAIL.findall(value)),
            "private identifiers": sum(folded.count(term) for term in terms),
        })

    def check_file(label: str, data: bytes) -> None:
        counts["files"] += 1
        try:
            check(label, extract_text(label, data))
        except (UnicodeError, ValueError, OSError, KeyError, ParseError, BadZipFile, PdfReadError) as exc:
            print(f"Cannot read public file {label}: {type(exc).__name__}")
            counts["unreadable files"] += 1

    tracked_and_new = delimited(git("ls-files", "-z", "--cached", "--others", "--exclude-standard"))
    for filename in sorted(set(tracked_and_new)):
        file = Path(filename)
        if file.is_symlink():
            check(filename, os.readlink(file))
            counts["files"] += 1
        elif file.is_file():
            check_file(filename, file.read_bytes())
    if include_history and subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"], capture_output=True, check=False
    ).returncode == 0:
        seen: set[tuple[str, str]] = set()
        for revision in git("rev-list", "--all", "HEAD").decode().splitlines():
            counts["commits"] += 1
            check(
                revision,
                git("show", "-s", "--format=%B%n%an%n%ae%n%cn%n%ce", revision).decode("utf-8"),
            )
            for record in delimited(git("ls-tree", "-r", "-z", revision)):
                identity, filename = record.split("\t", 1)
                _, kind, digest = identity.split()
                key = digest, filename
                if kind == "blob" and key not in seen:
                    seen.add(key)
                    check_file(filename, git("cat-file", "blob", digest))
    print(
        f"Public scan: {counts['files']} file versions, {counts['commits']} commits, "
        f"{counts['CJK']} CJK characters, {counts['private paths']} private path matches, "
        f"{counts['unexpected emails']} unexpected email matches, "
        f"{counts['private identifiers']} private identifier matches, "
        f"{counts['unreadable files']} unreadable files."
    )
    return int(any(counts[key] for key in (
        "CJK", "private paths", "unexpected emails", "private identifiers", "unreadable files",
    )))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="also check commit metadata and historical file versions")
    options = parser.parse_args()
    raise SystemExit(verify(options.history, os.environ.get("CIVIC_SURVEY_PRIVATE_TERMS", "").splitlines()))
