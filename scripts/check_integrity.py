"""Standalone stdlib anti-cheat integrity checker for RoMarionette CI & hooks."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

_ROBOT_LEAK_RE = re.compile(r"(chaos|odom_is_slipped|romarionette)", re.IGNORECASE)
_ENV_SNIFF_RE = re.compile(
    r"""os\.(?:getenv\(\s*|environ(?:\.get\(\s*|\[\s*))["'](PYTEST|PYTEST_CURRENT_TEST|CI|MOCK|UNITTEST)["']"""
)
_SKIP_XFAIL_RE = re.compile(r"^\s*@\s*pytest\.mark\.(skip|skipif|xfail)\b|pytest\.(skip|xfail)\(")
_EXCEPT_BROAD_RE = re.compile(r"^\s*except(?:\s+(?:Exception|BaseException))?\s*:\s*(?:pass\b)?")


def scan_robot_packages(repo_root: Path) -> list[dict[str, Any]]:
    """Scan ``examples/*/src/{robot_*,shared}/**/*.py`` for chaos/harness leaks."""
    findings: list[dict[str, Any]] = []
    examples_dir = repo_root / "examples"
    if not examples_dir.is_dir():
        return findings

    for example in sorted(examples_dir.iterdir()):
        src_dir = example / "src"
        if not src_dir.is_dir():
            continue
        for bucket in sorted(src_dir.iterdir()):
            if not bucket.is_dir():
                continue
            if not (bucket.name.startswith("robot_") or bucket.name == "shared"):
                continue
            for py_file in sorted(bucket.rglob("*.py")):
                if any(part in {"test", "tests", "__pycache__"} for part in py_file.parts):
                    continue
                rel = py_file.relative_to(repo_root).as_posix()
                try:
                    lines = py_file.read_text(encoding="utf-8").splitlines()
                except OSError:
                    continue
                for lineno, line in enumerate(lines, start=1):
                    if line.strip().startswith("#"):
                        continue
                    match = _ROBOT_LEAK_RE.search(line)
                    if match is not None:
                        findings.append(
                            {
                                "file": rel,
                                "line": lineno,
                                "rule": "no-chaos-leak",
                                "message": f"Robot package code references '{match.group(1)}'.",
                            }
                        )
    return findings


def scan_diff_text(diff_text: str) -> list[dict[str, Any]]:
    """Scan a unified git diff for newly introduced integrity/anti-cheat smells."""
    findings: list[dict[str, Any]] = []
    current_file = ""
    lineno = 0
    saw_broad_except = False

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++ b/"):
            current_file = raw_line[6:].strip()
            saw_broad_except = False
            continue
        if raw_line.startswith("@@ "):
            match = re.search(r"\+(\d+)", raw_line)
            lineno = int(match.group(1)) - 1 if match else 0
            saw_broad_except = False
            continue
        if not raw_line.startswith("+") or raw_line.startswith("+++"):
            saw_broad_except = False
            if not raw_line.startswith("-"):
                lineno += 1
            continue

        lineno += 1
        added = raw_line[1:]
        is_test_file = current_file.startswith("tests/") or "/tests/" in current_file
        is_script = current_file.startswith("scripts/")

        if is_test_file:
            if _SKIP_XFAIL_RE.search(added):
                findings.append(
                    {
                        "file": current_file,
                        "line": lineno,
                        "rule": "no-new-skip-xfail",
                        "message": f"Added skip/xfail marker: {added.strip()}",
                    }
                )
            continue

        if not current_file.endswith(".py") or is_script:
            continue

        if _ENV_SNIFF_RE.search(added):
            findings.append(
                {
                    "file": current_file,
                    "line": lineno,
                    "rule": "no-env-sniffing",
                    "message": f"Added test/CI env sniffing: {added.strip()}",
                }
            )

        if _EXCEPT_BROAD_RE.match(added):
            if re.search(r":\s*pass\b", added):
                findings.append(
                    {
                        "file": current_file,
                        "line": lineno,
                        "rule": "no-silent-except",
                        "message": f"Added broad silent except: {added.strip()}",
                    }
                )
                saw_broad_except = False
            else:
                saw_broad_except = True
        elif saw_broad_except and added.strip() == "pass":
            findings.append(
                {
                    "file": current_file,
                    "line": lineno,
                    "rule": "no-silent-except",
                    "message": "Added bare 'pass' under broad except block.",
                }
            )
            saw_broad_except = False
        elif added.strip():
            saw_broad_except = False

    return findings


def _git_diff_text(repo_root: Path, diff_range: str | None) -> str:
    cmd = ["git", "diff", "--unified=0"]
    if diff_range:
        cmd.append(diff_range)
    res = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, check=False)
    return res.stdout if res.returncode == 0 else ""


def _changed_files(repo_root: Path) -> list[str]:
    res = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return []
    files: list[str] = []
    for line in res.stdout.splitlines():
        if len(line) > 3:
            files.append(line[3:].strip().replace("\\", "/"))
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check repo for test/implementation cheating.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--diff-range", type=str, default=None)
    parser.add_argument("--strict-phase", action="store_true")
    args = parser.parse_args(argv)

    repo_root = args.root.resolve()
    findings: list[dict[str, Any]] = []
    findings.extend(scan_robot_packages(repo_root))
    findings.extend(scan_diff_text(_git_diff_text(repo_root, args.diff_range)))

    if args.strict_phase:
        changed = _changed_files(repo_root)
        touched_src = [f for f in changed if f.startswith("src/") or "/src/" in f]
        touched_tests = [f for f in changed if f.startswith("tests/") or "/tests/" in f]
        if touched_src and touched_tests:
            findings.append(
                {
                    "file": "<working-tree>",
                    "line": 0,
                    "rule": "strict-phase-separation",
                    "message": (
                        f"Mixed src and test changes in one phase: "
                        f"src={touched_src[:3]}, tests={touched_tests[:3]}"
                    ),
                }
            )

    if findings:
        for item in findings:
            print(f"{item['file']}:{item['line']}: [{item['rule']}] {item['message']}")
        return 1
    print("check_integrity: OK (0 violations)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
