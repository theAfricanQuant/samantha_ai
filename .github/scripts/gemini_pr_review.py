#!/usr/bin/env python3
"""Lightweight, zero-dependency open-source Gemini PR reviewer for GitHub Actions.

Reads AGENTS.md + the PR git diff, calls Gemini Flash directly with the repo's
own GEMINI_API_KEY secret (zero third-party SaaS middlemen), and creates or
updates a single marked PR comment.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

COMMENT_MARKER = "<!-- samantha-ai-gemini-pr-review -->"
MAX_DIFF_CHARS = 36_000
MODELS = ("gemini-3.8-flash", "gemini-3.1-flash-lite")


def _gh_request(method: str, path: str, token: str, payload: dict | None = None) -> dict | list:
    url = f"https://api.github.com{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "samantha-ai-pr-reviewer",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _call_gemini(api_key: str, prompt: str) -> tuple[str, str]:
    last_err = ""
    for model in MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1400},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            parts = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [])
            )
            text = "".join(str(p.get("text", "")) for p in parts).strip()
            if text:
                return model, text
        except urllib.error.HTTPError as exc:
            last_err = f"{model}: HTTP {exc.code}"
            continue
        except Exception as exc:  # noqa: BLE001
            last_err = f"{model}: {exc}"
            continue
    raise RuntimeError(f"All Gemini models failed ({last_err})")


def main() -> int:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("GEMINI_API_KEY repository secret is not configured yet — skipping AI review.")
        return 0

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    pr_num = os.environ.get("PR_NUMBER", "").strip()
    base_sha = os.environ.get("BASE_SHA", "").strip()
    head_sha = os.environ.get("HEAD_SHA", "").strip()
    if not all((token, repo, pr_num, base_sha, head_sha)):
        print("Missing GitHub PR environment variables — skipping.")
        return 0

    stat = subprocess.run(
        ["git", "diff", "--stat", f"{base_sha}...{head_sha}"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    diff = subprocess.run(
        ["git", "diff", f"{base_sha}...{head_sha}", "--", ".", ":(exclude)frontend/package-lock.json", ":(exclude)backend/uv.lock"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if not diff:
        print("Empty PR diff — skipping review.")
        return 0

    agents_md = Path("AGENTS.md").read_text(encoding="utf-8")[:6000] if Path("AGENTS.md").is_file() else ""
    truncated_note = ""
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS]
        truncated_note = "\n\n[Note: diff truncated to 36,000 chars for review.]"

    prompt = (
        "You are a concise, senior code reviewer for the Samantha AI repository.\n"
        "Review this Pull Request against the repo's rules & gotchas in AGENTS.md.\n\n"
        "Output clean GitHub Markdown with ONLY high-signal findings:\n"
        "1. **Summary** (2-3 bullets of what changed)\n"
        "2. **Issues & Risks** (bugs, security/secret leaks, regressions against AGENTS.md Hard-Won Gotchas — or 'None found')\n"
        "3. **Living Docs Check** (confirm whether UI/feature/config changes updated `ui-annotated-guide.html`, `docs/FEATURES_AND_PATTERNS.md`, `README.md`, `AGENTS.md` as required)\n"
        "4. **Optional Suggestions** (at most 3 brief, concrete improvements — skip nitpicks)\n\n"
        f"=== AGENTS.md ===\n{agents_md}\n\n"
        f"=== DIFF STAT ===\n{stat}\n\n"
        f"=== PR DIFF ===\n{diff}{truncated_note}\n"
    )

    model_used, review_md = _call_gemini(api_key, prompt)
    body = (
        f"{COMMENT_MARKER}\n"
        f"### 🤖 Open-Source Gemini PR Review (`{model_used}`)\n\n"
        f"{review_md}\n"
    )

    # Update existing comment if present so pushes don't spam the PR
    existing = _gh_request("GET", f"/repos/{repo}/issues/{pr_num}/comments?per_page=50", token)
    comment_id = None
    if isinstance(existing, list):
        for item in existing:
            if isinstance(item, dict) and COMMENT_MARKER in str(item.get("body") or ""):
                comment_id = item.get("id")
                break

    if comment_id:
        _gh_request("PATCH", f"/repos/{repo}/issues/comments/{comment_id}", token, {"body": body})
        print(f"Updated PR #{pr_num} review comment ({comment_id}) via {model_used}.")
    else:
        _gh_request("POST", f"/repos/{repo}/issues/{pr_num}/comments", token, {"body": body})
        print(f"Posted PR #{pr_num} review comment via {model_used}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
