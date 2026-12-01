"""Install the wheel with locked runtime dependencies and run the synthetic example."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


def checked(args: list, *, directory: Path = ROOT) -> None:
    subprocess.run([str(argument) for argument in args], cwd=directory, check=True)


def smoke(python_version: str) -> None:
    with TemporaryDirectory(prefix="civic-wheel-") as temporary:
        work = Path(temporary)
        dist = work / "dist"
        environment = work / "environment"
        requirements = work / "requirements.txt"
        checked(["uv", "build", "--wheel", "--no-sources", "--python", python_version, "--out-dir", dist])
        wheel, = dist.glob("*.whl")
        checked([
            "uv", "export", "--locked", "--no-dev", "--no-emit-project",
            "--output-file", requirements, "--quiet",
        ])
        checked(["uv", "venv", "--python", python_version, environment])
        interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        checked(["uv", "pip", "sync", "--python", interpreter, requirements])
        checked(["uv", "pip", "install", "--python", interpreter, "--no-index", "--no-deps", wheel])
        checked([
            interpreter, "-I", "-m", "surveykit", "run",
            "--input", ROOT / "examples/quarter.csv",
            "--margins", ROOT / "examples/margins.csv",
            "--config", ROOT / "examples/report.json",
            "--output", work / "quarter",
        ], directory=work)
        checked([sys.executable, str(ROOT / "scripts/verify_bundle.py"), work / "quarter"])
        print(f"Verified the installed wheel on {sys.platform} with Python {python_version}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", default="3.13")
    smoke(parser.parse_args().python)
