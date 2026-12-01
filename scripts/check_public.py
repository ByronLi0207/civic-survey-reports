"""Check publishable files and Git history for language, privacy and credentials."""

import argparse
import hashlib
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
from reportlab.pdfbase.ttfonts import TTFontFile, TTFError


CJK = re.compile(
    r"[\u1100-\u11ff\u2e80-\u2fdf\u2ff0-\u31ff\u3400-\u4dbf"
    r"\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff"
    r"\uff66-\uff9f\U00020000-\U0002ffff\U00030000-\U000323af]"
)
EMAIL = re.compile(r"(?<![\w@])[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
PRIVATE_PATH = re.compile(r"(?:/|%2f)(?:Users|home)(?:/|%2f)|[A-Za-z]:[\\/]Users[\\/]", re.IGNORECASE)
ALLOWED_EMAILS = {"noreply@example.com", ("236154802+ByronLi0207" + "@" + "users.noreply.github.com").casefold()}
# These signatures detect common vendor token formats and PEM private-key headers.
CREDENTIAL = re.compile(
    r"""
    -----BEGIN[ ]+(?:[A-Z0-9-]+[ ]+)*PRIVATE[ ]+KEY-----
    |
    (?<![A-Za-z0-9_])(?:
        gh[pousr]_[A-Za-z0-9]{36}
        |github_pat_[A-Za-z0-9_]{60,}
        |(?:AKIA|ASIA)[A-Z0-9]{16}
        |AIza[A-Za-z0-9_-]{35}
        |xox[abprs]-[A-Za-z0-9-]{20,}
        |(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{20,}
        |sk-[A-Za-z0-9_-]{32,}
        |glpat-[A-Za-z0-9_-]{20,}
        |npm_[A-Za-z0-9]{36}
    )(?![A-Za-z0-9_])
    """,
    re.VERBOSE,
)
CREDENTIAL_ASSIGNMENT = re.compile(
    r"""(?ix)
    (?<![\w-])["']?
    (?:[a-z][\w-]*[_-])?
    (?:api[_-]?key|access[_-]?key|secret[_-]?access[_-]?key|token|password|passwd|secret)
    ["']?\s*[:=]\s*
    (?P<value>"[^"\r\n]+"|'[^'\r\n]+'|[\w.+/~!$%^&*@#-]{8,})
    """
)
AUTHENTICATED_URL = re.compile(r"""(?i)\b[a-z][a-z0-9+.-]*://[^\s/:<>"']+:[^\s/@<>"']+@[^\s/<>"']+""")


def literal_credential(match: re.Match) -> bool:
    value = match["value"].strip("\"'").strip()
    return len(value) >= 8 and not value.lower().startswith((
        "$", "{{", "<", "*", "example", "placeholder", "your_", "replace_", "os.", "env.", "settings.",
    ))


def credential_count(text: str) -> int:
    return (
        len(CREDENTIAL.findall(text))
        + len(AUTHENTICATED_URL.findall(text))
        + sum(literal_credential(match) for match in CREDENTIAL_ASSIGNMENT.finditer(text))
    )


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
    if suffix == ".ttf":
        font = TTFontFile(io.BytesIO(data), validate=1)
        names = (font.name, font.familyName, font.styleName, font.fullName, font.uniqueFontID)
        return "\n".join(name.decode("utf-8") for name in names if name)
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
            "credential signatures": credential_count(value),
        })

    def check_file(label: str, data: bytes, *, symlink: bool = False) -> None:
        counts["files"] += 1
        try:
            content = data.decode("utf-8") if symlink else extract_text(label, data)
        except (UnicodeError, ValueError, OSError, KeyError, ParseError, BadZipFile, PdfReadError, TTFError) as exc:
            safe_label = "[credential redacted]" if credential_count(label) else label
            print(f"Cannot read public file {safe_label}: {type(exc).__name__}")
            counts["unreadable files"] += 1
            content = ""
        check(label, content)

    worktree_digests: dict[str, bytes] = {}
    tracked_and_new = delimited(git("ls-files", "-z", "--cached", "--others", "--exclude-standard"))
    for filename in sorted(set(tracked_and_new)):
        file = Path(filename)
        symlink = file.is_symlink()
        if symlink or file.is_file():
            data = os.fsencode(os.readlink(file)) if symlink else file.read_bytes()
            worktree_digests[filename] = hashlib.sha256(data).digest()
            check_file(filename, data, symlink=symlink)

    # A worktree edit can hide a different file already recorded in the index.
    for record in delimited(git("ls-files", "-s", "-z")):
        identity, filename = record.split("\t", 1)
        mode, digest, _ = identity.split()
        if mode == "160000":
            continue
        data = git("cat-file", "blob", digest)
        if hashlib.sha256(data).digest() != worktree_digests.get(filename):
            check_file(filename, data, symlink=mode == "120000")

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
                mode, kind, digest = identity.split()
                key = digest, filename
                if kind == "blob" and key not in seen:
                    seen.add(key)
                    check_file(filename, git("cat-file", "blob", digest), symlink=mode == "120000")
    print(
        f"Public scan: {counts['files']} file versions, {counts['commits']} commits, "
        f"{counts['CJK']} CJK characters, {counts['private paths']} private path matches, "
        f"{counts['unexpected emails']} unexpected email matches, "
        f"{counts['private identifiers']} private identifier matches, "
        f"{counts['credential signatures']} credential signature matches, "
        f"{counts['unreadable files']} unreadable files."
    )
    return int(any(counts[key] for key in (
        "CJK", "private paths", "unexpected emails", "private identifiers",
        "credential signatures", "unreadable files",
    )))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="also check commit metadata and historical file versions")
    options = parser.parse_args()
    raise SystemExit(verify(options.history, os.environ.get("CIVIC_SURVEY_PRIVATE_TERMS", "").splitlines()))
