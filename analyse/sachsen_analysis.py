# =============================================================================
# Ausschreibungen Monitor — Monitor public procurement portals for IT-related tenders.
# Copyright attribution and application license have not been specified.
# Built with dbv-specs-ops · https://github.com/davidbuenov/dbv-specs-ops
# =============================================================================
"""Search Sachsen's public tender listings. @spec REQ-18"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Iterable, cast
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

from analyse.nrw_analysis import THEMES as NRW_THEMES
from analyse.terminal import (
    COLOR_RESET,
    KEYWORD_COLOR,
    THEME_COLOR,
    print_unique_results,
)

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # Allows parsing and CSV tests without Playwright installed.
    sync_playwright = None


SACHSEN_BASE_URL = "https://www.evergabe.sachsen.de/NetServer/"
SACHSEN_SEARCH_URL = (
    f"{SACHSEN_BASE_URL}PublicationSearchControllerServlet"
)
SACHSEN_SEEN_FILE = "output/seen_sachsen.json"
DEFAULT_PUBLISHED_SINCE = date(2026, 11, 20)
PORTAL_TIMEZONE = ZoneInfo("Europe/Berlin")


@dataclass(frozen=True, slots=True)
class SachsenProject:
    published: str
    deadline: str
    title: str
    publication_type: str
    legal_framework: str
    publisher: str
    keyword: str
    url: str
    theme: str = ""


@dataclass(frozen=True, slots=True)
class SachsenTheme:
    name: str
    keywords: tuple[str, ...]


THEMES = tuple(
    SachsenTheme(theme.name, theme.keywords) for theme in NRW_THEMES
)


def project_identity(project: SachsenProject) -> str:
    """Return the public detail URL used as Sachsen's history identity. @spec REQ-18"""
    identity = project.url or "\x1f".join(
        (project.title, project.published, project.publisher)
    )
    return identity


def _merge_metadata(*values: str) -> str:
    """Join unique theme or keyword values in their existing search order."""
    merged: list[str] = []
    for value in values:
        for item in value.split("; "):
            normalized = item.strip()
            if normalized and normalized not in merged:
                merged.append(normalized)
    return "; ".join(merged)


def merge_project(
    projects: dict[str, SachsenProject], project: SachsenProject
) -> None:
    """Merge matching listing metadata by public detail URL. @spec REQ-18"""
    key = project_identity(project)
    existing = projects.get(key)
    if existing is None:
        projects[key] = replace(
            project,
            keyword=_merge_metadata(project.keyword),
            theme=_merge_metadata(project.theme),
        )
    else:
        projects[key] = replace(
            existing,
            keyword=_merge_metadata(existing.keyword, project.keyword),
            theme=_merge_metadata(existing.theme, project.theme),
        )


def _date_filter_value(published_since: date) -> int:
    """Convert the inclusive start date to Sachsen's local-time epoch value."""
    local_start = datetime.combine(
        published_since,
        time.min,
        tzinfo=PORTAL_TIMEZONE,
    )
    timestamp = int(local_start.timestamp() * 1000)
    return timestamp


def _search_url(
    keyword: str,
    published_since: date = DEFAULT_PUBLISHED_SINCE,
    start: int = 0,
) -> str:
    """Build the active-tender query with the requested inclusive date cutoff."""
    query = urlencode(
        {
            "function": "Search",
            "Searchkey": keyword,
            "Category": "InvitationToTender",
            "TenderLaw": "All",
            "TenderKind": "All",
            "StartDate": str(_date_filter_value(published_since)),
            "date": published_since.strftime("%d.%m.%Y"),
            "Start": str(start),
        }
    )
    search_url = f"{SACHSEN_SEARCH_URL}?{query}"
    return search_url


def _detail_url(oid: str) -> str:
    """Build the public detail URL returned by Sachsen's row redirect."""
    encoded_oid = quote(oid, safe="")
    path = (
        "PublicationControllerServlet?function=Detail&TOID="
        f"{encoded_oid}&Category=InvitationToTender"
    )
    detail_url = urljoin(SACHSEN_BASE_URL, path)
    return detail_url


def parse_project_row(
    cells: Iterable[str],
    oid: str | None,
    keyword: str,
    theme: str = "",
) -> SachsenProject | None:
    """Parse one active Sachsen listing row into a project record. @spec REQ-18"""
    values = [cell.strip() for cell in cells]
    project: SachsenProject | None = None
    if len(values) >= 6 and values[1]:
        if not oid or not oid.strip():
            raise ValueError(
                f"Sachsen listing row {values[1]!r} has no public detail OID."
            )
        project = SachsenProject(
            published=values[0],
            title=values[1],
            publisher=values[2],
            publication_type=values[3],
            legal_framework=values[4],
            deadline=values[5],
            keyword=keyword,
            url=_detail_url(oid.strip()),
            theme=theme,
        )
    return project


def _extract_page_projects(
    page: Any, keyword: str, theme: str = ""
) -> list[SachsenProject]:
    """Read visible active-tender rows from the main results table. @spec REQ-18"""
    rows = page.locator(
        'table.tableHorizontalHeader '
        'tr.publicationDetail[data-category="InvitationToTender"]'
    ).evaluate_all(
        """items => items.map(row => ({
            oid: row.getAttribute('data-oid'),
            cells: Array.from(row.querySelectorAll('td'))
                .map(cell => cell.innerText.trim())
        }))"""
    )
    if not isinstance(rows, list):
        raise ValueError("Sachsen result table did not return a row list.")

    projects: list[SachsenProject] = []
    for row_number, raw_row in enumerate(rows, start=1):
        if not isinstance(raw_row, dict):
            raise ValueError(
                f"Sachsen result row {row_number} has an invalid structure."
            )
        row = cast(dict[str, object], raw_row)
        raw_cells = row.get("cells")
        if not isinstance(raw_cells, list) or any(
            not isinstance(cell, str) for cell in raw_cells
        ):
            raise ValueError(
                f"Sachsen result row {row_number} has invalid cells."
            )
        oid = row.get("oid")
        if oid is not None and not isinstance(oid, str):
            raise ValueError(
                f"Sachsen result row {row_number} has an invalid detail OID."
            )
        project = parse_project_row(
            cast(list[str], raw_cells),
            cast(str | None, oid),
            keyword,
            theme,
        )
        if project is not None:
            projects.append(project)
    return projects


def _next_page_start(page: Any, current_start: int) -> int | None:
    """Find the smallest later Sachsen pagination offset, if one is available."""
    hrefs = page.locator("ul.pagination a[href]").evaluate_all(
        "links => links.map(link => link.getAttribute('href'))"
    )
    if not isinstance(hrefs, list) or any(
        href is not None and not isinstance(href, str) for href in hrefs
    ):
        raise ValueError("Sachsen pagination returned invalid links.")

    next_starts: list[int] = []
    for href in cast(list[str | None], hrefs):
        if href is None:
            continue
        start_values = parse_qs(urlsplit(href).query).get("Start", [])
        if not start_values:
            continue
        try:
            next_start = int(start_values[0])
        except ValueError as error:
            raise ValueError(
                f"Cannot read Sachsen pagination offset from {href!r}."
            ) from error
        if next_start > current_start:
            next_starts.append(next_start)
    result = min(next_starts) if next_starts else None
    return result


def _is_within_date_window(project: SachsenProject, since: date) -> bool:
    """Check the inclusive publication cutoff and reject malformed dates."""
    try:
        published = datetime.strptime(project.published, "%d.%m.%Y").date()
    except ValueError as error:
        raise ValueError(
            f"Cannot parse Sachsen publication date {project.published!r} "
            f"for project {project.title!r}; expected DD.MM.YYYY."
        ) from error
    is_within = published >= since
    return is_within


def search_sachsen_projects(
    themes: Iterable[SachsenTheme] = THEMES,
    headless: bool = True,
    published_since: date = DEFAULT_PUBLISHED_SINCE,
) -> list[SachsenProject]:
    """Search active Sachsen tenders, filter dates, and merge keyword matches. @spec REQ-18"""
    if sync_playwright is None:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install playwright && "
            "python -m playwright install"
        )

    theme_list = [theme for theme in themes if theme.keywords]
    if not theme_list:
        return []

    unique: dict[str, SachsenProject] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        try:
            page = browser.new_page()
            print(
                "Including Sachsen tenders published on or after "
                f"{published_since:%d.%m.%Y}."
            )
            for theme in theme_list:
                print(
                    f"{THEME_COLOR}Monitoring Sachsen theme: "
                    f"{theme.name}{COLOR_RESET}"
                )
                for keyword in theme.keywords:
                    print(
                        f"{KEYWORD_COLOR}Monitoring Sachsen keyword: "
                        f"{keyword}{COLOR_RESET}"
                    )
                    current_start = 0
                    visited_starts: set[int] = set()
                    while current_start not in visited_starts:
                        visited_starts.add(current_start)
                        page.goto(
                            _search_url(keyword, published_since, current_start),
                            wait_until="domcontentloaded",
                        )
                        for project in _extract_page_projects(
                            page, keyword, theme.name
                        ):
                            if _is_within_date_window(project, published_since):
                                merge_project(unique, project)

                        next_start = _next_page_start(page, current_start)
                        if next_start is None:
                            break
                        current_start = next_start
                    else:
                        raise ValueError(
                            "Sachsen pagination repeated offset "
                            f"{current_start} for keyword {keyword!r}."
                        )
                print()
        finally:
            browser.close()

    projects = list(unique.values())
    return projects


def load_seen_projects(seen_file: str | Path) -> list[SachsenProject]:
    """Load Sachsen's independent project history. @spec REQ-08, REQ-18"""
    path = Path(seen_file)
    projects: list[SachsenProject] = []
    if path.exists():
        content = path.read_text(encoding="utf-8")
        if content.strip():
            payload: Any = json.loads(content)
            if not isinstance(payload, list):
                raise ValueError(f"Expected a JSON list in {path}")
            for raw_item in cast(list[object], payload):
                if not isinstance(raw_item, dict):
                    raise ValueError(f"Expected project objects in {path}")
                item = cast(dict[str, Any], raw_item)
                projects.append(
                    SachsenProject(
                        published=str(item.get("published", "")),
                        deadline=str(item.get("deadline", "")),
                        title=str(item.get("title", "")),
                        publication_type=str(
                            item.get("publication_type", "")
                        ),
                        legal_framework=str(item.get("legal_framework", "")),
                        publisher=str(item.get("publisher", "")),
                        keyword=str(item.get("keyword", "")),
                        url=str(item.get("url", "")),
                        theme=str(item.get("theme", "")),
                    )
                )
    return projects


def backup_existing_file(file_path: str | Path) -> None:
    """Copy an existing export or history to its `.bk` path."""
    path = Path(file_path)
    if path.exists():
        shutil.copy2(path, Path(f"{path}.bk"))


def save_seen_projects(
    projects: Iterable[SachsenProject], seen_file: str | Path
) -> None:
    """Persist merged Sachsen history and back up changed JSON. @spec REQ-08, REQ-18"""
    path = Path(seen_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    unique: dict[str, SachsenProject] = {}
    for project in projects:
        merge_project(unique, project)

    content = json.dumps(
        [asdict(project) for project in unique.values()],
        indent=2,
        ensure_ascii=False,
    )
    if path.exists():
        previous_content = path.read_text(encoding="utf-8")
        if previous_content != content:
            backup_existing_file(path)
            path.write_text(content, encoding="utf-8")
    else:
        path.write_text(content, encoding="utf-8")


def save_projects_csv(
    projects: Iterable[SachsenProject], output_file: str | Path
) -> None:
    """Export the accumulated Sachsen history and back up an existing CSV."""
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    backup_existing_file(output_path)
    with output_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "published",
                "deadline",
                "title",
                "publication_type",
                "legal_framework",
                "publisher",
                "theme",
                "keyword",
                "url",
            ]
        )
        for project in projects:
            writer.writerow(
                [
                    project.published,
                    project.deadline,
                    project.title,
                    project.publication_type,
                    project.legal_framework,
                    project.publisher,
                    project.theme,
                    project.keyword,
                    project.url,
                ]
            )


def main() -> None:
    """Run Sachsen search and print only unique new tenders. @spec REQ-18"""
    parser = argparse.ArgumentParser(
        description="Search Sachsen's public platform for active IT tenders."
    )
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--seen-file", default=SACHSEN_SEEN_FILE)
    parser.add_argument("--csv-file")
    parser.add_argument(
        "--published-since",
        type=date.fromisoformat,
        default=DEFAULT_PUBLISHED_SINCE,
        help="Inclusive publication cutoff as YYYY-MM-DD "
        "(default: 2026-11-20).",
    )
    args = parser.parse_args()

    seen_projects = load_seen_projects(args.seen_file)
    found_projects = search_sachsen_projects(
        headless=not args.headed,
        published_since=args.published_since,
    )
    seen_keys = {project_identity(project) for project in seen_projects}
    unique_found: dict[str, SachsenProject] = {}
    for project in found_projects:
        merge_project(unique_found, project)

    new_projects = [
        project
        for key, project in unique_found.items()
        if key not in seen_keys
    ]
    print_unique_results("Sachsen", new_projects)

    saved: dict[str, SachsenProject] = {}
    for project in [*seen_projects, *unique_found.values()]:
        merge_project(saved, project)
    save_seen_projects(saved.values(), args.seen_file)

    if args.csv_file:
        save_projects_csv(saved.values(), args.csv_file)

    print(
        f"History contains {len(saved)} project(s) total; "
        f"{len(new_projects)} new project(s) this run."
    )


if __name__ == "__main__":
    main()
