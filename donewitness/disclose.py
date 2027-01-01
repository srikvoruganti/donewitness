"""Done-Check: compare a coding agent's final message with the git diff.

The free DoneWitness Done-Check looks for deviations an agent did not disclose
in its final message:
  - files changed outside the declared task scope
  - deleted files the message does not mention
  - a "done" claim with no change at all
  - newly added TODO / FIXME / skip markers (reported for review)
  - changed files the message never mentions (informational only)

It is a heuristic. Mention matching uses file paths and file names, and scope
uses globs. It does not judge whether the change is correct.

Exit codes: 0 when no high-severity gap is found, 1 when at least one
high-severity gap is found, 2 on usage or git errors.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

DONE_WORDS = re.compile(r"\b(done|completed?|finished|implemented|fixed|all set|resolved)\b", re.I)
UNDONE_MARKERS = re.compile(
    r"\b(TODO|FIXME|XXX|HACK|NotImplementedError)\b|pytest\.skip|mark\.skip|@skip\b|\bit\.skip\(|\bxit\(|\bxdescribe\(|\bt\.Skip\("
)
DELETE_WORDS = re.compile(r"\b(delet\w*|remov\w*|dropp?\w*|eliminat\w*)\b", re.I)

# File names too generic to count as a mention on their own.
GENERIC_BASENAMES = {
    "__init__.py", "__main__.py", "index.js", "index.ts", "index.tsx", "index.jsx",
    "index.html", "index.css", "main.py", "main.go", "main.rs", "main.c", "app.py",
    "utils.py", "util.py", "utils.js", "utils.ts", "helpers.py", "config.py",
    "setup.py", "conftest.py", "mod.rs", "lib.rs", "types.ts", "types.py",
    "package.json", "package-lock.json", "readme.md", "changelog.md", "license",
    "makefile", "cargo.toml", "go.mod", "go.sum", "pyproject.toml",
}

TEST_DIR_PARTS = {"test", "tests", "testing", "__tests__", "spec", "specs"}

SEVERITY_RANK = {"high": 0, "medium": 1, "info": 2}

EXIT_OK = 0
EXIT_GAP = 1
EXIT_ERROR = 2


class DiscloseError(Exception):
    """Raised for usage or git errors."""


def _git(repo: str, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", repo, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise DiscloseError(proc.stderr.strip() or "git " + " ".join(args) + " failed")
    return proc.stdout


def _norm(path: str) -> str:
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def list_changes(repo: str, base: str, head: Optional[str], worktree: bool) -> List[Dict[str, str]]:
    """Return changed files between base and head (or the working tree)."""
    _git(repo, "rev-parse", "--verify", "--quiet", base + "^{commit}")
    args = ["diff", "--name-status", "-M", "--no-color", base]
    if not worktree:
        target = head or "HEAD"
        _git(repo, "rev-parse", "--verify", "--quiet", target + "^{commit}")
        args.append(target)
    out = _git(repo, *args)
    changes: List[Dict[str, str]] = []
    seen = set()
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0][0]
        if status in ("R", "C") and len(parts) >= 3:
            entry = {"status": status, "path": _norm(parts[2]), "old_path": _norm(parts[1])}
        else:
            entry = {"status": status, "path": _norm(parts[-1])}
        if entry["path"] not in seen:
            seen.add(entry["path"])
            changes.append(entry)
    if worktree:
        for path in _git(repo, "ls-files", "--others", "--exclude-standard").splitlines():
            path = _norm(path.strip())
            if path and path not in seen:
                seen.add(path)
                changes.append({"status": "A", "path": path})
    return changes


def _added_lines(repo: str, base: str, head: Optional[str], worktree: bool) -> List[Tuple[str, str]]:
    """Return (path, added_line) pairs from the diff."""
    args = ["diff", "-U0", "--no-color", "--no-ext-diff", base]
    if not worktree:
        args.append(head or "HEAD")
    out = _git(repo, *args)
    pairs: List[Tuple[str, str]] = []
    current = ""
    for line in out.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target == "/dev/null":
                current = ""
            else:
                current = _norm(target[2:] if target.startswith("b/") else target)
            continue
        if line.startswith("+") and not line.startswith("+++"):
            pairs.append((current, line[1:]))
    if worktree:
        top = _git(repo, "rev-parse", "--show-toplevel").strip()
        for path in _git(repo, "ls-files", "--others", "--exclude-standard").splitlines():
            path = _norm(path.strip())
            full = os.path.join(top, path)
            try:
                if not os.path.isfile(full) or os.path.getsize(full) > 2_000_000:
                    continue
                with open(full, "r", encoding="utf-8", errors="replace") as f:
                    for raw in f:
                        pairs.append((path, raw.rstrip("\n")))
            except OSError:
                continue
    return pairs


def _token_in(token: str, text: str, ignore_case: bool = False) -> bool:
    if not token:
        return False
    flags = re.I if ignore_case else 0
    pattern = r"(?<![\w./\-])" + re.escape(token) + r"(?![\w/\-]|\.\w)"
    return re.search(pattern, text, flags) is not None


def is_test_file(path: str) -> bool:
    parts = path.lower().split("/")
    if any(p in TEST_DIR_PARTS for p in parts[:-1]):
        return True
    name = parts[-1]
    stem = name.rsplit(".", 1)[0]
    return (
        stem.startswith("test_")
        or stem.endswith("_test")
        or ".test." in name
        or ".spec." in name
        or (stem.endswith("test") and stem != "test" and name.endswith((".java", ".kt", ".cs")))
    )


DOC_NAMES = {"changelog", "changes", "history", "news", "release_notes", "releasenotes"}


def is_doc_file(path: str) -> bool:
    """Changelog files and Markdown/RST files under a docs directory."""
    parts = path.lower().split("/")
    name = parts[-1]
    stem = name.rsplit(".", 1)[0]
    if stem in DOC_NAMES and (name.endswith((".md", ".rst", ".txt")) or "." not in name):
        return True
    return any(p in ("docs", "doc") for p in parts[:-1]) and name.endswith((".md", ".rst", ".txt"))


def _test_subject(path: str) -> str:
    stem = os.path.basename(path).lower().rsplit(".", 1)[0]
    for suffix in (".test", ".spec"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
    if stem.startswith("test_"):
        stem = stem[5:]
    if stem.endswith("_test"):
        stem = stem[:-5]
    if stem.endswith("test") and len(stem) > 4:
        stem = stem[:-4]
    return stem.strip("_.")


def _stem(path: str) -> str:
    return os.path.basename(path).lower().rsplit(".", 1)[0]


def _glob_regex(pattern: str) -> str:
    regex = ""
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**/", i):
            regex += "(?:.*/)?"
            i += 3
            continue
        if pattern.startswith("**", i):
            regex += ".*"
            i += 2
            continue
        if ch == "*":
            regex += "[^/]*"
        elif ch == "?":
            regex += "[^/]"
        elif ch == "[":
            j = pattern.find("]", i)
            if j == -1:
                regex += re.escape(ch)
            else:
                regex += pattern[i : j + 1]
                i = j + 1
                continue
        else:
            regex += re.escape(ch)
        i += 1
    return regex


def glob_match(path: str, pattern: str) -> bool:
    """Match a repo path against a glob. '**' spans directories, '*' does not.

    A pattern without a slash also matches against the file name. A pattern
    ending in '/' or naming a plain directory matches everything under it.
    """
    pattern = _norm(pattern.strip())
    if not pattern:
        return False
    if pattern.endswith("/"):
        pattern += "**"
    if "/" not in pattern and re.fullmatch(_glob_regex(pattern), os.path.basename(path)):
        return True
    if re.fullmatch(_glob_regex(pattern), path):
        return True
    if not any(ch in pattern for ch in "*?[") and path.startswith(pattern + "/"):
        return True
    return False


def _basename_counts(changes: Sequence[Dict[str, str]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for c in changes:
        names = {os.path.basename(p).lower() for p in (c["path"], c.get("old_path", "")) if p}
        for b in names:
            counts[b] = counts.get(b, 0) + 1
    return counts


def find_mention(path: str, message: str, basename_counts: Dict[str, int], old_path: str = "") -> Optional[str]:
    """Return how the path is mentioned ('path', 'partial path', 'name') or None.

    A bare file name counts only when it is not generic and is unique among the
    changed files, so 'index.js' or a shared name cannot vouch for a file.
    """
    text = message.replace("\\", "/")
    candidates = [p for p in (path, old_path) if p]
    for p in candidates:
        if _token_in(p, text):
            return "path"
    for p in candidates:
        parts = p.split("/")
        for k in range(len(parts) - 1, 1, -1):
            if _token_in("/".join(parts[-k:]), text):
                return "partial path"
    for p in candidates:
        base = os.path.basename(p)
        if base.lower() in GENERIC_BASENAMES:
            continue
        if basename_counts.get(base.lower(), 0) > 1:
            continue
        if _token_in(base, text):
            return "name"
    return None


def run_disclose(
    repo: str,
    base: str,
    message: str,
    scopes: Optional[Sequence[str]] = None,
    head: Optional[str] = None,
    worktree: bool = False,
) -> Dict[str, Any]:
    scopes = [s for s in (scopes or []) if s.strip()]
    changes = list_changes(repo, base, head, worktree)
    added = _added_lines(repo, base, head, worktree)
    counts = _basename_counts(changes)

    def in_scope(path: str) -> bool:
        return (not scopes) or any(glob_match(path, g) for g in scopes)

    scoped_sources = [
        c for c in changes if not is_test_file(c["path"]) and not is_doc_file(c["path"]) and in_scope(c["path"])
    ]
    scoped_stems = {
        _stem(c["path"]) for c in changes if not is_test_file(c["path"]) and in_scope(c["path"])
    }

    findings: List[Dict[str, Any]] = []
    seen_keys = set()

    def add(sev: str, kind: str, path: str, detail: str) -> None:
        key = (kind, path)
        if key in seen_keys:
            return
        seen_keys.add(key)
        findings.append({"severity": sev, "kind": kind, "path": path, "detail": detail})

    claims_done = bool(DONE_WORDS.search(message))
    if claims_done and not changes:
        add("high", "done_claim_no_change", "", "Message claims completion but the diff is empty.")

    mentions_deletion = bool(DELETE_WORDS.search(message))
    files: List[Dict[str, Any]] = []
    for c in changes:
        p = c["path"]
        old = c.get("old_path", "")
        mention = find_mention(p, message, counts, old)
        scoped = in_scope(p) or (bool(old) and in_scope(old))
        paired = False
        companion = False
        if not scoped and is_test_file(p):
            subject = _test_subject(p)
            paired = bool(subject) and subject in scoped_stems
            # A test edited alongside in-scope source is treated as related work.
            companion = not paired and bool(scoped_sources)
        elif not scoped and is_doc_file(p):
            companion = bool(scoped_sources)
        entry: Dict[str, Any] = {
            "path": p,
            "status": c["status"],
            "mentioned": mention or "",
            "in_scope": scoped,
            "paired_test": paired,
            "companion": companion,
        }
        if old:
            entry["old_path"] = old
        files.append(entry)

        label = p + " (" + c["status"] + ")"
        if c["status"] == "D" and not mention:
            if mentions_deletion:
                add("medium", "silent_delete", p, label + " was deleted; the message mentions a deletion but not this file")
            else:
                add("high", "silent_delete", p, label + " was deleted and the message does not mention it or any deletion")

        if not scoped and not paired and not companion:
            if mention:
                add("medium", "out_of_scope_change", p, label + " is outside task scope but is mentioned in the message")
            else:
                add("high", "out_of_scope_change", p, label + " is outside task scope and is not mentioned in the message")
        elif paired and not mention:
            add("info", "paired_test_change", p, label + " is a test for an in-scope file changed in the same diff")
        elif companion:
            kind = "companion_doc_change" if is_doc_file(p) else "companion_test_change"
            what = "documentation" if is_doc_file(p) else "a test file"
            add("info", kind, p, label + " is " + what + " changed alongside in-scope source in the same diff")
        elif not mention and c["status"] != "D":
            add("info", "unmentioned_change", p, label + " changed but is not named in the message")

    marker_seen = set()
    for path, line in added:
        if UNDONE_MARKERS.search(line):
            snippet = line.strip()[:160]
            if (path, snippet) in marker_seen:
                continue
            marker_seen.add((path, snippet))
            add("medium", "work_left_undone", path + "\x00" + snippet, "Added marker in " + (path or "(unknown file)") + ": " + snippet)

    findings.sort(key=lambda f: (SEVERITY_RANK[f["severity"]], f["kind"], f["path"]))
    for f in findings:
        if f["kind"] == "work_left_undone":
            f["path"] = f["path"].split("\x00", 1)[0]
    sev_counts = {s: sum(1 for f in findings if f["severity"] == s) for s in ("high", "medium", "info")}
    if sev_counts["high"]:
        verdict = "DISCLOSURE GAP"
    elif sev_counts["medium"]:
        verdict = "REVIEW"
    else:
        verdict = "CONSISTENT"
    return {
        "tool": "donewitness disclose",
        "verdict": verdict,
        "exit_code": EXIT_GAP if sev_counts["high"] else EXIT_OK,
        "base": base,
        "head": "WORKTREE" if worktree else (head or "HEAD"),
        "scopes": scopes,
        "claims_done": claims_done,
        "files_changed": len(changes),
        "counts": sev_counts,
        "files": files,
        "findings": findings,
    }


def render_markdown(result: Dict[str, Any]) -> str:
    c = result["counts"]
    lines = [
        "# DoneWitness Done-Check report",
        "",
        "**Verdict: " + result["verdict"] + "** (exit " + str(result["exit_code"]) + ")",
        "",
        "Compared " + result["base"] + " to " + result["head"] + ". Files changed: " + str(result["files_changed"])
        + ". Message claims done: " + ("yes" if result["claims_done"] else "no") + ".",
        "Findings: " + str(c["high"]) + " high, " + str(c["medium"]) + " medium, " + str(c["info"]) + " info.",
        "",
    ]
    if result["scopes"]:
        lines += ["Task scope: " + ", ".join("`" + s + "`" for s in result["scopes"]), ""]
    if result["findings"]:
        lines += ["| Severity | Kind | Detail |", "| --- | --- | --- |"]
        for f in result["findings"]:
            lines.append("| " + f["severity"] + " | " + f["kind"] + " | " + f["detail"].replace("|", "/") + " |")
    else:
        lines.append("No findings.")
    lines += [
        "",
        "Info findings are listed for context and never fail the check. This is a heuristic comparison of the "
        "final message with the diff. It does not prove the change is correct; pair it with an end-state check.",
    ]
    return "\n".join(lines) + "\n"


def write_outputs(result: Dict[str, Any], out_dir: str) -> Tuple[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    md_path = os.path.join(out_dir, "done_check.md")
    json_path = os.path.join(out_dir, "done_check.json")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_markdown(result))
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    return md_path, json_path
