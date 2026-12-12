"""RepoSight core: pack a whole repository into one prompt, ask SubQ Savant, verify citations."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

API_BASE = os.environ.get("SUBQ_BASE_URL", "https://api.subq.ai/v1")
MODEL = os.environ.get("SUBQ_MODEL", "subq-savant-1.4")
MAX_TOKENS_CONTEXT = 3_800_000

SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "target", ".venv", "venv",
             "__pycache__", ".next", ".cache", "coverage", ".idea", ".vscode", "third_party"}
SKIP_GLOBS = ["*.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "*.min.js", "*.min.css",
              "*.map", "*.png", "*.jpg", "*.jpeg", "*.gif", "*.ico", "*.pdf", "*.zip", "*.gz",
              "*.woff", "*.woff2", "*.ttf", "*.mp4", "*.mp3", "*.so", "*.dll", "*.exe", "*.bin",
              "*.pyc", "*.class", "*.jar", "*.wasm", "*.svg"]
MAX_FILE_BYTES = 400_000


def estimate_tokens(text: str) -> int:
    try:
        import tiktoken  # type: ignore
        return len(tiktoken.get_encoding("cl100k_base").encode(text, disallowed_special=()))
    except Exception:
        return max(1, len(text) // 4)


@dataclass
class PackedRepo:
    root: Path
    files: dict[str, list[str]] = field(default_factory=dict)
    text: str = ""
    tokens: int = 0

    def summary(self) -> str:
        lines = sum(len(v) for v in self.files.values())
        return f"{len(self.files)} files, {lines:,} lines, ~{self.tokens:,} tokens"


def _gitignore_patterns(root: Path) -> list[str]:
    gi = root / ".gitignore"
    if not gi.exists():
        return []
    pats = []
    for line in gi.read_text(errors="ignore").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not line.startswith("!"):
            pats.append(line.rstrip("/"))
    return pats


def _skipped(rel: str, name: str, patterns: list[str]) -> bool:
    if any(fnmatch.fnmatch(name, g) for g in SKIP_GLOBS):
        return True
    for p in patterns:
        p2 = p.lstrip("/")
        if fnmatch.fnmatch(rel, p2) or fnmatch.fnmatch(name, p2) or rel.startswith(p2 + "/"):
            return True
    return False


def resolve_source(src: str) -> Path:
    if re.match(r"^(https?://|git@)", src):
        dest = Path(tempfile.mkdtemp(prefix="reposight-"))
        subprocess.run(["git", "clone", "--depth", "1", "-q", src, str(dest)], check=True)
        return dest
    return Path(src).resolve()


def pack(src: str | Path, include: list[str] | None = None,
         exclude: list[str] | None = None) -> PackedRepo:
    root = resolve_source(str(src))
    patterns = _gitignore_patterns(root)
    repo = PackedRepo(root=root)
    chunks = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            if _skipped(rel, name, patterns):
                continue
            if include and not any(fnmatch.fnmatch(rel, g) for g in include):
                continue
            if exclude and any(fnmatch.fnmatch(rel, g) for g in exclude):
                continue
            try:
                if full.stat().st_size > MAX_FILE_BYTES:
                    continue
                data = full.read_bytes()
            except OSError:
                continue
            if b"\x00" in data[:4096]:
                continue
            lines = data.decode("utf-8", errors="replace").splitlines()
            repo.files[rel] = lines
            body = "\n".join(f"{i}| {l}" for i, l in enumerate(lines, 1))
            chunks.append(f"=== FILE: {rel} ({len(lines)} lines) ===\n{body}\n")
    repo.text = "\n".join(chunks)
    repo.tokens = estimate_tokens(repo.text)
    return repo


SYSTEM = (
    "You are RepoSight, a senior engineer who has the ENTIRE repository below in context, "
    "every file with line numbers. Reason across files: call sites vs definitions, config vs code, "
    "docs vs behaviour. Every claim must cite exact locations as `path:line` taken from the "
    "`=== FILE:` headers and line numbers. Never invent paths or lines."
)

PROMPTS = {
    "audit": (
        "Find real bugs that can only be seen by reading several files together (mismatched "
        "signatures, wrong assumptions about another module, config keys that don't exist, dead "
        "error paths, inconsistent units, docs that contradict code). Return ONLY a JSON array, "
        "max {n} items, each: {{\"title\":str,\"severity\":\"high|medium|low\",\"files\":[\"path:line\",...],"
        "\"why_cross_file\":str,\"suggested_fix\":str}}."
    ),
    "map": (
        "Produce an architecture map in Markdown: purpose, entry points, main modules and what they "
        "own, data flow, external dependencies, and the 5 riskiest places, each with path:line "
        "citations. End with one Mermaid `flowchart TD` diagram of module dependencies."
    ),
    "ask": "Answer this question about the repository, citing path:line for every claim:\n\n{q}",
    "migrate": (
        "Make this repository-wide change: {q}\n\nReturn ONLY a unified diff (git format, a/ and b/ "
        "prefixes, correct hunk headers) touching every file that needs it. No prose."
    ),
}


def build_messages(repo: PackedRepo, mode: str, q: str = "", n: int = 10) -> list[dict]:
    task = PROMPTS[mode].format(q=q, n=n)
    user = f"<repository>\n{repo.text}\n</repository>\n\nTASK:\n{task}"
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def call_savant(messages: list[dict], max_tokens: int = 32000, dry_run: bool = False,
                effort: str = os.environ.get("SUBQ_REASONING_EFFORT", "medium")) -> dict:
    if dry_run:
        return {"content": "[]", "usage": {"prompt_tokens": 0}, "seconds": 0.0, "mock": True}
    key = os.environ.get("SUBQ_API_KEY", "")
    body = json.dumps({"model": MODEL, "messages": messages, "max_tokens": max_tokens,
                       "reasoning_effort": effort, "stream": True, "stream_options": {"include_usage": True}}).encode()
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(f"{API_BASE}/chat/completions", data=body, headers=headers)
    t0 = time.time()
    parts, usage, first = [], {}, None
    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            for raw in r:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                ev = json.loads(payload)
                if ev.get("usage"):
                    usage = ev["usage"]
                for ch in ev.get("choices", []):
                    piece = (ch.get("delta") or {}).get("content")
                    if piece:
                        if first is None:
                            first = round(time.time() - t0, 1)
                        parts.append(piece)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Savant API error {e.code}: {e.read()[:500].decode(errors='replace')}")
    return {"content": "".join(parts), "usage": usage, "seconds": round(time.time() - t0, 1),
            "first_token_seconds": first, "mock": False}


CITE_RE = re.compile(r"([A-Za-z0-9_./\-]+\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?")


def verify_citations(repo: PackedRepo, text: str) -> dict:
    ok, bad = [], []
    text = text.replace("\\_", "_").replace("\\*", "*")
    for m in CITE_RE.finditer(text):
        path, line = m.group(1).lstrip("./"), int(m.group(2))
        if path.startswith("a/") or path.startswith("b/"):
            path = path[2:]
        if path not in repo.files:  # allow a unique path suffix, e.g. core.py -> src/pkg/core.py
            hits = [f for f in repo.files if f.endswith("/" + path)]
            if len(hits) == 1:
                path = hits[0]
        lines = repo.files.get(path)
        (ok if lines is not None and 1 <= line <= len(lines) else bad).append(f"{path}:{line}")
    ok, bad = sorted(set(ok)), sorted(set(bad))
    total = len(ok) + len(bad)
    return {"verified": ok, "unverified": bad,
            "rate": round(len(ok) / total, 3) if total else None}


def extract_json(text: str):
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def check_diff(repo: PackedRepo, diff: str) -> tuple[bool, str]:
    m = re.search(r"(diff --git.*|--- a/.*)", diff, re.S)
    patch = m.group(1) if m else diff
    p = subprocess.run(["git", "apply", "--check", "-"], input=patch.encode(), cwd=repo.root,
                       capture_output=True)
    return p.returncode == 0, p.stderr.decode()[:2000]
