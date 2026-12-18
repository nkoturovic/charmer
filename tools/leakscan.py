#!/usr/bin/env python3
"""Check tracked files or new lines and commit messages. Never print matched text."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

SHAPES = {
    "pem-private-key": r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----",
    "jwt": r"\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}",
    "github-token": r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{40,})",
    "slack-token": r"\bxox[abposr]-[A-Za-z0-9-]{10,}",
    "slack-webhook": r"hooks\.slack\.com/services/T[A-Za-z0-9]+/B[A-Za-z0-9]+/[A-Za-z0-9]{16,}",
    "aws-access-key-id": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    "aws-secret-access-key": r'''(?i:secret_access_key)["']?\s*[:=]\s*["']?[A-Za-z0-9/+=]{40}''',
    "google-api-key": r"\bAIza[\w-]{35}",
    "sk-key": r"(?<![\w-])sk-(?:ant-|proj-|or-v1-|svcacct-)?[\w-]{20,}",
    "vendor-key": r"(?<![\w-])(?:xai-|gsk_|hf_|pplx-|nvapi-|ya29\.)[\w-]{30,}",
    "bearer-value": r"(?i:\bbearer)\s+[\w.~+/=-]{20,}",
    "credential-url": (r"(?<![a-zA-Z0-9+.-])[a-zA-Z][a-zA-Z0-9+.-]{0,31}://"
                       r'''[^\s/:@"'<>]+:[^\s/@"'<>]{8,}@[A-Za-z0-9.-]'''),
    "secret-assignment": (r"(?i:(?:api|secret)[_-]?keys?|client[_-]?secret|(?:access|refresh|id|auth|bearer)[_-]?token|"
                          r"(?:management|private)[_-]?key|password|passwd|secrets?|token)"
                          r'''(?:\s*[:=]\s*["']?|["']\s*[:=]\s*["'])[\w+/=.~|:-]{20,}'''),
}
PLACEHOLDER = re.compile(r"dummy|fake|example|sample|sentinel|fixture|placeholder|redacted|synthetic|test", re.I)


def identifiers():
    allowed = "user|runner|me|you|example|name|USER"
    yield "home-path", re.compile(rf"/(?:home|Users)/(?!(?:{allowed})(?![\w.-]))\w[\w.-]*")
    if path := os.environ.get("CHARMER_PRIVATE_IDENTIFIERS"):
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            label, pattern = line.split("\t", 1)
            if label not in ("origin", "identifier-site", "origin-site"):
                yield label, re.compile(pattern)


def git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.PIPE).decode("utf-8", "replace")


def lines(path, text):
    for number, line in enumerate(text.split("\n"), 1):
        yield path, number, line


def tree():
    for name in git("ls-files", "-z").split("\0")[:-1]:
        path = Path(name)
        text = os.readlink(path) if path.is_symlink() else path.read_text(encoding="utf-8", errors="replace")
        yield from lines(ascii(name)[1:-1], text)


def changes(revisions):
    diff = git("diff", "--unified=0", "--no-color", "--no-prefix", "--text", "--no-ext-diff",
               "--no-textconv", "--end-of-options", revisions, "--")
    path = None
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            path = None
        elif path is None and line.startswith("+++ "):
            path = line[4:].removesuffix("\t")
        elif hunk := re.match(r"@@ -[\d,]+ \+(\d+)", line):
            number = int(hunk[1])
        elif line.startswith("+"):
            yield path, number, line[1:]
            number += 1
    for record in git("log", "-z", "--format=%H%n%B", "--end-of-options", revisions, "--").split("\0")[:-1]:
        sha, _, body = record.partition("\n")
        yield from lines(f"commit {sha[:8]}", body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tree", action="store_true")
    mode.add_argument("--range", metavar="BASE..HEAD")
    args = parser.parse_args()
    rules = [(label, re.compile(pattern, re.ASCII)) for label, pattern in SHAPES.items()]
    rules.extend(identifiers())
    found = False
    for path, number, line in tree() if args.tree else changes(args.range):
        claimed = []
        for label, pattern in rules:
            for hit in pattern.finditer(line):
                start, end = hit.span()
                if label in SHAPES:
                    if PLACEHOLDER.search(line[max(0, start - 48):end + 48]):
                        continue
                    # A prefixed key in an assignment is still just one finding.
                    if label == "secret-assignment" and any(start < b and end > a for a, b in claimed):
                        continue
                    claimed.append((start, end))
                print(f"{path}:{number}: {label}")
                found = True
    return int(found)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError, ValueError, re.error):
        print("leakscan: cannot read Git data or private identifier rules", file=sys.stderr)
        sys.exit(2)
