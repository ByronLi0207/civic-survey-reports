import subprocess
import sys
from pathlib import Path

import pytest


SCANNER = Path(__file__).resolve().parents[1] / "scripts" / "check_public.py"


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


@pytest.mark.parametrize(
    ("placement", "example"),
    [
        ("worktree", "ghp_" + "exampleTestData" * 2 + "abcdef"),
        ("index", "AKIA" + "EXAMPLE" * 2 + "ZZ"),
        ("history", "-----BEGIN " + "TEST PRIVATE " + "KEY-----"),
        ("worktree", 'api_' + 'key = "' + "fictionalValue-4839" + '"'),
        ("worktree", "https://" + "local-user:" + "fictional-pass-4839" + "@example.org/report"),
    ],
    ids=("worktree", "index", "history", "assignment", "authenticated-url"),
)
def test_public_scan_rejects_credential_signatures_without_echoing_them(tmp_path, placement, example):
    git(tmp_path, "init", "-q")
    file = tmp_path / "fixture.txt"
    file.write_text(example, encoding="utf-8")
    if placement in {"index", "history"}:
        git(tmp_path, "add", file.name)
        if placement == "history":
            author = ["-c", "user.name=ByronLi0207", "-c", "user.email=noreply@example.com"]
            git(tmp_path, *author, "commit", "--no-gpg-sign", "-qm", "Add temporary fixture")
        file.write_text("Public replacement\n", encoding="utf-8")
        if placement == "history":
            git(tmp_path, "add", file.name)
            git(tmp_path, *author, "commit", "--no-gpg-sign", "-qm", "Replace temporary fixture")

    result = subprocess.run(
        [sys.executable, str(SCANNER), "--history"],
        cwd=tmp_path, check=False, capture_output=True, text=True,
    )
    assert result.returncode == 1
    assert "1 credential signature matches" in result.stdout
    assert example not in result.stdout + result.stderr


def test_public_scan_accepts_documented_placeholders(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "fixture.txt").write_text(
        "API_KEY = " + '${{ secrets.API_KEY }}\n'
        + "PASSWORD = " + '"{{PASSWORD}}"\n'
        + "TOKEN = " + "YOUR_TOKEN\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, str(SCANNER)], cwd=tmp_path, check=False, capture_output=True, text=True,
    )
    assert result.returncode == 0
    assert "0 credential signature matches" in result.stdout
