#!/usr/bin/env python3
"""Self-hosted GitHub Activity Dashboard & Isometric Calendar SVG generator.

Fetches real GitHub profile, repository, language, commit-hour, and contribution
calendar metrics via GitHub GraphQL API v4 using only Python's standard library,
and writes two theme-matched SVG dashboards into assets/:
  - assets/github-dashboard.svg
  - assets/github-isometric.svg
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from typing import Any

GRAPHQL_URL = "https://api.github.com/graphql"
DEFAULT_USERNAME = os.environ.get("GITHUB_USERNAME", "nitingupta954")
IST_OFFSET = dt.timedelta(hours=5, minutes=30)

LANG_COLORS_FALLBACK = {
    "TypeScript": "#3178c6",
    "JavaScript": "#f1e05a",
    "Python": "#3572A5",
    "C++": "#f34b7d",
    "C": "#555555",
    "HTML": "#e34c26",
    "CSS": "#563d7c",
    "Shell": "#89e051",
    "Dockerfile": "#384d54",
    "Jupyter Notebook": "#DA5B0B",
    "Rust": "#dea584",
    "Go": "#00ADD8",
    "Java": "#b07219",
}


def graphql_query(query: str, variables: dict[str, Any], token: str) -> dict[str, Any]:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "nitingupta954-profile-stats-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "errors" in data and not data.get("data"):
        raise RuntimeError(f"GitHub GraphQL error: {data['errors']}")
    return data["data"]


PRIMARY_QUERY = """
query($login: String!) {
  user(login: $login) {
    id
    login
    name
    email
    createdAt
    followers { totalCount }
    following { totalCount }
    pullRequests(first: 1) { totalCount }
    issues(first: 1) { totalCount }
    repositoriesContributedTo(first: 1, contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]) {
      totalCount
    }
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
      totalRepositoriesWithContributedCommits
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            weekday
            color
          }
        }
      }
      commitContributionsByRepository(maxRepositories: 100) {
        contributions { totalCount }
        repository {
          name
          primaryLanguage { name color }
          languages(first: 6, orderBy: {field: SIZE, direction: DESC}) {
            edges {
              size
              node { name color }
            }
          }
        }
      }
    }
    repositories(first: 100, ownerAffiliations: OWNER, orderBy: {field: PUSHED_AT, direction: DESC}) {
      totalCount
      nodes {
        name
        isFork
        isPrivate
        stargazerCount
        forkCount
        watchers { totalCount }
        diskUsage
        pushedAt
        primaryLanguage { name color }
        languages(first: 8, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node { name color }
          }
        }
      }
    }
  }
}
"""


def fetch_commit_hours(login: str, user_id: str, repo_names: list[str], token: str) -> list[int]:
    """Fetch commit timestamps across up to 18 recently pushed repos and bucket by IST hour."""
    hours = [0] * 24
    if not repo_names:
        return hours

    aliases = []
    for idx, name in enumerate(repo_names[:18]):
        safe_name = name.replace('"', '\\"')
        aliases.append(
            f'''
            r{idx}: repository(owner: $login, name: "{safe_name}") {{
              defaultBranchRef {{
                target {{
                  ... on Commit {{
                    history(first: 80, author: {{ id: $uid }}) {{
                      nodes {{ committedDate }}
                    }}
                  }}
                }}
              }}
            }}
            '''
        )

    query = f"""
    query($login: String!, $uid: ID!) {{
      {' '.join(aliases)}
    }}
    """
    try:
        data = graphql_query(query, {"login": login, "uid": user_id}, token)
    except Exception as exc:
        print(f"Warning: commit hour query partial/skipped: {exc}", file=sys.stderr)
        return hours

    for repo_obj in (data or {}).values():
        if not repo_obj:
            continue
        branch = repo_obj.get("defaultBranchRef") or {}
        target = branch.get("target") or {}
        history = target.get("history") or {}
        for node in history.get("nodes") or []:
            ts_raw = node.get("committedDate")
            if not ts_raw:
                continue
            ts = dt.datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            ist_dt = ts.astimezone(dt.timezone(IST_OFFSET))
            hours[ist_dt.hour] += 1
    return hours


def compute_metrics(raw: dict[str, Any], token: str) -> dict[str, Any]:
    user = raw["user"]
    cc = user["contributionsCollection"]
    cal = cc["contributionCalendar"]
    weeks = cal["weeks"]

    all_days = []
    for w_idx, week in enumerate(weeks):
        for d in week["contributionDays"]:
            all_days.append({
                "week": w_idx,
                "weekday": d["weekday"],
                "date": d["date"],
                "count": d["contributionCount"],
            })

    month_buckets: dict[str, int] = defaultdict(int)
    for d in all_days:
        month_buckets[d["date"][:7]] += d["count"]
    sorted_months = sorted(month_buckets.items())

    best_streak = 0
    running = 0
    highest_day = {"count": 0, "date": ""}
    total_days_in_cal = max(1, len(all_days))
    for d in all_days:
        c = d["count"]
        if c > 0:
            running += 1
            best_streak = max(best_streak, running)
        else:
            running = 0
        if c > highest_day["count"]:
            highest_day = {"count": c, "date": d["date"]}

    current_streak = 0
    idx = len(all_days) - 1
    if idx >= 0 and all_days[idx]["count"] == 0:
        idx -= 1
    while idx >= 0 and all_days[idx]["count"] > 0:
        current_streak += 1
        idx -= 1

    repos = user["repositories"]["nodes"]
    owned_non_fork = [r for r in repos if not r["isFork"]]
    public_count = sum(1 for r in owned_non_fork if not r["isPrivate"])
    total_stars = sum(r["stargazerCount"] for r in owned_non_fork)
    total_forks = sum(r["forkCount"] for r in owned_non_fork)
    total_watchers = sum(r["watchers"]["totalCount"] for r in owned_non_fork)
    disk_mb = sum(r["diskUsage"] for r in owned_non_fork) / 1024.0

    lang_bytes: dict[str, int] = defaultdict(int)
    lang_colors: dict[str, str] = {}
    for r in owned_non_fork:
        for edge in r["languages"]["edges"]:
            lname = edge["node"]["name"]
            lcolor = edge["node"]["color"] or LANG_COLORS_FALLBACK.get(lname, "#8b949e")
            lang_bytes[lname] += edge["size"]
            lang_colors[lname] = lcolor

    commit_lang_weight: dict[str, float] = defaultdict(float)
    for item in cc["commitContributionsByRepository"]:
        c_count = item["contributions"]["totalCount"]
        r_info = item["repository"]
        edges = r_info["languages"]["edges"]
        total_edge_bytes = sum(e["size"] for e in edges)
        if total_edge_bytes > 0:
            for e in edges:
                lname = e["node"]["name"]
                lcolor = e["node"]["color"] or LANG_COLORS_FALLBACK.get(lname, "#8b949e")
                lang_colors[lname] = lcolor
                commit_lang_weight[lname] += c_count * (e["size"] / total_edge_bytes)
        elif r_info.get("primaryLanguage"):
            lname = r_info["primaryLanguage"]["name"]
            lcolor = r_info["primaryLanguage"]["color"] or LANG_COLORS_FALLBACK.get(lname, "#8b949e")
            lang_colors[lname] = lcolor
            commit_lang_weight[lname] += c_count

    top_repo_names = [r["name"] for r in owned_non_fork if not r["isPrivate"]][:18]
    hourly_commits = fetch_commit_hours(user["login"], user["id"], top_repo_names, token)

    created = dt.datetime.fromisoformat(user["createdAt"].replace("Z", "+00:00"))
    now = dt.datetime.now(dt.timezone.utc)
    years_on_gh = max(1, (now - created).days // 365)

    total_commits_1y = cc["totalCommitContributions"] + cc["restrictedContributionsCount"]

    return {
        "login": user["login"],
        "name": user["name"] or user["login"],
        "email": user["email"] or "ng61315@gmail.com",
        "joined_label": f"Joined {created.strftime('%b %Y')} ({years_on_gh}y+)",
        "followers": user["followers"]["totalCount"],
        "following": user["following"]["totalCount"],
        "public_repos": public_count,
        "total_repos": user["repositories"]["totalCount"],
        "total_stars": total_stars,
        "total_forks": total_forks,
        "total_watchers": total_watchers,
        "disk_mb": round(disk_mb, 1),
        "total_contributions": cal["totalContributions"],
        "restricted_contributions": cc["restrictedContributionsCount"],
        "total_commits": total_commits_1y,
        "total_prs": cc["totalPullRequestContributions"],
        "all_time_prs": (user.get("pullRequests") or {}).get("totalCount", cc["totalPullRequestContributions"]),
        "total_reviews": cc["totalPullRequestReviewContributions"],
        "total_issues": cc["totalIssueContributions"],
        "all_time_issues": (user.get("issues") or {}).get("totalCount", cc["totalIssueContributions"]),
        "contributed_to": user["repositoriesContributedTo"]["totalCount"],
        "weeks": weeks,
        "monthly_totals": sorted_months,
        "current_streak": current_streak,
        "best_streak": best_streak,
        "highest_day": highest_day,
        "avg_per_day": round(cal["totalContributions"] / total_days_in_cal, 2),
        "lang_bytes": dict(sorted(lang_bytes.items(), key=lambda x: -x[1])),
        "commit_langs": dict(sorted(commit_lang_weight.items(), key=lambda x: -x[1])),
        "lang_colors": lang_colors,
        "hourly_commits": hourly_commits,
        "snapshot_label": (
            f"Window: {all_days[0]['date']} to {all_days[-1]['date']}"
            if all_days
            else "365-day rolling window"
        ),
        "is_placeholder": False,
    }


def make_placeholder_metrics() -> dict[str, Any]:
    """Build deterministic zero-fabrication placeholder structure before first GitHub Action sync."""
    now = dt.datetime.now(dt.timezone.utc)
    start = now - dt.timedelta(days=364)
    weeks = []
    cur = start - dt.timedelta(days=(start.weekday() + 1) % 7)
    for _ in range(53):
        days = []
        for wd in range(7):
            days.append({
                "date": cur.strftime("%Y-%m-%d"),
                "contributionCount": 0,
                "weekday": wd,
                "color": "#161b22",
            })
            cur += dt.timedelta(days=1)
        weeks.append({"contributionDays": days})

    return {
        "login": DEFAULT_USERNAME,
        "name": "Nitin Gupta",
        "email": "ng61315@gmail.com",
        "joined_label": "Manual sync via GitHub Actions",
        "followers": 0,
        "following": 0,
        "public_repos": 0,
        "total_repos": 0,
        "total_stars": 0,
        "total_forks": 0,
        "total_watchers": 0,
        "disk_mb": 0.0,
        "total_contributions": 0,
        "restricted_contributions": 0,
        "total_commits": 0,
        "total_prs": 0,
        "all_time_prs": 0,
        "total_reviews": 0,
        "total_issues": 0,
        "all_time_issues": 0,
        "contributed_to": 0,
        "weeks": weeks,
        "monthly_totals": [],
        "current_streak": 0,
        "best_streak": 0,
        "highest_day": {"count": 0, "date": "—"},
        "avg_per_day": 0.0,
        "lang_bytes": {},
        "commit_langs": {},
        "lang_colors": LANG_COLORS_FALLBACK,
        "hourly_commits": [0] * 24,
        "snapshot_label": "Awaiting manual workflow run",
        "is_placeholder": True,
    }


def make_test_fixture_metrics() -> dict[str, Any]:
    """Synthetic fixture ONLY for local layout geometry testing (never committed)."""
    m = make_placeholder_metrics()
    m["is_placeholder"] = False
    m["joined_label"] = "Joined Oct 2024 (2y+)"
    m["public_repos"] = 24
    m["total_repos"] = 28
    m["total_stars"] = 38
    m["total_forks"] = 9
    m["total_watchers"] = 14
    m["disk_mb"] = 142.5
    m["total_contributions"] = 842
    m["total_commits"] = 690
    m["total_prs"] = 34
    m["all_time_prs"] = 64
    m["total_reviews"] = 12
    m["total_issues"] = 18
    m["all_time_issues"] = 27
    m["contributed_to"] = 19
    m["current_streak"] = 7
    m["best_streak"] = 23
    m["highest_day"] = {"count": 19, "date": "2026-11-14"}
    m["avg_per_day"] = 2.31
    m["lang_bytes"] = {
        "TypeScript": 420000,
        "Python": 310000,
        "JavaScript": 165000,
        "C++": 95000,
        "CSS": 40000,
    }
    m["commit_langs"] = {
        "TypeScript": 260,
        "Python": 215,
        "JavaScript": 110,
        "C++": 75,
        "Shell": 30,
    }
    m["hourly_commits"] = [14, 9, 4, 1, 0, 0, 2, 5, 8, 12, 18, 22, 15, 19, 24, 28, 31, 27, 25, 29, 34, 41, 36, 22]
    for wi, w in enumerate(m["weeks"]):
        for di, d in enumerate(w["contributionDays"]):
            val = (wi * 7 + di * 11) % 13
            cnt = 0 if val < 5 else (val - 4) * (1 + (wi % 3))
            d["contributionCount"] = min(19, cnt)
    buckets: dict[str, int] = defaultdict(int)
    for w in m["weeks"]:
        for d in w["contributionDays"]:
            buckets[d["date"][:7]] += d["contributionCount"]
    m["monthly_totals"] = sorted(buckets.items())
    m["snapshot_label"] = "Layout Preview Fixture"
    return m


def _donut_segments(
    items: list[tuple[str, float]],
    colors: dict[str, str],
    cx: float,
    cy: float,
    r: float,
    stroke_w: float,
) -> tuple[str, str]:
    """Return SVG arc paths and legend markup for a top-5 donut chart."""
    if not items or sum(v for _, v in items) <= 0:
        ring = f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#21262d" stroke-width="{stroke_w}"/>'
        legend = '<text x="22" y="95" fill="#8b949e" font-size="11.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Pending GitHub sync...</text>'
        return ring, legend

    top5 = items[:5]
    rest = sum(v for _, v in items[5:])
    if rest > 0:
        top5 = top5 + [("Other", rest)]

    total = sum(v for _, v in top5)
    circ = 2 * math.pi * r
    offset = 0.0
    arcs = []
    legend_rows = []
    for idx, (name, val) in enumerate(top5):
        frac = val / total
        seg_len = frac * circ
        col = colors.get(name, LANG_COLORS_FALLBACK.get(name, "#8b949e"))
        arcs.append(
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{col}" stroke-width="{stroke_w}" '
            f'stroke-dasharray="{seg_len:.2f} {circ:.2f}" stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 {cx} {cy})"/>'
        )
        offset += seg_len

        if idx < 5:
            ly = 62 + idx * 23
            pct = frac * 100
            legend_rows.append(
                f'<rect x="22" y="{ly - 9}" width="10" height="10" rx="2.5" fill="{col}"/>'
                f'<text x="38" y="{ly}" fill="#e6edf3" font-size="11.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">{html.escape(name)}</text>'
                f'<text x="200" y="{ly}" text-anchor="end" fill="#8b949e" font-size="11" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{pct:.1f}%</text>'
            )

    return "\n      ".join(arcs), "\n      ".join(legend_rows)


def _spline_chart(monthly_totals: list[tuple[str, int]], x0: float, y0: float, w: float, h: float) -> str:
    """Build smooth area spline chart matching Image 3's top-right panel."""
    if not monthly_totals or all(v == 0 for _, v in monthly_totals):
        return (
            f'<line x1="{x0}" y1="{y0 + h}" x2="{x0 + w}" y2="{y0 + h}" stroke="#30363d" stroke-width="1"/>'
            f'<text x="{x0 + w/2}" y="{y0 + h/2 + 4}" text-anchor="middle" fill="#6e7681" font-size="11" '
            f'font-family="ui-monospace,SFMono-Regular,Menlo,monospace">Awaiting initial GitHub Action run</text>'
        )

    vals = [v for _, v in monthly_totals]
    max_v = max(max(vals), 10)
    step = 10 ** max(0, len(str(max_v)) - 1)
    y_max = int(math.ceil(max_v / max(1, step // 2)) * max(1, step // 2))

    n = len(vals)
    pts = []
    for i, v in enumerate(vals):
        px = x0 + (i / max(1, n - 1)) * w
        py = y0 + h - (v / y_max) * h
        pts.append((px, py))

    path_d = f"M {pts[0][0]:.1f} {pts[0][1]:.1f}"
    for i in range(1, len(pts)):
        prev_x, prev_y = pts[i - 1]
        cur_x, cur_y = pts[i]
        cx = (prev_x + cur_x) / 2
        path_d += f" C {cx:.1f} {prev_y:.1f}, {cx:.1f} {cur_y:.1f}, {cur_x:.1f} {cur_y:.1f}"

    area_d = f"{path_d} L {pts[-1][0]:.1f} {y0 + h:.1f} L {pts[0][0]:.1f} {y0 + h:.1f} Z"

    grid_lines = []
    for frac in [0.0, 0.5, 1.0]:
        gy = y0 + h - frac * h
        gval = int(round(frac * y_max))
        grid_lines.append(
            f'<line x1="{x0}" y1="{gy:.1f}" x2="{x0 + w}" y2="{gy:.1f}" stroke="#21262d" stroke-dasharray="3,3" stroke-width="1"/>'
            f'<text x="{x0 + w + 6}" y="{gy + 3.5:.1f}" fill="#8b949e" font-size="9.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{gval}</text>'
        )

    x_labels = []
    for i, (ym, _) in enumerate(monthly_totals):
        if i == 0 or i == n - 1 or (i % 2 == 0 and (n - 1 - i) >= 2):
            lx = x0 + (i / max(1, n - 1)) * w
            lbl = ym[2:].replace("-", "/")
            x_labels.append(
                f'<text x="{lx:.1f}" y="{y0 + h + 14}" text-anchor="middle" fill="#8b949e" font-size="9.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{lbl}</text>'
            )

    return (
        f'{"".join(grid_lines)}'
        f'<path d="{area_d}" fill="url(#splineFill)"/>'
        f'<path d="{path_d}" fill="none" stroke="#34d399" stroke-width="2.4" stroke-linecap="round"/>'
        f'{"".join(x_labels)}'
    )


def render_dashboard_svg(m: dict[str, Any]) -> str:
    W, H = 880, 560
    pending_banner = ""
    if m["is_placeholder"]:
        pending_banner = (
            '<rect x="476" y="24" width="370" height="24" rx="6" fill="#1c2128" stroke="#30363d"/>'
            '<text x="661" y="40" text-anchor="middle" fill="#f59e0b" font-size="11" '
            'font-family="ui-monospace,SFMono-Regular,Menlo,monospace">Run "Update GitHub Profile Stats" workflow to sync</text>'
        )

    spline_svg = _spline_chart(m["monthly_totals"], x0=440, y0=48, w=384, h=94)
    repo_arcs, repo_legend = _donut_segments(list(m["lang_bytes"].items()), m["lang_colors"], cx=318, cy=108, r=41, stroke_w=15)
    commit_arcs, commit_legend = _donut_segments(list(m["commit_langs"].items()), m["lang_colors"], cx=318, cy=108, r=41, stroke_w=15)

    hours = m["hourly_commits"]
    max_h = max(max(hours), 1)
    bar_svg = []
    chart_x0, chart_y0, chart_w, chart_h = 34, 52, 356, 94
    bar_pitch = chart_w / 24.0
    bar_w = max(8.0, bar_pitch - 3.5)
    for hr, val in enumerate(hours):
        bh = (val / max_h) * chart_h if val > 0 else 2
        bx = chart_x0 + hr * bar_pitch
        by = chart_y0 + chart_h - bh
        col = "#34d399" if val > 0 else "#21262d"
        bar_svg.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="2" fill="{col}"/>')
        if hr in (0, 6, 12, 18, 23):
            bar_svg.append(
                f'<text x="{bx + bar_w/2:.1f}" y="{chart_y0 + chart_h + 15}" text-anchor="middle" fill="#8b949e" font-size="10" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{hr}</text>'
            )

    y_ticks_hr = []
    for frac in [0.0, 0.5, 1.0]:
        gy = chart_y0 + chart_h - frac * chart_h
        gv = int(round(frac * max_h)) if max(hours) > 0 else 0
        y_ticks_hr.append(
            f'<line x1="{chart_x0}" y1="{gy:.1f}" x2="{chart_x0 + chart_w}" y2="{gy:.1f}" stroke="#21262d" stroke-width="1"/>'
            f'<text x="{chart_x0 - 6}" y="{gy + 3.5:.1f}" text-anchor="end" fill="#8b949e" font-size="9.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{gv}</text>'
        )

    scope_note = "Includes private contributions" if m["restricted_contributions"] > 0 else "Public GitHub activity"
    contrib_text = f'{m["total_contributions"]:,} Contributions in Last Year' if not m["is_placeholder"] else "Contributions: Pending Action Sync"

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="100%">
  <defs>
    <linearGradient id="splineFill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#34d399" stop-opacity="0.45"/>
      <stop offset="100%" stop-color="#34d399" stop-opacity="0.03"/>
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="12" ry="12" fill="#0d1117" stroke="#30363d" stroke-width="1"/>

  <!-- Top Summary Banner Card -->
  <rect x="16" y="16" width="848" height="156" rx="10" fill="#10151d" stroke="#21262d" stroke-width="1"/>
  {pending_banner}
  <text x="34" y="44" fill="#fb7185" font-size="20" font-weight="700" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">{html.escape(m["login"])} ({html.escape(m["name"])})</text>

  <!-- Vector Icons for Summary Rows -->
  <g fill="#facc15">
    <circle cx="40" cy="64" r="4"/>
    <circle cx="40" cy="88" r="4" fill="#38bdf8"/>
    <circle cx="40" cy="112" r="4" fill="#34d399"/>
    <rect x="34" y="131" width="12" height="9" rx="1.5" fill="none" stroke="#8b949e" stroke-width="1.3"/>
    <path d="M34.5 131.5l5.5 4.5 5.5-4.5" fill="none" stroke="#8b949e" stroke-width="1.2"/>
  </g>
  <text x="54" y="68" fill="#79c0ff" font-size="12.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">{contrib_text}</text>
  <text x="54" y="92" fill="#79c0ff" font-size="12.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">{m["public_repos"]} Public Repositories · {m["total_stars"]} Stars</text>
  <text x="54" y="116" fill="#79c0ff" font-size="12.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">{html.escape(m["joined_label"])}</text>
  <text x="54" y="140" fill="#8b949e" font-size="12" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{html.escape(m["email"])}</text>

  <text x="824" y="34" text-anchor="end" fill="#79c0ff" font-size="11" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">contributions in the last year</text>
  {spline_svg}

  <!-- Panel 1: Stats (Top Left) -->
  <g transform="translate(16, 184)">
    <rect width="416" height="172" rx="10" fill="#10151d" stroke="#21262d" stroke-width="1"/>
    <text x="22" y="30" fill="#fb7185" font-size="16" font-weight="700" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Stats</text>

    <!-- Crisp Vector Metric Icons -->
    <g stroke="#facc15" fill="none" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">
      <polygon points="28,49 30,53 34,53.5 31,56.5 31.8,60.5 28,58.5 24.2,60.5 25,56.5 22,53.5 26,53" fill="#facc15"/>
      <circle cx="28" cy="80" r="3.5"/>
      <line x1="21" y1="80" x2="24.5" y2="80"/>
      <line x1="31.5" y1="80" x2="35" y2="80"/>
      <circle cx="25" cy="100" r="2"/>
      <circle cx="25" cy="109" r="2"/>
      <circle cx="31" cy="109" r="2"/>
      <path d="M25 102v5M25 104c0-2 6-2 6 3"/>
      <circle cx="28" cy="128" r="5"/>
      <circle cx="28" cy="128" r="1.5" fill="#facc15"/>
      <rect x="23" y="147" width="10" height="10" rx="1.5"/>
      <line x1="23" y1="151" x2="33" y2="151"/>
    </g>

    <g font-size="12.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">
      <text x="44" y="60" fill="#79c0ff">Total Stars:</text>
      <text x="222" y="60" text-anchor="end" fill="#e6edf3" font-weight="600" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{m["total_stars"]}</text>

      <text x="44" y="84" fill="#79c0ff">Total Commits (1y):</text>
      <text x="222" y="84" text-anchor="end" fill="#e6edf3" font-weight="600" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{m["total_commits"]}</text>

      <text x="44" y="108" fill="#79c0ff">Total PRs:</text>
      <text x="222" y="108" text-anchor="end" fill="#e6edf3" font-weight="600" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{m["all_time_prs"]} ({m["total_prs"]} 1y)</text>

      <text x="44" y="132" fill="#79c0ff">Total Issues:</text>
      <text x="222" y="132" text-anchor="end" fill="#e6edf3" font-weight="600" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{m["all_time_issues"]} ({m["total_issues"]} 1y)</text>

      <text x="44" y="156" fill="#79c0ff">Contributed to:</text>
      <text x="222" y="156" text-anchor="end" fill="#e6edf3" font-weight="600" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{m["contributed_to"]}</text>
    </g>

    <!-- Stylized Gold Octocat Emblem -->
    <g transform="translate(272, 42) scale(3.8)">
      <path fill="#facc15" fill-rule="evenodd" clip-rule="evenodd" d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z"/>
    </g>
  </g>

  <!-- Panel 2: Top Languages by Repo (Top Right) -->
  <g transform="translate(448, 184)">
    <rect width="416" height="172" rx="10" fill="#10151d" stroke="#21262d" stroke-width="1"/>
    <text x="22" y="30" fill="#fb7185" font-size="16" font-weight="700" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Top Languages by Repo</text>
    {repo_legend}
    {repo_arcs}
  </g>

  <!-- Panel 3: Top Languages by Commit (Bottom Left) -->
  <g transform="translate(16, 368)">
    <rect width="416" height="172" rx="10" fill="#10151d" stroke="#21262d" stroke-width="1"/>
    <text x="22" y="30" fill="#fb7185" font-size="16" font-weight="700" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Top Languages by Commit</text>
    {commit_legend}
    {commit_arcs}
  </g>

  <!-- Panel 4: Commits by Hour IST (Bottom Right) -->
  <g transform="translate(448, 368)">
    <rect width="416" height="172" rx="10" fill="#10151d" stroke="#21262d" stroke-width="1"/>
    <text x="22" y="30" fill="#fb7185" font-size="16" font-weight="700" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Commits (UTC +5:30)</text>
    <text x="392" y="30" text-anchor="end" fill="#6e7681" font-size="10" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">per day hour</text>
    {"".join(y_ticks_hr)}
    {"".join(bar_svg)}
  </g>

  <!-- Footer meta -->
  <text x="20" y="553" fill="#6e7681" font-size="9.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">Source: GitHub GraphQL API · {scope_note}</text>
  <text x="860" y="553" text-anchor="end" fill="#6e7681" font-size="9.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{html.escape(m["snapshot_label"])}</text>
</svg>
'''


def _tier_index(count: int, max_c: int) -> int:
    if count <= 0:
        return 0
    if max_c <= 4:
        return min(4, count)
    q = count / max_c
    if q <= 0.25:
        return 1
    if q <= 0.50:
        return 2
    if q <= 0.75:
        return 3
    return 4


def render_isometric_svg(m: dict[str, Any]) -> str:
    W, H = 880, 486
    weeks = m["weeks"]
    all_counts = [d["contributionCount"] for w in weeks for d in w["contributionDays"]]
    max_c = max(all_counts) if all_counts else 0

    ISO_COLORS = {
        0: ("#21262d", "#161b22", "#0d1117"),
        1: ("#0e4429", "#0a331f", "#072315"),
        2: ("#006d32", "#005426", "#003d1b"),
        3: ("#26a641", "#1d8533", "#156426"),
        4: ("#39d353", "#2ab041", "#1f8831"),
    }
    GRID_2D_COLORS = {
        0: "#161b22",
        1: "#0e4429",
        2: "#006d32",
        3: "#26a641",
        4: "#39d353",
    }

    origin_x = 124.0
    origin_y = 218.0
    dx_w, dy_w = 5.2, 2.3
    dx_d, dy_d = -5.6, 2.5
    tile_s = 0.85

    iso_polys = []
    p0 = (origin_x - 4, origin_y - 3)
    p1 = (origin_x + len(weeks) * dx_w + 4, origin_y + len(weeks) * dy_w - 2)
    p2 = (p1[0] + 7 * dx_d, p1[1] + 7 * dy_d + 4)
    p3 = (p0[0] + 7 * dx_d - 4, p0[1] + 7 * dy_d + 2)
    iso_polys.append(
        f'<polygon points="{p0[0]:.1f},{p0[1]:.1f} {p1[0]:.1f},{p1[1]:.1f} {p2[0]:.1f},{p2[1]:.1f} {p3[0]:.1f},{p3[1]:.1f}" '
        f'fill="#161b22" stroke="#30363d" stroke-width="1"/>'
    )

    for wi, week in enumerate(weeks):
        for di, day in enumerate(week["contributionDays"]):
            cnt = day["contributionCount"]
            tier = _tier_index(cnt, max_c)
            top_c, left_c, right_c = ISO_COLORS[tier]
            bh = 2.0 if cnt == 0 else min(34.0, 5.0 + (cnt / max(1, max_c)) * 29.0)

            bx = origin_x + wi * dx_w + di * dx_d
            by = origin_y + wi * dy_w + di * dy_d

            v0 = (bx, by)
            v1 = (bx + dx_w * tile_s, by + dy_w * tile_s)
            v2 = (bx + (dx_w + dx_d) * tile_s, by + (dy_w + dy_d) * tile_s)
            v3 = (bx + dx_d * tile_s, by + dy_d * tile_s)

            t0 = (v0[0], v0[1] - bh)
            t1 = (v1[0], v1[1] - bh)
            t2 = (v2[0], v2[1] - bh)
            t3 = (v3[0], v3[1] - bh)

            iso_polys.append(
                f'<polygon points="{v3[0]:.1f},{v3[1]:.1f} {v2[0]:.1f},{v2[1]:.1f} {t2[0]:.1f},{t2[1]:.1f} {t3[0]:.1f},{t3[1]:.1f}" fill="{left_c}"/>'
            )
            iso_polys.append(
                f'<polygon points="{v2[0]:.1f},{v2[1]:.1f} {v1[0]:.1f},{v1[1]:.1f} {t1[0]:.1f},{t1[1]:.1f} {t2[0]:.1f},{t2[1]:.1f}" fill="{right_c}"/>'
            )
            iso_polys.append(
                f'<polygon points="{t0[0]:.1f},{t0[1]:.1f} {t1[0]:.1f},{t1[1]:.1f} {t2[0]:.1f},{t2[1]:.1f} {t3[0]:.1f},{t3[1]:.1f}" fill="{top_c}"/>'
            )

    lang_items = list(m["lang_bytes"].items())[:7]
    total_lb = sum(v for _, v in lang_items)
    lang_bar_svg = []
    lang_dots_svg = []
    bar_x = 24.0
    bar_total_w = 832.0
    if total_lb > 0:
        dot_x = 24.0
        for lname, lval in lang_items:
            col = m["lang_colors"].get(lname, LANG_COLORS_FALLBACK.get(lname, "#8b949e"))
            sw = (lval / total_lb) * bar_total_w
            lang_bar_svg.append(f'<rect x="{bar_x:.1f}" y="114" width="{max(2.0, sw):.1f}" height="8" fill="{col}"/>')
            bar_x += sw
            pct = (lval / total_lb) * 100
            label = f"{lname} {pct:.1f}%"
            if dot_x + len(label) * 6.5 < 850:
                lang_dots_svg.append(
                    f'<circle cx="{dot_x + 4}" cy="136" r="4" fill="{col}"/>'
                    f'<text x="{dot_x + 12}" y="140" fill="#8b949e" font-size="11" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">{html.escape(label)}</text>'
                )
                dot_x += len(label) * 6.8 + 22
    else:
        lang_bar_svg.append(f'<rect x="24" y="114" width="{bar_total_w}" height="8" rx="4" fill="#21262d"/>')
        lang_dots_svg.append('<text x="24" y="140" fill="#6e7681" font-size="11" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Language distribution syncs on first GitHub Action run</text>')

    grid_2d = []
    g_x0, g_y0 = 24, 392
    cell_pitch = 15.6
    cell_sz = 11.5
    for wi, week in enumerate(weeks[:53]):
        for di, day in enumerate(week["contributionDays"]):
            tier = _tier_index(day["contributionCount"], max_c)
            cx = g_x0 + wi * cell_pitch
            cy = g_y0 + di * 10.5
            grid_2d.append(
                f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{cell_sz}" height="8.5" rx="2" fill="{GRID_2D_COLORS[tier]}"/>'
            )

    hd = m["highest_day"]
    highest_lbl = f'{hd["count"]} on {hd["date"]}' if hd["count"] > 0 else "—"

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="100%">
  <defs>
    <clipPath id="langBarClip">
      <rect x="24" y="114" width="832" height="8" rx="4"/>
    </clipPath>
  </defs>

  <rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="12" ry="12" fill="#0d1117" stroke="#30363d" stroke-width="1"/>

  <!-- Profile Activity Header Strip -->
  <polygon points="28,20 23,29 28,29 26,36 33,26 28,26" fill="#facc15"/>
  <text x="40" y="34" fill="#58a6ff" font-size="16" font-weight="700" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">{html.escape(m["name"])} · GitHub Activity &amp; Isometric Calendar</text>
  <text x="856" y="34" text-anchor="end" fill="#8b949e" font-size="11.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">@{html.escape(m["login"])}</text>

  <!-- 4 Compact Stat Columns -->
  <g font-size="11.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">
    <text x="24" y="58" fill="#58a6ff" font-weight="600">Activity (1y)</text>
    <text x="24" y="76" fill="#c9d1d9">Commits: <tspan fill="#e6edf3" font-weight="600">{m["total_commits"]}</tspan></text>
    <text x="24" y="94" fill="#c9d1d9">PRs: <tspan fill="#e6edf3" font-weight="600">{m["total_prs"]}</tspan> · Reviews: <tspan fill="#e6edf3" font-weight="600">{m["total_reviews"]}</tspan></text>

    <text x="250" y="58" fill="#58a6ff" font-weight="600">Community</text>
    <text x="250" y="76" fill="#c9d1d9">Followers: <tspan fill="#e6edf3" font-weight="600">{m["followers"]}</tspan></text>
    <text x="250" y="94" fill="#c9d1d9">Contributed to: <tspan fill="#e6edf3" font-weight="600">{m["contributed_to"]} repos</tspan></text>

    <text x="470" y="58" fill="#58a6ff" font-weight="600">Repositories</text>
    <text x="470" y="76" fill="#c9d1d9">Public: <tspan fill="#e6edf3" font-weight="600">{m["public_repos"]}</tspan> · Total: <tspan fill="#e6edf3" font-weight="600">{m["total_repos"]}</tspan></text>
    <text x="470" y="94" fill="#c9d1d9">Disk Usage: <tspan fill="#e6edf3" font-weight="600">{m["disk_mb"]} MB</tspan></text>

    <text x="690" y="58" fill="#58a6ff" font-weight="600">Impact</text>
    <text x="690" y="76" fill="#c9d1d9">Stargazers: <tspan fill="#e6edf3" font-weight="600">{m["total_stars"]}</tspan></text>
    <text x="690" y="94" fill="#c9d1d9">Forks: <tspan fill="#e6edf3" font-weight="600">{m["total_forks"]}</tspan> · Watchers: <tspan fill="#e6edf3" font-weight="600">{m["total_watchers"]}</tspan></text>
  </g>

  <!-- Most Used Languages Progress Bar -->
  <g clip-path="url(#langBarClip)">
    {"".join(lang_bar_svg)}
  </g>
  {"".join(lang_dots_svg)}

  <line x1="24" y1="152" x2="856" y2="152" stroke="#21262d" stroke-width="1"/>

  <!-- Isometric 3D Calendar Section -->
  <rect x="24" y="163" width="12" height="11" rx="2" fill="none" stroke="#58a6ff" stroke-width="1.3"/>
  <line x1="24" y1="167" x2="36" y2="167" stroke="#58a6ff" stroke-width="1.2"/>
  <text x="42" y="173" fill="#58a6ff" font-size="13" font-weight="600" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Contributions Calendar (3D Isometric)</text>
  {"".join(iso_polys)}

  <!-- Right Panel: Commit Streaks & Daily Pace -->
  <g transform="translate(492, 174)">
    <rect x="0" y="12" width="364" height="164" rx="10" fill="#10151d" stroke="#21262d" stroke-width="1"/>

    <circle cx="24" cy="36" r="4.5" fill="#f59e0b"/>
    <text x="35" y="40" fill="#58a6ff" font-size="13" font-weight="600" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Commit Streaks</text>
    <text x="20" y="66" fill="#8b949e" font-size="12.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Current streak:</text>
    <text x="344" y="66" text-anchor="end" fill="#34d399" font-size="12.5" font-weight="700" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{m["current_streak"]} days</text>
    <text x="20" y="88" fill="#8b949e" font-size="12.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Best streak:</text>
    <text x="344" y="88" text-anchor="end" fill="#e6edf3" font-size="12.5" font-weight="700" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{m["best_streak"]} days</text>

    <line x1="20" y1="104" x2="344" y2="104" stroke="#21262d" stroke-width="1"/>

    <polyline points="20,127 24,122 27,125 31,119" fill="none" stroke="#34d399" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
    <text x="36" y="126" fill="#58a6ff" font-size="13" font-weight="600" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Contributions Pace</text>
    <text x="20" y="148" fill="#8b949e" font-size="12.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Peak in a day:</text>
    <text x="344" y="148" text-anchor="end" fill="#e6edf3" font-size="12" font-weight="600" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{html.escape(highest_lbl)}</text>
    <text x="20" y="166" fill="#8b949e" font-size="12.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Average per day:</text>
    <text x="344" y="166" text-anchor="end" fill="#e6edf3" font-size="12" font-weight="600" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">~{m["avg_per_day"]}</text>
  </g>

  <!-- 2D Contribution Calendar Strip -->
  <text x="24" y="382" fill="#8b949e" font-size="11.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">53-Week Activity Heatmap</text>
  <text x="756" y="382" text-anchor="end" fill="#8b949e" font-size="10.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">Less</text>
  <rect x="762" y="373" width="9" height="9" rx="2" fill="#161b22"/>
  <rect x="774" y="373" width="9" height="9" rx="2" fill="#0e4429"/>
  <rect x="786" y="373" width="9" height="9" rx="2" fill="#006d32"/>
  <rect x="798" y="373" width="9" height="9" rx="2" fill="#26a641"/>
  <rect x="810" y="373" width="9" height="9" rx="2" fill="#39d353"/>
  <text x="856" y="382" text-anchor="end" fill="#8b949e" font-size="10.5" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">More</text>
  {"".join(grid_2d)}
</svg>
'''


def main():
    parser = argparse.ArgumentParser(description="Generate self-hosted GitHub stats SVGs.")
    parser.add_argument("--username", default=DEFAULT_USERNAME)
    parser.add_argument("--out-dir", default="assets")
    parser.add_argument("--init-placeholder", action="store_true", help="Emit zero-fabrication placeholder SVGs without network.")
    parser.add_argument("--test-fixture", action="store_true", help="Emit temporary layout-test SVGs for visual geometry inspection.")
    args = parser.parse_args()

    if args.test_fixture:
        metrics = make_test_fixture_metrics()
    elif args.init_placeholder:
        metrics = make_placeholder_metrics()
    else:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            print("Error: GH_TOKEN or GITHUB_TOKEN environment variable is required.", file=sys.stderr)
            sys.exit(1)
        raw = graphql_query(PRIMARY_QUERY, {"login": args.username}, token)
        if not raw or not raw.get("user"):
            raise RuntimeError(f"GitHub user {args.username!r} not found.")
        metrics = compute_metrics(raw, token)

    os.makedirs(args.out_dir, exist_ok=True)
    dash_path = os.path.join(args.out_dir, "github-dashboard.svg")
    iso_path = os.path.join(args.out_dir, "github-isometric.svg")

    with open(dash_path, "w", encoding="utf-8") as f:
        f.write(render_dashboard_svg(metrics))
    with open(iso_path, "w", encoding="utf-8") as f:
        f.write(render_isometric_svg(metrics))

    print(f"Wrote {dash_path} and {iso_path} (contributions={metrics['total_contributions']})")


if __name__ == "__main__":
    main()
