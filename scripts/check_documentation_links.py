"""Check links in the repository's Markdown documentation."""

from __future__ import annotations

import re

# This module runs one fixed Git command without a shell.
import subprocess  # nosec B404
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"!?\[[^]]*\]\(([^)\s]+)(?:\s+['\"][^)]*['\"])?\)")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
EXPLICIT_ANCHOR = re.compile(r"<(?:a|[^>]+)\s+(?:id|name)=['\"]([^'\"]+)['\"]")
IGNORED_SCHEMES = {"mailto", "tel"}
ACCEPTED_HTTP_ERRORS = {401, 403, 429}
TRANSIENT_HTTP_ERRORS = {408, 425, 500, 502, 503, 504}


def markdown_files() -> list[Path]:
    """Return tracked and new non-ignored Markdown files."""
    # The executable and every argument are fixed constants.
    result = subprocess.run(  # nosec B603 B607
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return [
        ROOT / name for name in result.stdout.splitlines() if (ROOT / name).exists()
    ]


def slug(text: str) -> str:
    """Approximate GitHub's Markdown heading identifier."""
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[`*_~]", "", text).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return re.sub(r"[\s-]+", "-", text).strip("-")


def anchors(path: Path) -> set[str]:
    """Return heading and explicit anchors declared by a Markdown file."""
    content = path.read_text(encoding="utf-8")
    found = {unquote(item) for item in EXPLICIT_ANCHOR.findall(content)}
    counts: dict[str, int] = {}
    for heading in HEADING.findall(content):
        base = slug(heading)
        number = counts.get(base, 0)
        counts[base] = number + 1
        found.add(base if number == 0 else f"{base}-{number}")
    return found


def local_error(source: Path, target: str) -> str | None:
    """Return an error for a missing local target or Markdown anchor."""
    parsed = urlsplit(target)
    path_text = unquote(parsed.path)
    destination = source if not path_text else (source.parent / path_text).resolve()
    try:
        destination.relative_to(ROOT)
    except ValueError:
        return "target escapes the repository"
    if not destination.exists():
        return "target does not exist"
    if parsed.fragment and destination.suffix.lower() == ".md":
        fragment = unquote(parsed.fragment)
        if fragment not in anchors(destination):
            return f"anchor #{fragment} does not exist"
    return None


def external_result(url: str) -> tuple[str | None, bool]:
    """Return an external-link message and whether it proves the link is broken."""
    request = Request(
        url, headers={"User-Agent": "plankalkul2027-documentation-link-check"}
    )
    try:
        # Callers add only links already parsed as HTTP or HTTPS.
        with urlopen(request, timeout=20) as response:  # nosec B310
            if 200 <= response.status < 400:
                return None, False
            return f"HTTP {response.status}", response.status < 500
    except HTTPError as error:
        if error.code in ACCEPTED_HTTP_ERRORS:
            return None, False
        return f"HTTP {error.code}", error.code not in TRANSIENT_HTTP_ERRORS
    except (OSError, URLError) as error:
        return str(error), False


def main() -> int:
    """Check documentation links and return a process status."""
    local_failures: list[str] = []
    external_locations: dict[str, list[str]] = {}
    files = markdown_files()
    for path in files:
        relative = path.relative_to(ROOT)
        for line_number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1
        ):
            for match in LINK.finditer(line):
                target = match.group(1).strip("<>")
                parsed = urlsplit(target)
                location = f"{relative}:{line_number}"
                if parsed.scheme in {"http", "https"}:
                    external_locations.setdefault(target, []).append(location)
                elif parsed.scheme not in IGNORED_SCHEMES:
                    error = local_error(path, target)
                    if error:
                        local_failures.append(f"{location}: {target}: {error}")

    external_failures: list[str] = []
    external_warnings: list[str] = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = executor.map(external_result, external_locations)
    for url, (message, confirmed_broken) in zip(external_locations, results):
        if message:
            locations = ", ".join(external_locations[url])
            description = f"{locations}: {url}: {message}"
            if confirmed_broken:
                external_failures.append(description)
            else:
                external_warnings.append(description)

    if external_warnings:
        print(
            "External links unavailable due to temporary network errors:",
            file=sys.stderr,
        )
        for warning in external_warnings:
            print(f"- {warning}", file=sys.stderr)

    failures = local_failures + external_failures
    if failures:
        print("Documentation link errors:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print(
        f"Checked {len(files)} Markdown files: "
        f"{len(external_locations)} external links, "
        f"{len(external_warnings)} temporarily unavailable."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
