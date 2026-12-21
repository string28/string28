#!/usr/bin/env python3
"""Update GitHub profile README summary and language tables via GitHub REST API.

Uses only the Python standard library. Supports --self-test / --dry-run to
validate marker replacement and table formatting offline.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

SUMMARY_START = "<!-- SUMMARY_TABLE:START -->"
SUMMARY_END = "<!-- SUMMARY_TABLE:END -->"
LANG_START = "<!-- LANG_TABLE:START -->"
LANG_END = "<!-- LANG_TABLE:END -->"

BAR_WIDTH = 16
TOP_LANGS = 8
API_BASE = "https://api.github.com"


def api_get_json(url: str, token: str | None = None) -> tuple[object, dict[str, str]]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "string28-profile-stats-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        return data, resp_headers


def parse_next_link(link_header: str | None) -> str | None:
    if not link_header:
        return None
    for part in link_header.split(","):
        match = re.search(r'<([^>]+)>;\s*rel="next"', part)
        if match:
            return match.group(1)
    return None


def fetch_all_owned_repos(username: str, token: str | None) -> list[dict]:
    query = urllib.parse.urlencode({"per_page": 100, "type": "owner", "sort": "pushed"})
    url: str | None = f"{API_BASE}/users/{urllib.parse.quote(username)}/repos?{query}"
    repos: list[dict] = []
    while url:
        page, headers = api_get_json(url, token)
        if not isinstance(page, list):
            raise RuntimeError(f"Unexpected repos response for {username}: {type(page)}")
        repos.extend(page)
        url = parse_next_link(headers.get("link"))
    return repos


def make_bar(pct: float, width: int = BAR_WIDTH) -> str:
    if pct >= 2.0:
        filled = max(1, min(width, round((pct / 100.0) * width)))
    else:
        filled = 0
    return ("█" * filled) + ("░" * (width - filled))


def aggregate_stats(
    user: dict,
    all_repos: list[dict],
    repo_languages: dict[str, dict[str, int]],
    username: str,
) -> dict:
    username_l = username.lower()
    total_public = int(user.get("public_repos", len(all_repos)))
    authored = [
        r
        for r in all_repos
        if not r.get("fork") and str(r.get("name", "")).lower() != username_l
    ]
    total_stars = sum(int(r.get("stargazers_count", 0)) for r in authored)

    lang_bytes: dict[str, int] = {}
    lang_repo_count: dict[str, int] = {}
    for r in authored:
        name = str(r.get("name", ""))
        langs = repo_languages.get(name, {})
        for lang, b in langs.items():
            if not b or int(b) <= 0:
                continue
            lang_bytes[lang] = lang_bytes.get(lang, 0) + int(b)
            lang_repo_count[lang] = lang_repo_count.get(lang, 0) + 1

    sorted_langs = sorted(lang_bytes.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    total_bytes = sum(lang_bytes.values())

    recent_langs: list[str] = []
    for r in sorted(authored, key=lambda item: str(item.get("pushed_at", "")), reverse=True):
        primary = r.get("language")
        if primary and primary not in recent_langs:
            recent_langs.append(primary)
        if len(recent_langs) == 4:
            break
    if not recent_langs:
        recent_langs = [lang for lang, _ in sorted_langs[:4]]

    return {
        "total_public": total_public,
        "authored_count": len(authored),
        "total_stars": total_stars,
        "followers": int(user.get("followers", 0)),
        "following": int(user.get("following", 0)),
        "sorted_langs": sorted_langs,
        "lang_repo_count": lang_repo_count,
        "total_bytes": total_bytes,
        "recent_langs": recent_langs,
        "updated_date": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }


def render_summary_table(stats: dict) -> str:
    if stats["sorted_langs"] and stats["total_bytes"] > 0:
        top_name, top_bytes = stats["sorted_langs"][0]
        top_pct = (top_bytes / stats["total_bytes"]) * 100.0
        top_lang_str = f"**{top_name}** ({top_pct:.2f}%)"
    else:
        top_lang_str = "—"

    recent_str = ", ".join(f"`{lang}`" for lang in stats["recent_langs"]) or "—"
    lines = [
        "| Métrica | Valor |",
        "| :--- | :--- |",
        f"| Repositórios públicos autorais | **{stats['authored_count']}** *({stats['total_public']} totais incluindo forks)* |",
        f"| Estrelas recebidas | **{stats['total_stars']}** |",
        f"| Seguidores / Seguindo | **{stats['followers']}** / **{stats['following']}** |",
        f"| Linguagem mais usada (em bytes) | {top_lang_str} |",
        f"| Linguagens principais recentes | {recent_str} |",
        f"| Última atualização automática | `{stats['updated_date']}` |",
    ]
    return "\n".join(lines)


def render_lang_table(stats: dict) -> str:
    total_bytes = stats["total_bytes"]
    sorted_langs = stats["sorted_langs"]
    repo_count = stats["lang_repo_count"]

    lines = [
        "| # | Linguagem | Participação | Distribuição | Repositórios |",
        "| :-: | :--- | ---: | :--- | :-: |",
    ]

    if total_bytes <= 0 or not sorted_langs:
        lines.append("| — | Sem dados disponíveis | `0.00%` | `" + ("░" * BAR_WIDTH) + "` | 0 |")
        return "\n".join(lines)

    top = sorted_langs[:TOP_LANGS]
    rest = sorted_langs[TOP_LANGS:]

    for idx, (lang, b) in enumerate(top, start=1):
        pct = (b / total_bytes) * 100.0
        bar = make_bar(pct)
        lines.append(
            f"| {idx} | **{lang}** | `{pct:.2f}%` | `{bar}` | {repo_count.get(lang, 0)} |"
        )

    if rest:
        rest_bytes = sum(b for _, b in rest)
        rest_pct = (rest_bytes / total_bytes) * 100.0
        rest_names = ", ".join(lang for lang, _ in rest)
        bar = make_bar(rest_pct)
        lines.append(
            f"| — | **Outras** *({rest_names})* | `{rest_pct:.2f}%` | `{bar}` | — |"
        )

    return "\n".join(lines)


def replace_section(content: str, start_marker: str, end_marker: str, body: str) -> str:
    pattern = re.compile(
        rf"({re.escape(start_marker)}\r?\n).*?(\r?\n{re.escape(end_marker)})",
        re.DOTALL,
    )
    if not pattern.search(content):
        raise ValueError(f"Markers not found in README.md: {start_marker} .. {end_marker}")
    return pattern.sub(lambda m: f"{m.group(1)}{body}{m.group(2)}", content, count=1)


def update_readme_text(content: str, stats: dict) -> str:
    summary = render_summary_table(stats)
    langs = render_lang_table(stats)
    updated = replace_section(content, SUMMARY_START, SUMMARY_END, summary)
    updated = replace_section(updated, LANG_START, LANG_END, langs)
    return updated


def run_self_test(readme_path: Path) -> int:
    original = readme_path.read_text(encoding="utf-8")
    mock_user = {"public_repos": 30, "followers": 16, "following": 15}
    mock_repos = [
        {"name": "string28", "fork": False, "stargazers_count": 0, "language": None, "pushed_at": "2026-12-21T23:40:00Z"},
        {"name": "omnipad", "fork": False, "stargazers_count": 2, "language": "Python", "pushed_at": "2026-12-21T23:32:00Z"},
        {"name": "safe-ram-cleaner", "fork": False, "stargazers_count": 1, "language": "C#", "pushed_at": "2026-12-21T23:31:00Z"},
        {"name": "pc-remote-ai", "fork": False, "stargazers_count": 0, "language": "Dart", "pushed_at": "2026-12-21T23:30:00Z"},
        {"name": "MINDUP", "fork": False, "stargazers_count": 3, "language": "TypeScript", "pushed_at": "2026-04-24T14:41:00Z"},
        {"name": "Gomes", "fork": False, "stargazers_count": 3, "language": "JavaScript", "pushed_at": "2025-09-26T17:45:00Z"},
        {"name": "some-fork", "fork": True, "stargazers_count": 999, "language": "Rust", "pushed_at": "2026-12-20T00:00:00Z"},
    ]
    mock_langs = {
        "omnipad": {"Python": 50000},
        "safe-ram-cleaner": {"C#": 20000},
        "pc-remote-ai": {"Python": 15000, "Dart": 10000},
        "MINDUP": {"TypeScript": 40000},
        "Gomes": {"JavaScript": 100000, "CSS": 3000, "HTML": 2000, "Shell": 500, "PHP": 400, "C++": 300, "C": 200, "Java": 100},
        "some-fork": {"Rust": 999999},
    }
    stats = aggregate_stats(mock_user, mock_repos, mock_langs, "string28")
    assert stats["authored_count"] == 5, stats["authored_count"]
    assert stats["total_stars"] == 9, stats["total_stars"]
    assert "Rust" not in dict(stats["sorted_langs"]), "Fork languages must be excluded"

    updated = update_readme_text(original, stats)
    assert SUMMARY_START in updated and SUMMARY_END in updated
    assert LANG_START in updated and LANG_END in updated
    assert "**JavaScript**" in updated
    assert "**Outras**" in updated
    print("Self-test PASSED.")
    print("\n--- Preview Summary Table ---")
    print(render_summary_table(stats))
    print("\n--- Preview Language Table ---")
    print(render_lang_table(stats))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Update GitHub profile README tables.")
    parser.add_argument("--username", default=os.environ.get("GITHUB_USERNAME", "string28"))
    parser.add_argument("--readme", default="README.md")
    parser.add_argument("--dry-run", action="store_true", help="Do not write README.md")
    parser.add_argument("--self-test", action="store_true", help="Run offline validation only")
    args = parser.parse_args()

    readme_path = Path(args.readme)
    if args.self_test:
        return run_self_test(readme_path)

    token = os.environ.get("GITHUB_TOKEN") or None
    user, _ = api_get_json(f"{API_BASE}/users/{urllib.parse.quote(args.username)}", token)
    if not isinstance(user, dict):
        raise RuntimeError("Unexpected user response from GitHub API")

    all_repos = fetch_all_owned_repos(args.username, token)
    username_l = args.username.lower()
    repo_languages: dict[str, dict[str, int]] = {}
    for repo in all_repos:
        if repo.get("fork") or str(repo.get("name", "")).lower() == username_l:
            continue
        langs_url = repo.get("languages_url")
        if not langs_url:
            continue
        langs, _ = api_get_json(langs_url, token)
        if isinstance(langs, dict):
            repo_languages[str(repo["name"])] = {
                str(k): int(v) for k, v in langs.items() if isinstance(v, (int, float))
            }

    stats = aggregate_stats(user, all_repos, repo_languages, args.username)
    original = readme_path.read_text(encoding="utf-8")
    updated = update_readme_text(original, stats)

    if args.dry_run:
        print(render_summary_table(stats))
        print()
        print(render_lang_table(stats))
        return 0

    if updated != original:
        readme_path.write_text(updated, encoding="utf-8")
        print(f"Updated {readme_path} ({stats['authored_count']} authored repos, {stats['total_bytes']} bytes).")
    else:
        print("README.md is already up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
