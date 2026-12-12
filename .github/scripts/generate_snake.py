#!/usr/bin/env python3
"""Generate animated light and dark GitHub contribution snake SVGs.

Uses only the Python standard library and fetches genuine contribution data
from the GitHub GraphQL API using GITHUB_TOKEN.
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass
from html import escape
import json
import os
import sys
import urllib.error
import urllib.request
from xml.etree import ElementTree as ET

GRAPHQL_URL = "https://api.github.com/graphql"

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            contributionLevel
            weekday
          }
        }
      }
    }
  }
}
""".strip()

LEVEL_MAP = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}

THEMES = {
    "light": {
        "levels": ["#ebedf0", "#9be9a8", "#40c463", "#30a14e", "#216e39"],
        "stroke": "rgba(27, 31, 35, 0.06)",
        "snake_head": "#6d28d9",
        "snake_body": ["#7c3aed", "#8b5cf6", "#a78bfa", "#c4b5fd"],
        "empty_eaten": "#ebedf0",
    },
    "dark": {
        "levels": ["#161b22", "#0e4429", "#006d32", "#26a641", "#39d353"],
        "stroke": "rgba(255, 255, 255, 0.05)",
        "snake_head": "#a78bfa",
        "snake_body": ["#8b5cf6", "#7c3aed", "#6d28d9", "#5b21b6"],
        "empty_eaten": "#161b22",
    },
}

CELL_SIZE = 12
CELL_GAP = 4
CELL_STEP = CELL_SIZE + CELL_GAP
MARGIN = 16
SNAKE_LENGTH = 5


@dataclass(frozen=True)
class Cell:
    col: int
    row: int
    level: int
    count: int
    date: str


def fetch_contribution_calendar(username: str, token: str) -> dict:
    """Query GitHub GraphQL API for the user's contribution calendar."""
    if not token:
        raise RuntimeError(
            "GITHUB_TOKEN is empty or missing; cannot retrieve genuine GitHub contribution data."
        )

    payload = json.dumps(
        {"query": GRAPHQL_QUERY, "variables": {"login": username}}
    ).encode("utf-8")

    request = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Jaswant-Karun-Contribution-Snake/1.0",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"GitHub GraphQL API returned HTTP {exc.code}: {detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed to reach GitHub GraphQL API: {exc.reason}") from exc

    data = json.loads(body)
    if data.get("errors"):
        raise RuntimeError(f"GitHub GraphQL API errors: {json.dumps(data['errors'])}")

    user = (data.get("data") or {}).get("user")
    if not user:
        raise RuntimeError(f"GitHub user '{username}' was not found in GraphQL response.")

    calendar = (user.get("contributionsCollection") or {}).get("contributionCalendar")
    if not calendar or not isinstance(calendar.get("weeks"), list):
        raise RuntimeError("Contribution calendar data missing from GraphQL response.")

    return calendar


def build_grid(calendar: dict) -> tuple[int, int, dict[tuple[int, int], Cell]]:
    """Convert GraphQL contributionCalendar weeks into a (cols, rows, cells) map."""
    weeks = calendar["weeks"]
    if not weeks:
        raise RuntimeError("Contribution calendar contains zero weeks.")

    cols = len(weeks)
    rows = 7
    cells: dict[tuple[int, int], Cell] = {}

    for col, week in enumerate(weeks):
        for day in week.get("contributionDays", []):
            row = int(day["weekday"])
            if not (0 <= row < rows):
                continue
            level = LEVEL_MAP.get(day.get("contributionLevel", "NONE"), 0)
            count = int(day.get("contributionCount", 0))
            date = str(day.get("date", ""))
            cells[(col, row)] = Cell(col=col, row=row, level=level, count=count, date=date)

    if not cells:
        raise RuntimeError("Contribution calendar contains no valid contribution days.")

    return cols, rows, cells


def bfs_path(
    start: tuple[int, int],
    goal: tuple[int, int] | None,
    targets: set[tuple[int, int]],
    cols: int,
    rows: int,
    preferred_dir: tuple[int, int],
) -> list[tuple[int, int]]:
    """Find shortest orthogonal grid path from start to goal (or nearest target)."""
    if start == goal or (goal is None and start in targets):
        return [start]

    dirs = [(1, 0), (0, 1), (0, -1), (-1, 0)]
    if preferred_dir in dirs:
        dirs = [preferred_dir] + [d for d in dirs if d != preferred_dir]

    queue: deque[tuple[int, int]] = deque([start])
    parent: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
    found: tuple[int, int] | None = None

    while queue:
        cur = queue.popleft()
        if (goal is not None and cur == goal) or (goal is None and cur in targets):
            found = cur
            break

        cx, cy = cur
        for dx, dy in dirs:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < cols and 0 <= ny < rows and (nx, ny) not in parent:
                parent[(nx, ny)] = cur
                queue.append((nx, ny))

    if found is None:
        return [start]

    path: list[tuple[int, int]] = []
    node: tuple[int, int] | None = found
    while node is not None:
        path.append(node)
        node = parent[node]
    path.reverse()
    return path


def compute_snake_path(
    cols: int, rows: int, cells: dict[tuple[int, int], Cell]
) -> tuple[list[tuple[int, int]], dict[tuple[int, int], int]]:
    """Compute a smooth grid path visiting every active contribution cell.

    Returns:
        grid_path: List of (col, row) positions inside the grid.
        eat_step: Map of (col, row) -> first index in grid_path where head visits it.
    """
    active_targets = {pos for pos, cell in cells.items() if cell.level > 0}

    start_row = 0
    while (0, start_row) not in cells and start_row < rows - 1:
        start_row += 1
    current = (0, start_row)

    grid_path: list[tuple[int, int]] = [current]
    eat_step: dict[tuple[int, int], int] = {}
    if current in active_targets:
        active_targets.remove(current)
        eat_step[current] = 0

    preferred_dir = (1, 0)

    if active_targets:
        remaining = set(active_targets)
        while remaining:
            segment = bfs_path(current, None, remaining, cols, rows, preferred_dir)
            for pos in segment[1:]:
                dx = pos[0] - current[0]
                dy = pos[1] - current[1]
                if (dx, dy) != (0, 0):
                    preferred_dir = (dx, dy)
                grid_path.append(pos)
                current = pos
                if pos in remaining:
                    remaining.remove(pos)
                    eat_step[pos] = len(grid_path) - 1
    else:
        # Genuine zero-contribution account: patrol grid cleanly without fabricating data.
        for col in range(cols):
            row_iter = range(rows) if col % 2 == 0 else range(rows - 1, -1, -1)
            for row in row_iter:
                pos = (col, row)
                if pos == current:
                    continue
                segment = bfs_path(current, pos, set(), cols, rows, preferred_dir)
                for step_pos in segment[1:]:
                    dx = step_pos[0] - current[0]
                    dy = step_pos[1] - current[1]
                    if (dx, dy) != (0, 0):
                        preferred_dir = (dx, dy)
                    grid_path.append(step_pos)
                    current = step_pos

    # Walk cleanly to the right edge for exit.
    exit_target = (cols - 1, current[1])
    if current != exit_target:
        exit_segment = bfs_path(current, exit_target, set(), cols, rows, (1, 0))
        grid_path.extend(exit_segment[1:])

    return grid_path, eat_step


def compress_segment_keyframes(
    seg_path: list[tuple[int, int]], active_pct: float = 95.0
) -> list[tuple[float, int, int]]:
    """Keep only start, corners, and end so linear CSS interpolation is exact."""
    total_steps = len(seg_path) - 1
    if total_steps <= 0:
        return [(0.0, seg_path[0][0], seg_path[0][1])]

    points: list[tuple[float, int, int]] = []
    for idx, (cx, cy) in enumerate(seg_path):
        is_endpoint = idx == 0 or idx == total_steps
        is_corner = False
        if not is_endpoint:
            px, py = seg_path[idx - 1]
            nx, ny = seg_path[idx + 1]
            is_corner = (cx - px, cy - py) != (nx - cx, ny - cy)

        if is_endpoint or is_corner:
            pct = (idx / total_steps) * active_pct
            points.append((pct, cx, cy))

    return points


def cell_xy(col: int, row: int) -> tuple[int, int]:
    return MARGIN + col * CELL_STEP, MARGIN + row * CELL_STEP


def render_svg(
    username: str,
    total_contributions: int,
    cols: int,
    rows: int,
    cells: dict[tuple[int, int], Cell],
    grid_path: list[tuple[int, int]],
    eat_step: dict[tuple[int, int], int],
    theme_name: str,
) -> str:
    """Render an animated self-contained SVG using pure CSS keyframes."""
    theme = THEMES[theme_name]
    width = MARGIN * 2 + cols * CELL_STEP - CELL_GAP
    height = MARGIN * 2 + rows * CELL_STEP - CELL_GAP

    start_row = grid_path[0][1]
    end_row = grid_path[-1][1]

    pre_entry = [(-k, start_row) for k in range(SNAKE_LENGTH, 0, -1)]
    post_exit = [(cols - 1 + k, end_row) for k in range(1, SNAKE_LENGTH + 1)]
    full_path = pre_entry + grid_path + post_exit

    # Head starts at full_path[SNAKE_LENGTH - 1] = (-1, start_row) at step 0,
    # and reaches full_path[-1] at step M - 1.
    motion_steps = len(grid_path) + SNAKE_LENGTH + 1
    duration_s = round(max(12.0, min(32.0, motion_steps * 0.065)), 2)

    css_rules: list[str] = [
        ".c{rx:2.5px;ry:2.5px;width:12px;height:12px;stroke:" + theme["stroke"] + ";stroke-width:1px}",
    ]

    # Animate eaten cells back to empty, then restore cleanly during 96%..100%.
    total_motion_idx = motion_steps - 1
    active_pct = 95.0

    cell_elements: list[str] = []
    for col in range(cols):
        for row in range(rows):
            cell = cells.get((col, row))
            if cell is None:
                continue
            x, y = cell_xy(col, row)
            base_color = theme["levels"][cell.level]
            title_text = escape(f"{cell.date}: {cell.count} contribution(s)")

            if cell.level > 0 and (col, row) in eat_step:
                t_eat = eat_step[(col, row)] + 1
                p_eat = max(0.10, (t_eat / total_motion_idx) * active_pct)
                p_before = max(0.01, p_eat - 0.05)
                anim_name = f"c_{col}_{row}"
                eaten_color = theme["empty_eaten"]
                css_rules.append(
                    f".{anim_name}{{animation:{anim_name} {duration_s}s linear infinite}}"
                    f"@keyframes {anim_name}{{"
                    f"0%,{p_before:.2f}%{{fill:{base_color}}}"
                    f"{p_eat:.2f}%,96%{{fill:{eaten_color}}}"
                    f"99%,100%{{fill:{base_color}}}"
                    f"}}"
                )
                cls = f"c {anim_name}"
            else:
                cls = "c"

            cell_elements.append(
                f'<rect class="{cls}" x="{x}" y="{y}" fill="{base_color}">'
                f"<title>{title_text}</title></rect>"
            )

    # Snake segments (k=0 is head, k=1..SNAKE_LENGTH-1 are body/tail).
    snake_elements: list[str] = []
    for k in range(SNAKE_LENGTH):
        offset = SNAKE_LENGTH - 1 - k
        seg_path = full_path[offset : offset + motion_steps]
        keyframes = compress_segment_keyframes(seg_path, active_pct=active_pct)

        if k == 0:
            seg_size = 12
            seg_color = theme["snake_head"]
            seg_rx = 3.5
            pad = 0.0
        else:
            shrink = min(k, 4) * 1.2
            seg_size = round(12 - shrink, 2)
            seg_color = theme["snake_body"][min(k - 1, len(theme["snake_body"]) - 1)]
            seg_rx = round(3.0 - k * 0.25, 2)
            pad = round((12 - seg_size) / 2.0, 2)

        kf_parts = []
        last_idx = len(keyframes) - 1
        for kf_idx, (pct, cx, cy) in enumerate(keyframes):
            px, py = cell_xy(cx, cy)
            tx = f"transform:translate({px + pad:g}px,{py + pad:g}px)"
            if kf_idx == 0 or kf_idx == last_idx:
                kf_parts.append(f"{pct:.2f}%{{{tx};opacity:1}}")
            else:
                kf_parts.append(f"{pct:.2f}%{{{tx}}}")

        last_px, last_py = cell_xy(keyframes[-1][1], keyframes[-1][2])
        kf_parts.append(
            f"95.50%,100%{{transform:translate({last_px + pad:g}px,{last_py + pad:g}px);opacity:0}}"
        )

        anim_name = f"s{k}"
        css_rules.append(
            f".{anim_name}{{animation:{anim_name} {duration_s}s linear infinite;will-change:transform,opacity}}"
            f"@keyframes {anim_name}{{{''.join(kf_parts)}}}"
        )
        snake_elements.append(
            f'<rect class="{anim_name}" width="{seg_size:g}" height="{seg_size:g}" '
            f'rx="{seg_rx:g}" ry="{seg_rx:g}" fill="{seg_color}"/>'
        )

    clip_w = cols * CELL_STEP - CELL_GAP + 4
    clip_h = rows * CELL_STEP - CELL_GAP + 4
    clip_x = MARGIN - 2
    clip_y = MARGIN - 2

    style_block = "".join(css_rules)
    desc = escape(
        f"Animated GitHub contribution snake for {username} "
        f"({total_contributions} contributions in the displayed calendar)."
    )

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="{desc}">\n'
        f"<title>{desc}</title>\n"
        f"<defs>\n"
        f'  <clipPath id="grid-clip"><rect x="{clip_x}" y="{clip_y}" width="{clip_w}" height="{clip_h}" rx="4"/></clipPath>\n'
        f"</defs>\n"
        f"<style>{style_block}</style>\n"
        f'<g clip-path="url(#grid-clip)">\n'
        f"  {''.join(cell_elements)}\n"
        f"  {''.join(reversed(snake_elements))}\n"
        f"</g>\n"
        f"</svg>\n"
    )

    # Sanity-parse generated XML before returning.
    ET.fromstring(svg)
    return svg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate light and dark GitHub contribution snake SVGs."
    )
    parser.add_argument(
        "--username",
        default=os.environ.get("GITHUB_USER") or os.environ.get("GITHUB_REPOSITORY_OWNER"),
        required=False,
        help="GitHub username whose contribution calendar to fetch.",
    )
    parser.add_argument(
        "--output-dir",
        default="dist",
        help="Directory where generated SVG files will be written.",
    )
    parser.add_argument(
        "--calendar-json",
        default="",
        help="Optional path to an already-fetched GitHub GraphQL contributionCalendar JSON file (for offline testing).",
    )
    args = parser.parse_args(argv)

    if args.calendar_json:
        with open(args.calendar_json, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        calendar = raw.get("contributionCalendar", raw)
        username = args.username or "test-user"
    else:
        if not args.username:
            print("Error: --username (or GITHUB_USER / GITHUB_REPOSITORY_OWNER) is required.", file=sys.stderr)
            return 1
        username = args.username
        token = os.environ.get("GITHUB_TOKEN", "")
        calendar = fetch_contribution_calendar(username, token)

    cols, rows, cells = build_grid(calendar)
    total_contributions = int(calendar.get("totalContributions", 0))
    grid_path, eat_step = compute_snake_path(cols, rows, cells)

    os.makedirs(args.output_dir, exist_ok=True)
    outputs = {
        "light": os.path.join(args.output_dir, "github-contribution-grid-snake.svg"),
        "dark": os.path.join(args.output_dir, "github-contribution-grid-snake-dark.svg"),
    }

    for theme_name, out_path in outputs.items():
        svg_content = render_svg(
            username=username,
            total_contributions=total_contributions,
            cols=cols,
            rows=rows,
            cells=cells,
            grid_path=grid_path,
            eat_step=eat_step,
            theme_name=theme_name,
        )
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(svg_content)
        print(f"Generated {out_path} ({len(svg_content)} bytes)")

    print(
        f"Completed snake generation for '{username}': "
        f"{cols}x{rows} grid, {total_contributions} contributions, "
        f"{len(eat_step)} active cells eaten in {len(grid_path)} grid steps."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
