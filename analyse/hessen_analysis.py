# =============================================================================
# Ausschreibungen Monitor — Monitor public procurement portals for IT-related tenders.
# Copyright attribution and application license have not been specified.
# Built with dbv-specs-ops · https://github.com/davidbuenov/dbv-specs-ops
# =============================================================================
"""Search Hessen's public tender listings. @spec REQ-16"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Iterable, cast
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from analyse.terminal import print_unique_results

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # Allows parsing and CSV tests without Playwright installed.
    sync_playwright = None

from analyse.nrw_analysis import THEMES as NRW_THEMES


HESSEN_BASE_URL = "https://vergabe.hessen.de/NetServer/"
HESSEN_SEARCH_URL = (
    f"{HESSEN_BASE_URL}PublicationSearchControllerServlet"
)
HESSEN_SEEN_FILE = "output/seen_hessen.json"
PAGE_SIZE = 25
THEME_COLOR = "\033[96m"
KEYWORD_COLOR = "\033[93m"
COLOR_RESET = "\033[0m"


@dataclass(frozen=True, slots=True)
class HessenProject:
    published: str
    deadline: str
    title: str
    tender_number: str
    publication_type: str
    publisher: str
    keyword: str
    url: str
    theme: str = ""


@dataclass(frozen=True, slots=True)
class HessenTheme:
    name: str
    keywords: tuple[str, ...]


THEMES = tuple(
    HessenTheme(theme.name, theme.keywords) for theme in NRW_THEMES
)


def project_identity(project: HessenProject) -> str:
    identity = project.url or "\x1f".join(
        (project.title, project.tender_number, project.publisher)
    )
    return identity


def _merge_metadata(*values: str) -> str:
    merged: list[str] = []
    for value in values:
        for item in value.split("; "):
            item = item.strip()
            if item and item not in merged:
                merged.append(item)
    result = "; ".join(merged)
    return result


def merge_project(
    projects: dict[str, HessenProject], project: HessenProject
) -> None:
    key = project_identity(project)
    existing = projects.get(key)
    if existing is None:
        projects[key] = replace(
            project,
            keyword=_merge_metadata(project.keyword),
            theme=_merge_metadata(project.theme),
        )
    else:
        merged_keyword = _merge_metadata(existing.keyword, project.keyword)
        merged_theme = _merge_metadata(existing.theme, project.theme)
        if merged_keyword != existing.keyword or merged_theme != existing.theme:
            projects[key] = replace(
                existing,
                keyword=merged_keyword,
                theme=merged_theme,
            )


def parse_search_result(
    title: str,
    tender_number: str,
    publication_type: str,
    publisher: str,
    deadline: str,
    href: str | None,
    keyword: str,
    theme: str = "",
) -> HessenProject | None:
    """Convert one Hessen result card into a project. @spec REQ-16"""
    project: HessenProject | None = None
    if title.strip():
        if not href:
            raise ValueError(
                f"Hessen announcement {title.strip()!r} has no detail URL."
            )
        project = HessenProject(
            published="",
            deadline=deadline.strip(),
            title=title.strip(),
            tender_number=tender_number.strip(),
            publication_type=publication_type.strip(),
            publisher=publisher.strip(),
            keyword=keyword,
            url=urljoin(HESSEN_BASE_URL, href),
            theme=theme,
        )
    return project


def _extract_page_projects(
    page: Any, keyword: str, theme: str = ""
) -> list[HessenProject]:
    rows = page.locator(
        'section[aria-label="Ergebnisliste"] '
        'div[role="listitem"][data-category="InvitationToTender"]'
    ).evaluate_all(
        """items => items.map(item => ({
            href: item.querySelector('a.clickable-list-item')?.getAttribute('href') || null,
            title: item.querySelector('.col-5 p strong')?.innerText || '',
            tenderNumber: Array.from(item.querySelectorAll('.col-5 p'))
                .map(p => p.innerText)
                .find(text => /\\(VG-[^)]+\\)/.test(text)) || '',
            publicationType: item.querySelector('.tenderType .col-12.col-lg-7 p')?.innerText || '',
            publisher: item.querySelector('.tenderAuthority')?.innerText || '',
            deadline: item.querySelector('.tenderDeadline')?.innerText || ''
        }))"""
    )
    if not isinstance(rows, list):
        raise ValueError("Hessen result list did not return a row list.")

    projects: list[HessenProject] = []
    for row_number, raw_row in enumerate(rows, start=1):
        if not isinstance(raw_row, dict):
            raise ValueError(
                f"Hessen result row {row_number} has an invalid structure."
            )
        item = cast(dict[str, object], raw_row)
        values = (
            item.get("title"),
            item.get("tenderNumber"),
            item.get("publicationType"),
            item.get("publisher"),
            item.get("deadline"),
        )
        if any(not isinstance(value, str) for value in values):
            raise ValueError(f"Hessen result row {row_number} has invalid fields.")
        href = item.get("href")
        if href is not None and not isinstance(href, str):
            raise ValueError(
                f"Hessen result row {row_number} has an invalid detail URL."
            )
        project = parse_search_result(
            cast(str, values[0]),
            cast(str, values[1]),
            cast(str, values[2]),
            cast(str, values[3]),
            cast(str, values[4]),
            cast(str | None, href),
            keyword,
            theme,
        )
        if project is not None:
            projects.append(project)
    return projects


def _search_url(keyword: str, start: int = 0) -> str:
    query = urlencode(
        {
            "function": "SearchPublications",
            "PublicationType": "",
            "Searchkey": keyword,
            "Category": "InvitationToTender",
            "thContext": "publications",
            "Order": "desc",
            "OrderBy": "Publishing",
            "Max": str(PAGE_SIZE),
            "Start": str(start),
        }
    )
    search_url = f"{HESSEN_SEARCH_URL}?{query}"
    return search_url


def _result_count(page: Any) -> int:
    heading = page.locator(".tableSwitch h2").inner_text()
    match = re.search(r"Insgesamt\s+([\d.]+)\s+Suchergebnis", heading)
    if match is None:
        raise ValueError(f"Cannot read Hessen result count: {heading!r}")
    count = int(match.group(1).replace(".", ""))
    return count


def _next_page_start(page: Any, current_start: int) -> int | None:
    hrefs = page.locator('nav[role="pagination"] a[href]').evaluate_all(
        "links => links.map(link => link.getAttribute('href'))"
    )
    if not isinstance(hrefs, list) or any(
        href is not None and not isinstance(href, str) for href in hrefs
    ):
        raise ValueError("Hessen pagination returned invalid links.")

    next_starts: list[int] = []
    for href in cast(list[str | None], hrefs):
        if href is None:
            continue
        start_values = parse_qs(urlsplit(href).query).get("Start", [])
        if not start_values:
            continue
        try:
            start = int(start_values[0])
        except ValueError as error:
            raise ValueError(
                f"Cannot read Hessen pagination offset from {href!r}."
            ) from error
        if start > current_start:
            next_starts.append(start)

    next_start = min(next_starts) if next_starts else None
    return next_start


def search_hessen_projects(
    themes: Iterable[HessenTheme] = THEMES,
    headless: bool = True,
) -> list[HessenProject]:
    """Search active Hessen tenders and merge keyword matches. @spec REQ-16, REQ-17"""
    if sync_playwright is None:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install playwright && "
            "python -m playwright install"
        )

    theme_list = [theme for theme in themes if theme.keywords]
    if not theme_list:
        return []

    unique: dict[str, HessenProject] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        try:
            page = browser.new_page()
            for theme in theme_list:
                print(
                    f"{THEME_COLOR}Monitoring Hessen theme: "
                    f"{theme.name}{COLOR_RESET}"
                )
                for keyword in theme.keywords:
                    print(
                        f"{KEYWORD_COLOR}Monitoring Hessen keyword: "
                        f"{keyword}{COLOR_RESET}"
                    )
                    current_start = 0
                    visited_starts: set[int] = set()
                    result_count: int | None = None
                    extracted_count = 0
                    while current_start not in visited_starts:
                        visited_starts.add(current_start)
                        page.goto(
                            _search_url(keyword, current_start),
                            wait_until="domcontentloaded",
                        )
                        if result_count is None:
                            result_count = _result_count(page)

                        page_projects = _extract_page_projects(
                            page, keyword, theme.name
                        )
                        extracted_count += len(page_projects)
                        for project in page_projects:
                            merge_project(unique, project)

                        next_start = _next_page_start(page, current_start)
                        if next_start is None:
                            if extracted_count < result_count:
                                raise ValueError(
                                    "Hessen pagination ended before all "
                                    f"{result_count} results were read for "
                                    f"keyword {keyword!r}."
                                )
                            break
                        current_start = next_start
                    else:
                        raise ValueError(
                            f"Hessen pagination repeated offset {current_start}."
                        )

                print()
        finally:
            browser.close()

    projects = list(unique.values())
    return projects


def load_seen_projects(seen_file: str | Path) -> list[HessenProject]:
    """Load this portal's independent JSON history. @spec REQ-08, REQ-16"""
    path = Path(seen_file)
    projects: list[HessenProject] = []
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
                    HessenProject(
                        published=str(item.get("published", "")),
                        deadline=str(item.get("deadline", "")),
                        title=str(item.get("title", "")),
                        tender_number=str(item.get("tender_number", "")),
                        publication_type=str(
                            item.get("publication_type", "")
                        ),
                        publisher=str(item.get("publisher", "")),
                        keyword=str(item.get("keyword", "")),
                        url=str(item.get("url", "")),
                        theme=str(item.get("theme", "")),
                    )
                )
    return projects


def backup_existing_file(file_path: str | Path) -> None:
    path = Path(file_path)
    if path.exists():
        shutil.copy2(path, Path(f"{path}.bk"))


def save_seen_projects(
    projects: Iterable[HessenProject], seen_file: str | Path
) -> None:
    """Persist this portal's independent JSON history. @spec REQ-08, REQ-16"""
    path = Path(seen_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    unique: dict[str, HessenProject] = {}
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
    projects: Iterable[HessenProject], output_file: str | Path
) -> None:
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
                "tender_number",
                "publication_type",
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
                    project.tender_number,
                    project.publication_type,
                    project.publisher,
                    project.theme,
                    project.keyword,
                    project.url,
                ]
            )


def main() -> None:
    """Run Hessen search with unique new results. @spec REQ-16, REQ-17"""
    parser = argparse.ArgumentParser(
        description="Search Hessen's Vergabeplattform for active tenders."
    )
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--seen-file", default=HESSEN_SEEN_FILE)
    parser.add_argument("--csv-file")
    args = parser.parse_args()

    seen_projects = load_seen_projects(args.seen_file)
    found_projects = search_hessen_projects(
        headless=not args.headed,
    )
    seen_keys = {project_identity(project) for project in seen_projects}
    unique_found: dict[str, HessenProject] = {}
    for project in found_projects:
        merge_project(unique_found, project)
    found_projects = list(unique_found.values())

    new_projects = {
        key: project
        for key, project in unique_found.items()
        if key not in seen_keys
    }
    print_unique_results("Hessen", new_projects.values())

    saved: dict[str, HessenProject] = {}
    for project in [*seen_projects, *found_projects]:
        merge_project(saved, project)
    save_seen_projects(saved.values(), args.seen_file)

    if args.csv_file:
        save_projects_csv(saved.values(), args.csv_file)

    new_count = sum(
        project_identity(project) not in seen_keys
        for project in found_projects
    )
    print(
        f"History contains {len(saved)} project(s) total; "
        f"{new_count} new project(s) this run."
    )


if __name__ == "__main__":
    main()
