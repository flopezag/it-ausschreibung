# =============================================================================
# Ausschreibungen Monitor — Monitor public procurement portals for IT-related tenders.
# Copyright attribution and application license have not been specified.
# Built with dbv-specs-ops · https://github.com/davidbuenov/dbv-specs-ops
# =============================================================================
"""Search NRW Vergabemarktplatz tenders. @spec REQ-08, REQ-15"""

from __future__ import annotations

import argparse
import base64
import calendar
import csv
import json
import re
import shutil
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Sequence, cast
from urllib.parse import urljoin

from analyse.terminal import print_unique_results

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # Allows parsing and CSV tests without Playwright installed.
    sync_playwright = None

from analyse.niedersachsen_analysis import THEMES as NIEDERSACHSEN_THEMES


NRW_SEARCH_URL = (
    "https://www.evergabe.nrw.de/VMPCenter/common/project/search.do"
    "?method=showExtendedSearch&fromExternal=true"
)
NRW_BASE_URL = "https://www.evergabe.nrw.de"
SEARCH_LOOKBACK_MONTHS = 2
THEME_COLOR = "\033[96m"
KEYWORD_COLOR = "\033[93m"
COLOR_RESET = "\033[0m"
CONTRACTING_RULES = ("VOL", "VOB", "VSVGV", "SEKTVO", "OTHER")
PUBLICATION_TYPES = (
    "Beabsichtigte Ausschreibung",
    "Vergebener Auftrag",
    "Ausschreibung",
    "TNW",
)


@dataclass(frozen=True, slots=True)
class NRWProject:
    published: str
    deadline: str
    title: str
    publication_type: str
    contracting_rule: str
    publisher: str
    keyword: str
    url: str
    theme: str = ""


@dataclass(frozen=True, slots=True)
class NRWTheme:
    name: str
    keywords: tuple[str, ...]


THEMES = tuple(
    NRWTheme(theme.name, theme.keywords) for theme in NIEDERSACHSEN_THEMES
)


def project_identity(project: NRWProject) -> str:
    return project.url or "\x1f".join(
        (project.title, project.published, project.publisher)
    )


def _merge_metadata(*values: str) -> str:
    merged: list[str] = []
    for value in values:
        for item in value.split("; "):
            item = item.strip()
            if item and item not in merged:
                merged.append(item)
    result = "; ".join(merged)
    return result


def merge_project(projects: dict[str, NRWProject], project: NRWProject) -> None:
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


def _split_publication_type(value: str) -> tuple[str, str]:
    text = " ".join(value.split())
    contracting_rule = ""
    publication_type = text
    for known_type in PUBLICATION_TYPES:
        if text == known_type:
            publication_type = known_type
            break
        if text.endswith(f" {known_type}"):
            contracting_rule = text[: -len(known_type)].strip()
            publication_type = known_type
            break
    result = (contracting_rule, publication_type)
    return result


def parse_project_row(
    cells: Sequence[str],
    keyword: str,
    href: str | None = None,
    theme: str = "",
) -> NRWProject | None:
    """Convert one NRW result row into a project. @spec REQ-15"""
    if len(cells) < 5 or not cells[2].strip():
        return None
    if not href:
        raise ValueError(
            f"NRW announcement {cells[2].strip()!r} has no detail URL."
        )

    contracting_rule, publication_type = _split_publication_type(cells[3])
    project = NRWProject(
        published=cells[0].strip(),
        deadline=cells[1].strip(),
        title=cells[2].strip(),
        publication_type=publication_type,
        contracting_rule=contracting_rule,
        publisher=cells[4].strip(),
        keyword=keyword,
        url=urljoin(NRW_BASE_URL, href),
        theme=theme,
    )
    return project


def _extract_page_projects(
    page: Any, keyword: str, theme: str = ""
) -> list[NRWProject]:
    rows = page.locator("#resultContent table tbody tr").evaluate_all(
        """rows => rows.map(row => {
            const cells = Array.from(
                row.querySelectorAll("td"),
                cell => cell.innerText
            );
            const link = row.querySelector(
                'a[href*="projectForwarding.do"]'
            );
            return {
                cells,
                href: link ? link.getAttribute("href") : null
            };
        })"""
    )
    if not isinstance(rows, list):
        raise ValueError("NRW result table did not return a row list.")

    projects: list[NRWProject] = []
    for row_number, raw_row in enumerate(rows, start=1):
        if not isinstance(raw_row, dict):
            raise ValueError(
                f"NRW result table row {row_number} has an invalid structure."
            )
        raw_cells = raw_row.get("cells")
        raw_href = raw_row.get("href")
        if not isinstance(raw_cells, list) or any(
            not isinstance(cell, str) for cell in raw_cells
        ):
            raise ValueError(
                f"NRW result table row {row_number} has invalid cells."
            )
        if raw_href is not None and not isinstance(raw_href, str):
            raise ValueError(
                f"NRW result table row {row_number} has an invalid detail URL."
            )
        cells = cast(list[str], raw_cells)
        href = cast(str | None, raw_href)
        project = parse_project_row(cells, keyword, href, theme)
        if project is not None:
            projects.append(project)
    return projects


def _search_url(keyword: str) -> str:
    payload: dict[str, Any] = {
        "cpvCodes": [],
        "contractingRules": list(CONTRACTING_RULES),
        "publicationTypes": ["Tender"],
        "location": {},
        "pageNumber": "1",
        "searchText": keyword,
        "sort": {
            "order": [
                {
                    "property": "PROJECT_PUBLICATION_DATE_LNG",
                    "direction": "DESC",
                }
            ]
        },
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
    ).decode("ascii").rstrip("=")
    search_url = f"{NRW_SEARCH_URL}#{encoded}"
    return search_url


def _wait_for_results(page: Any) -> None:
    page.wait_for_function(
        "(() => { const heading = document.querySelector("
        "'#resultContent h2'); return heading && "
        "/Ihre Suche lieferte\\s+\\d+ Treffer/.test(heading.textContent); })()",
        timeout=60000,
    )


def _page_numbers(page: Any) -> tuple[int, int]:
    text = page.locator("#resultContent .browsePagesText").inner_text()
    match = re.search(r"Seite:\s*(\d+)\s+von\s+(\d+)", text)
    if match is None:
        raise ValueError(f"Cannot read NRW result pagination text: {text!r}")
    current_page, total_pages = (int(value) for value in match.groups())
    return current_page, total_pages


def _subtract_months(day: date, months: int) -> date:
    month_index = day.year * 12 + day.month - 1 - months
    year, month_index = divmod(month_index, 12)
    month = month_index + 1
    result = date(year, month, min(day.day, calendar.monthrange(year, month)[1]))
    return result


def _is_within_date_window(project: NRWProject, since: date) -> bool:
    try:
        published = datetime.strptime(project.published, "%d.%m.%Y").date()
    except ValueError as error:
        raise ValueError(
            f"Cannot parse publication date {project.published!r} "
            f"for project {project.title!r}; expected DD.MM.YYYY."
        ) from error
    is_within = published >= since
    return is_within


def print_keyword_results(
    keyword: str,
    projects: Iterable[NRWProject],
    theme: str = "",
) -> None:
    results = list(projects)
    if not results:
        print(f"No new NRW tender found for theme {theme}, keyword: {keyword}.")
    else:
        print(f"New NRW tender found for theme {theme}, keyword: {keyword}")
        for project in results:
            print(
                f"- {project.title} | {project.published} | "
                f"{project.publication_type} | {project.publisher}"
            )
            print(f"  Description: {project.url}")
            print()


def search_nrw_projects(
    themes: Iterable[NRWTheme] = THEMES,
    headless: bool = True,
    seen_keys: set[str] | None = None,
    published_since: date | None = None,
) -> list[NRWProject]:
    """Search NRW and print unique new results after all keywords. @spec REQ-15, REQ-17"""
    if sync_playwright is None:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install playwright && "
            "python -m playwright install"
        )

    theme_list = [theme for theme in themes if theme.keywords]
    if not theme_list:
        return []

    previously_seen = seen_keys if seen_keys is not None else set[str]()
    date_cutoff = published_since or _subtract_months(
        date.today(), SEARCH_LOOKBACK_MONTHS
    )
    print(
        "Including NRW tenders published on or after "
        f"{date_cutoff:%d.%m.%Y}."
    )
    unique: dict[str, NRWProject] = {}
    new_unique: dict[str, NRWProject] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        try:
            context = browser.new_context()
            for theme in theme_list:
                print(
                    f"{THEME_COLOR}Monitoring NRW theme: "
                    f"{theme.name}{COLOR_RESET}"
                )
                for keyword in theme.keywords:
                    print(
                        f"{KEYWORD_COLOR}Monitoring NRW keyword: "
                        f"{keyword}{COLOR_RESET}"
                    )
                    page = context.new_page()
                    page.goto(
                        _search_url(keyword),
                        wait_until="commit",
                    )
                    _wait_for_results(page)
                    current_page, total_pages = _page_numbers(page)
                    if current_page != 1:
                        raise ValueError(
                            "NRW pagination did not start at page 1; "
                            f"portal reported {current_page}."
                        )

                    while current_page <= total_pages:
                        for project in _extract_page_projects(
                            page, keyword, theme.name
                        ):
                            if not _is_within_date_window(project, date_cutoff):
                                continue
                            key = project_identity(project)
                            if key not in previously_seen:
                                merge_project(new_unique, project)
                            merge_project(unique, project)

                        if current_page >= total_pages:
                            break

                        next_page = current_page + 1
                        next_link = page.locator("#nextPage")
                        if next_link.count() == 0:
                            raise ValueError(
                                "NRW pagination ended before page "
                                f"{total_pages}."
                            )
                        next_link.click()
                        page.wait_for_function(
                            "expected => document.querySelector("
                            "'#resultContent .browsePagesText')?.innerText"
                            ".includes(`Seite: ${expected} von`)",
                            arg=next_page,
                            timeout=60000,
                        )
                        current_page, actual_total = _page_numbers(page)
                        if current_page != next_page:
                            raise ValueError(
                                "NRW pagination did not advance to page "
                                f"{next_page}; portal reported {current_page}."
                            )
                        if actual_total != total_pages:
                            raise ValueError(
                                "NRW result page count changed while paging "
                                f"keyword {keyword!r}."
                            )

                    page.close()
                print()
        finally:
            browser.close()

    print_unique_results("NRW", new_unique.values())
    projects = list(unique.values())
    return projects


def load_seen_projects(seen_file: str | Path) -> list[NRWProject]:
    """Load this portal's independent JSON history. @spec REQ-08, REQ-15"""
    path = Path(seen_file)
    projects: list[NRWProject] = []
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
                    NRWProject(
                        published=str(item.get("published", "")),
                        deadline=str(item.get("deadline", "")),
                        title=str(item.get("title", "")),
                        publication_type=str(item.get("publication_type", "")),
                        contracting_rule=str(item.get("contracting_rule", "")),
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
    projects: Iterable[NRWProject], seen_file: str | Path
) -> None:
    """Persist this portal's independent JSON history. @spec REQ-08, REQ-15"""
    path = Path(seen_file)
    path.parent.mkdir(parents=True, exist_ok=True)

    unique: dict[str, NRWProject] = {}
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
    projects: Iterable[NRWProject], output_file: str | Path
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
                "publication_type",
                "contracting_rule",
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
                    project.contracting_rule,
                    project.publisher,
                    project.theme,
                    project.keyword,
                    project.url,
                ]
            )


def main() -> None:
    """Run NRW search with its own history and optional CSV. @spec REQ-15"""
    parser = argparse.ArgumentParser(
        description="Search the NRW Vergabemarktplatz for active tenders."
    )
    parser.add_argument(
        "--headed", action="store_true", help="Show the browser while searching."
    )
    parser.add_argument("--seen-file", default="output/seen_nrw.json")
    parser.add_argument(
        "--csv-file", help="Optionally export the saved announcement history as CSV."
    )
    args = parser.parse_args()

    seen_projects = load_seen_projects(args.seen_file)
    seen_keys = {project_identity(project) for project in seen_projects}
    found_projects = search_nrw_projects(
        headless=not args.headed,
        seen_keys=seen_keys,
    )

    saved: dict[str, NRWProject] = {}
    for project in [*seen_projects, *found_projects]:
        merge_project(saved, project)
    save_seen_projects(saved.values(), args.seen_file)

    if args.csv_file:
        save_projects_csv(saved.values(), args.csv_file)

    new_count = sum(
        project_identity(project) not in seen_keys for project in found_projects
    )
    project_label = "project" if len(saved) == 1 else "projects"
    new_project_label = "project" if new_count == 1 else "projects"
    print(
        f"History contains {len(saved)} {project_label} total; "
        f"{new_count} new {new_project_label} this run."
    )


if __name__ == "__main__":
    main()
