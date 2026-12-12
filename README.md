# RepoSight

**Put the whole repository in one prompt. Find the bugs that live *between* files.**

RepoSight packs an entire codebase (every file, every line number) into a single request to
**SubQ Savant** and asks it to reason across all of it at once: cross-file bug hunts,
architecture maps, cited Q&A and repo-wide migrations. Then it checks every `path:line`
citation the model gives against the real files, so you can see it actually read everything.

Built for the Subquadratic **Contextmaxxing Competition** · #BuiltWithSavant

![httpx audit](docs/screenshots/httpx-audit.png)

## Why one giant prompt instead of retrieval

The bugs that hurt most are the ones no single file shows you: docs that describe an API that
was removed three releases ago, a caller and a callee that disagree on a signature, a config
key that nothing reads. A retrieval pipeline only shows the model the top-k chunks that look
similar to the question, and "similar" is exactly what these bugs are not. With a 4M-token
context, Savant can hold the README, the docs, the changelog and every source file at the same
time, and connect a line in `docs/` to a line in `src/` it was never told to look at.

## Real runs (one Savant request each)

| Repo | Mode | Files | Prompt tokens | Time | Citations verified |
|---|---|---|---|---|---|
| encode/httpx | audit | 106 | 349,522 | 476 s | 33 of 34 |
| pallets/click | map | 161 | 442,240 | 184 s | 193 of 204 |

Full outputs are in [`runs/`](runs/). Sample findings from the httpx audit, all checked by hand
against the repository:

- `docs/advanced/transports.md:190` uses `httpx.Mounts(...)`, a class that does not exist
  anywhere in the package (mounting is the `mounts=` argument in `httpx/_client.py`), and the
  example is missing a comma.
- `README.md:104` and `docs/index.md:148` say "HTTPX requires Python 3.9+", but
  `pyproject.toml:9` says `requires-python = ">=3.10"`.
- `docs/api.md` documents `Response.next()`, `URL.authority` and `URL.is_ssl`, which the code
  no longer has and `CHANGELOG.md` records as removed.

None of these can be found by reading one file.

## How it uses Savant

- Endpoint: `https://api.subq.ai/v1/chat/completions` (OpenAI-compatible), model
  `subq-savant-1.4`, streamed (`stream: true`) so long requests don't hit gateway timeouts.
- **One request per task.** The whole packed repository goes in the user message:
  `=== FILE: path (N lines) ===` headers and `N| code` line prefixes, so the model can cite
  exact locations. No chunking, no embeddings, no vector store.
- Prompts demand `path:line` citations for every claim. `audit` returns a JSON array of
  findings with a `why_cross_file` field explaining which files had to be read together.
- `reasoning_effort` is configurable (`SUBQ_REASONING_EFFORT`, default `medium`); if the
  reasoning budget is used up with no answer, RepoSight retries once with `low`.
- Packs up to 3.8M tokens; bigger repos are narrowed with `--include` / `--exclude`.

## Install and use

```bash
git clone https://github.com/Alkaid472/reposight && cd reposight
export SUBQ_API_KEY=sk-...          # from console.subq.ai

python -m reposight pack  https://github.com/encode/httpx > packed.txt   # just pack, no API call
python -m reposight audit https://github.com/encode/httpx -n 8           # cross-file bug hunt
python -m reposight map   ./my-repo                                      # architecture + Mermaid
python -m reposight ask   ./my-repo "Where is retry logic and who calls it?"
python -m reposight migrate ./my-repo "Rename get_user to fetch_user everywhere"  # diff, git apply --check
python -m reposight audit ./big-repo --include 'src/*' --exclude '*/locale/*'
```

Every run prints a verification line and writes `runs/<time>-<mode>-<repo>.json` (tokens,
time, findings, verified and unverified citations) plus the raw answer as `.md`.
`--dry-run` packs and builds the prompt without calling the API.

Pure Python standard library (Python 3.10+). `tiktoken` is used for token counts if installed.
Tests: `python -m pytest tests`.

## Files

- `reposight/core.py`: packer, prompts, streaming Savant client, citation verifier, diff check
- `reposight/cli.py`: command line
- `runs/`: real outputs from the runs above
- `tests/`: packer and verifier tests

## License

MIT. Repositories analysed in `runs/` belong to their authors (httpx: BSD-3-Clause,
click: BSD-3-Clause); only short cited excerpts appear here.
