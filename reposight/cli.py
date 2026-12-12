"""reposight CLI: python -m reposight <mode> <repo> [question]"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import core


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="reposight",
                                 description="Whole-repo-in-one-prompt code intelligence on SubQ Savant")
    ap.add_argument("mode", choices=["pack", "audit", "map", "ask", "migrate"])
    ap.add_argument("repo", help="local path or git URL")
    ap.add_argument("question", nargs="?", default="")
    ap.add_argument("--include", action="append", help="glob of files to include (repeatable)")
    ap.add_argument("--exclude", action="append", help="glob of files to skip (repeatable)")
    ap.add_argument("-n", type=int, default=10, help="max findings for audit")
    ap.add_argument("--out", default="runs", help="directory for run reports")
    ap.add_argument("--dry-run", action="store_true", help="pack and build the prompt, no API call")
    a = ap.parse_args(argv)

    repo = core.pack(a.repo, a.include, a.exclude)
    print(f"[pack] {repo.root.name}: {repo.summary()}", file=sys.stderr)
    if repo.tokens > core.MAX_TOKENS_CONTEXT:
        print(f"Too big for one Savant request (> {core.MAX_TOKENS_CONTEXT:,} tokens). "
              "Narrow it with --include.", file=sys.stderr)
        return 2
    if a.mode == "pack":
        sys.stdout.write(repo.text)
        return 0
    if a.mode in ("ask", "migrate") and not a.question:
        ap.error(f"{a.mode} needs a question/change")

    msgs = core.build_messages(repo, a.mode, a.question, a.n)
    print(f"[savant] one request, model {core.MODEL}...", file=sys.stderr)
    res = core.call_savant(msgs, dry_run=a.dry_run)
    if not a.dry_run and not res["content"].strip():
        print("[savant] reasoning used the whole budget; retrying with reasoning_effort=low",
              file=sys.stderr)
        res = core.call_savant(msgs, max_tokens=64000, effort="low")
    out = res["content"]
    report = {"repo": str(a.repo), "mode": a.mode, "question": a.question,
              "files": len(repo.files), "est_tokens": repo.tokens, "usage": res["usage"],
              "seconds": res["seconds"], "model": core.MODEL}
    if a.mode == "audit":
        report["findings"] = core.extract_json(out)
    if a.mode == "migrate":
        report["git_apply_check"] = core.check_diff(repo, out)
    report["citations"] = core.verify_citations(repo, out)
    print(out)
    c = report["citations"]
    print(f"\n[verify] {len(c['verified'])} citations verified, {len(c['unverified'])} unverified; "
          f"prompt tokens {res['usage'].get('prompt_tokens')}, {res['seconds']}s", file=sys.stderr)
    od = Path(a.out)
    od.mkdir(parents=True, exist_ok=True)
    stem = f"{time.strftime('%Y%m%d-%H%M%S')}-{a.mode}-{repo.root.name}"
    (od / f"{stem}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    (od / f"{stem}.md").write_text(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
