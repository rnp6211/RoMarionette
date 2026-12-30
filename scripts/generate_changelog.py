#!/usr/bin/env python3
"""Generate clean, zero-emoji release notes and prepend entries to CHANGELOG.md."""

from __future__ import annotations

import argparse
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ANCHOR = "<!-- CHANGELOG:TOP -->"
_CONVENTIONAL_RE = re.compile(
    r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]+)\))?(?P<bang>!)?:\s*(?P<desc>.+)$"
)
_PR_RE = re.compile(r"\(#(\d+)\)")
_BREAKING_FOOTER_RE = re.compile(r"^BREAKING[- ]CHANGE:\s*(.+)$", re.MULTILINE)
_SKIP_SUBJECT_RE = re.compile(r"^chore\(release\):\s*update CHANGELOG\.md\b", re.IGNORECASE)

_CATEGORY_ORDER = (
    "Breaking Changes",
    "Features",
    "Bug Fixes",
    "Refactors & Performance",
    "Documentation",
    "Tests",
    "Build, CI & Chores",
)

_TYPE_TO_CATEGORY = {
    "feat": "Features",
    "fix": "Bug Fixes",
    "refactor": "Refactors & Performance",
    "perf": "Refactors & Performance",
    "docs": "Documentation",
    "test": "Tests",
    "build": "Build, CI & Chores",
    "ci": "Build, CI & Chores",
    "chore": "Build, CI & Chores",
}


@dataclass(frozen=True, slots=True)
class CommitEntry:
    """Parsed Conventional Commit metadata."""

    sha: str
    short_sha: str
    subject: str
    scope: str | None
    description: str
    category: str
    breaking: bool
    breaking_note: str | None
    pr_number: str | None
    skip: bool = False


def parse_commit(sha: str, subject: str, body: str) -> CommitEntry:
    """Classify a single git commit into a changelog category."""
    clean_sha = sha.strip()
    short_sha = clean_sha[:7]
    clean_subject = subject.strip()
    if _SKIP_SUBJECT_RE.match(clean_subject):
        return CommitEntry(
            sha=clean_sha,
            short_sha=short_sha,
            subject=clean_subject,
            scope=None,
            description=clean_subject,
            category="Build, CI & Chores",
            breaking=False,
            breaking_note=None,
            pr_number=None,
            skip=True,
        )

    pr_match = _PR_RE.search(clean_subject)
    pr_number = pr_match.group(1) if pr_match else None
    footer_match = _BREAKING_FOOTER_RE.search(body or "")
    breaking_note = footer_match.group(1).strip() if footer_match else None

    match = _CONVENTIONAL_RE.match(clean_subject)
    if match:
        ctype = match.group("type").lower()
        scope = match.group("scope")
        bang = bool(match.group("bang"))
        desc = match.group("desc").strip()
        if pr_match:
            desc = _PR_RE.sub("", desc).strip()
        breaking = bang or (breaking_note is not None)
        category = (
            "Breaking Changes" if breaking else _TYPE_TO_CATEGORY.get(ctype, "Build, CI & Chores")
        )
    else:
        scope = None
        desc = clean_subject
        if pr_match:
            desc = _PR_RE.sub("", desc).strip()
        breaking = breaking_note is not None
        category = "Breaking Changes" if breaking else "Build, CI & Chores"

    return CommitEntry(
        sha=clean_sha,
        short_sha=short_sha,
        subject=clean_subject,
        scope=scope,
        description=desc,
        category=category,
        breaking=breaking,
        breaking_note=breaking_note,
        pr_number=pr_number,
        skip=False,
    )


def render_release_section(
    tag: str,
    date_str: str,
    commits: list[CommitEntry],
    *,
    repo_url: str,
    prev_tag: str | None = None,
    include_install_snippet: bool = False,
) -> str:
    """Render one Markdown release section with latest-first structure and zero emojis."""
    base_url = repo_url.rstrip("/")
    buckets: dict[str, list[CommitEntry]] = {cat: [] for cat in _CATEGORY_ORDER}
    for entry in commits:
        if entry.skip:
            continue
        buckets[entry.category].append(entry)

    lines = [f"## [{tag}]({base_url}/releases/tag/{tag}) - {date_str}", ""]
    has_entries = False
    for category in _CATEGORY_ORDER:
        entries = buckets[category]
        if not entries:
            continue
        has_entries = True
        lines.append(f"### {category}")
        for entry in entries:
            scope_prefix = f"**{entry.scope}:** " if entry.scope else ""
            pr_link = (
                f" ([#{entry.pr_number}]({base_url}/pull/{entry.pr_number}))"
                if entry.pr_number
                else ""
            )
            sha_link = f"([`{entry.short_sha}`]({base_url}/commit/{entry.sha}))"
            line = f"- {scope_prefix}{entry.description}{pr_link} {sha_link}"
            if entry.breaking_note:
                line += f" — {entry.breaking_note}"
            lines.append(line)
        lines.append("")

    if not has_entries:
        lines.append("_No user-facing changes recorded._")
        lines.append("")

    if prev_tag:
        lines.append(
            f"**Full Changelog:** [{prev_tag}...{tag}]({base_url}/compare/{prev_tag}...{tag})"
        )
        lines.append("")

    if include_install_snippet:
        repo_slug = base_url.removeprefix("https://github.com/").removeprefix("http://github.com/")
        version_num = tag.lstrip("v")
        whl_url = f"{base_url}/releases/download/{tag}/romarionette-{version_num}-py3-none-any.whl"
        lines.extend(
            [
                "### Installation",
                "",
                "```bash",
                "# From Git tag (with all extras)",
                f'uv add "romarionette[all] @ git+https://github.com/{repo_slug}.git@{tag}"',
                "",
                "# Or directly from the release wheel (no git required)",
                f'pip install "{whl_url}"',
                "```",
                "",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


def prepend_changelog(existing_text: str, tag: str, section_md: str) -> str:
    """Insert ``section_md`` at the top of ``CHANGELOG.md``, replacing any existing same-tag entry."""
    clean_section = section_md.rstrip() + "\n"
    tag_pattern = re.compile(
        rf"^## \[{re.escape(tag)}\].*?(?=^## \[|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    if tag_pattern.search(existing_text):
        return tag_pattern.sub(clean_section + "\n", existing_text, count=1).rstrip() + "\n"

    if ANCHOR in existing_text:
        idx = existing_text.index(ANCHOR) + len(ANCHOR)
        before = existing_text[:idx].rstrip()
        after = existing_text[idx:].lstrip("\r\n")
        if after:
            return f"{before}\n\n{clean_section}\n{after}".rstrip() + "\n"
        return f"{before}\n\n{clean_section}"

    header = f"# Changelog\n\n{ANCHOR}\n\n"
    rest = existing_text.lstrip("\r\n")
    return (
        f"{header}{clean_section}\n{rest}".rstrip() + "\n" if rest else f"{header}{clean_section}"
    )


def _run_git(args: list[str]) -> str:
    proc = subprocess.run(["git", *args], capture_output=True, text=True, check=True)
    return proc.stdout


def find_previous_tag(tag: str) -> str | None:
    """Return the most recent ``v*`` tag before ``tag``, or ``None`` for the first release."""
    proc = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0", "--match", "v*", f"{tag}^"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    prev = proc.stdout.strip()
    return prev or None


def collect_commits(tag: str, prev_tag: str | None) -> list[CommitEntry]:
    """Read git commits in ``<prev_tag>..<tag>`` (or all commits reachable from ``tag``)."""
    rev_check = subprocess.run(
        ["git", "rev-parse", "--verify", tag],
        capture_output=True,
        text=True,
        check=False,
    )
    target_ref = tag if rev_check.returncode == 0 else "HEAD"
    rev_range = f"{prev_tag}..{target_ref}" if prev_tag else target_ref
    raw = _run_git(["log", rev_range, "--no-merges", "--format=%H%x1f%s%x1f%b%x1e"])
    entries: list[CommitEntry] = []
    for record in raw.split("\x1e"):
        record = record.strip("\r\n")
        if not record:
            continue
        parts = record.split("\x1f", 2)
        sha = parts[0] if len(parts) > 0 else ""
        subject = parts[1] if len(parts) > 1 else ""
        body = parts[2] if len(parts) > 2 else ""
        entries.append(parse_commit(sha, subject, body))
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate release changelog from git history.")
    parser.add_argument("--tag", required=True, help="Release tag name (e.g. v0.1.0).")
    parser.add_argument(
        "--repo",
        default="rnp6211/RoMarionette",
        help="GitHub owner/repo slug (default: rnp6211/RoMarionette).",
    )
    parser.add_argument(
        "--update-changelog",
        type=Path,
        default=None,
        help="Path to CHANGELOG.md to prepend idempotently.",
    )
    parser.add_argument(
        "--release-notes-out",
        type=Path,
        default=None,
        help="Optional path to write GitHub Release notes Markdown.",
    )
    parser.add_argument(
        "--include-install-snippet",
        action="store_true",
        help="Append Git/wheel install snippet to --release-notes-out.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the generated section to stdout without modifying files.",
    )
    args = parser.parse_args()

    repo_url = f"https://github.com/{args.repo.strip('/')}"
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    prev_tag = find_previous_tag(args.tag)
    commits = collect_commits(args.tag, prev_tag)

    changelog_section = render_release_section(
        args.tag, date_str, commits, repo_url=repo_url, prev_tag=prev_tag
    )
    if args.dry_run:
        print(changelog_section)
        return 0

    if args.release_notes_out is not None:
        release_notes = render_release_section(
            args.tag,
            date_str,
            commits,
            repo_url=repo_url,
            prev_tag=prev_tag,
            include_install_snippet=args.include_install_snippet,
        )
        args.release_notes_out.write_text(release_notes, encoding="utf-8")

    if args.update_changelog is not None:
        existing = (
            args.update_changelog.read_text(encoding="utf-8")
            if args.update_changelog.is_file()
            else f"# Changelog\n\nAll notable changes to RoMarionette are documented here (latest release at the top).\n\n{ANCHOR}\n"
        )
        updated = prepend_changelog(existing, args.tag, changelog_section)
        args.update_changelog.write_text(updated, encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
