# =============================================================================
# Ausschreibungen Monitor — Monitor public procurement portals for IT-related tenders.
# Copyright attribution and application license have not been specified.
# Built with dbv-specs-ops · https://github.com/davidbuenov/dbv-specs-ops
# =============================================================================
"""Search RIB Tender publications and persist unique results. @spec REQ-19"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, cast
from urllib.parse import urljoin, urlsplit

from analyse.hessen_analysis import THEMES as HESSEN_THEMES
from analyse.hessen_analysis import HessenTheme
from analyse.terminal import (
    COLOR_RESET,
    KEYWORD_COLOR,
    THEME_COLOR,
    print_unique_results,
)

try:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright
except ImportError:  # Allows parsing and CSV tests without Playwright installed.
    sync_playwright = None
    PlaywrightTimeoutError = TimeoutError


RIB_BASE_URL = "https://www.myorder.rib.de"
RIB_PUBLICATIONS_URL = f"{RIB_BASE_URL}/public/publications"
RIB_SEEN_FILE = "output/seen_rib.json"
DEFAULT_PUBLISHED_SINCE = date(2026, 11, 20)
RESULT_CARD_SELECTOR = ".item"
RESULTS_PER_BATCH = 20
THEMES = HESSEN_THEMES
REGISTRIES = {
    "1": "Vergabeplattform Bayern",
    "2": "Vergabeplattform Berlin",
    "5": "Vergabeplattform Wuppertal",
    "4": "Vergabeplattform Stuttgart",
    "101": "Vergabeplattform Hannover",
    "7": "Vergabeplattform der GMSH",
    "3": "RIB eVergabe",
}
GERMAN_MONTHS = {
    "jan": "Jan",
    "januar": "January",
    "feb": "Feb",
    "februar": "February",
    "mär": "Mar",
    "maerz": "Mar",
    "märz": "March",
    "mrz": "Mar",
    "apr": "Apr",
    "april": "April",
    "mai": "May",
    "jun": "Jun",
    "juni": "June",
    "jul": "Jul",
    "juli": "July",
    "aug": "Aug",
    "august": "August",
    "sep": "Sep",
    "sept": "Sep",
    "september": "September",
    "okt": "Oct",
    "oktober": "October",
    "nov": "Nov",
    "november": "November",
    "dez": "Dec",
    "dezember": "December",
}
DETAIL_SECTION_LABELS = {
    "APPLICATION",
    "APPLICATION DEADLINE",
    "APPLICATION PERIOD",
    "AWARD PERIOD",
    "BIDDERS REQUESTS",
    "BRIEF DESCRIPTION",
    "CONTRACTING AUTHORITY",
    "DATES AND DEADLINES",
    "EXECUTION PLACE",
    "EXPIRATION TIME",
    "ISSUE DATE",
    "PERIOD",
    "REGULATION",
    "TENDER PROCEDURES",
}


@dataclass(frozen=True, slots=True)
class RIBProject:
    published: str
    deadline: str
    title: str
    publisher: str
    publication_type: str
    legal_framework: str
    location: str
    description: str
    keyword: str
    url: str
    theme: str = ""


def project_identity(project: RIBProject) -> str:
    """Return the public detail URL used as RIB history identity.

    The URL is the stable key shared by repeated keyword matches.
    @spec REQ-19
    """
    identity = project.url or "\x1f".join(
        (project.title, project.published, project.publisher)
    )
    return identity


def _merge_metadata(*values: str) -> str:
    """Combine theme or keyword values without changing their search order.

    Repeated matches are represented once in persisted and printed output.
    """
    merged: list[str] = []
    for value in values:
        for item in value.split("; "):
            normalized = item.strip()
            if normalized and normalized not in merged:
                merged.append(normalized)
    result = "; ".join(merged)
    return result


def merge_project(projects: dict[str, RIBProject], project: RIBProject) -> None:
    """Insert a RIB notice or merge attribution for its existing detail URL.

    Listing fields from the first match are retained while themes and keywords
    are accumulated from later matches.
    @spec REQ-19
    """
    key = project_identity(project)
    existing = projects.get(key)
    if existing is None:
        projects[key] = replace(
            project,
            keyword=_merge_metadata(project.keyword),
            theme=_merge_metadata(project.theme),
        )
    else:
        deadline = project.deadline.strip()
        if not deadline or deadline.upper() in DETAIL_SECTION_LABELS:
            deadline = existing.deadline
        projects[key] = replace(
            existing,
            published=project.published or existing.published,
            deadline=deadline,
            title=project.title or existing.title,
            publisher=project.publisher or existing.publisher,
            publication_type=project.publication_type or existing.publication_type,
            legal_framework=project.legal_framework or existing.legal_framework,
            location=project.location or existing.location,
            description=project.description or existing.description,
            url=project.url or existing.url,
            keyword=_merge_metadata(existing.keyword, project.keyword),
            theme=_merge_metadata(existing.theme, project.theme),
        )


def _parse_publication_date(value: str, title: str = "") -> date:
    """Parse RIB's localized listing date into a calendar date.

    Both numeric dates and German or English month names are accepted; unknown
    formats fail so a malformed date cannot bypass the configured cutoff.
    @spec REQ-19
    """
    normalized = " ".join(value.replace("\u00a0", " ").split()).strip(" ,")
    for german, english in sorted(
        GERMAN_MONTHS.items(), key=lambda entry: len(entry[0]), reverse=True
    ):
        normalized = re.sub(
            rf"\b{re.escape(german)}\.?\b",
            english,
            normalized,
            flags=re.IGNORECASE,
        )
    parsed: date | None = None
    for date_format in (
        "%d.%m.%Y",
        "%d.%m.%y",
        "%Y-%m-%d",
        "%d %b %Y",
        "%d %B %Y",
        "%d. %b %Y",
        "%d. %B %Y",
        "%b %d, %Y",
        "%B %d, %Y",
    ):
        try:
            parsed = datetime.strptime(normalized, date_format).date()
            break
        except ValueError:
            continue
    if parsed is None:
        raise ValueError(
            f"Cannot parse RIB publication date {value!r} for {title!r}."
        )
    return parsed


def _date_is_in_window(project: RIBProject, published_since: date) -> bool:
    """Check RIB's inclusive publication-date cutoff.

    Every result must have a parseable publication date before it is accepted.
    @spec REQ-19
    """
    published = _parse_publication_date(project.published, project.title)
    is_in_window = published >= published_since
    return is_in_window


def _detail_url(href: str | None, title: str) -> str:
    """Resolve and validate a public RIB detail URL.

    Only links to the public publication detail route are accepted.
    @spec REQ-19
    """
    url = ""
    if href:
        candidate = urljoin(RIB_BASE_URL, href)
        parts = urlsplit(candidate)
        if (
            parts.scheme in {"http", "https"}
            and parts.netloc.casefold() == urlsplit(RIB_BASE_URL).netloc.casefold()
            and re.fullmatch(r"/public/publications/\d+", parts.path)
        ):
            url = candidate
    if not url:
        raise ValueError(f"RIB announcement {title!r} has no public detail URL.")
    return url


def parse_project_card(
    card: dict[str, object], keyword: str, theme: str = ""
) -> RIBProject | None:
    """Convert one RIB result card into a typed project record.

    Blank cards are ignored; publication dates and detail links are validated.
    @spec REQ-19
    """
    raw_title = card.get("title", "")
    title = raw_title.strip() if isinstance(raw_title, str) else ""
    project: RIBProject | None = None
    if title:
        raw_date = card.get("published", "")
        raw_href = card.get("href")
        raw_values = {
            "deadline": card.get("deadline", ""),
            "publisher": card.get("publisher", ""),
            "publication_type": card.get("publication_type", ""),
            "legal_framework": card.get("legal_framework", ""),
            "location": card.get("location", ""),
            "description": card.get("description", ""),
        }
        if not isinstance(raw_date, str) or not raw_date.strip():
            raise ValueError(f"RIB announcement {title!r} has no publication date.")
        if raw_href is not None and not isinstance(raw_href, str):
            raise ValueError(f"RIB announcement {title!r} has an invalid detail URL.")
        if any(not isinstance(value, str) for value in raw_values.values()):
            raise ValueError(f"RIB announcement {title!r} has invalid listing fields.")
        published = _parse_publication_date(raw_date, title).strftime("%d.%m.%Y")
        project = RIBProject(
            published=published,
            deadline=cast(str, raw_values["deadline"]).strip(),
            title=title,
            publisher=cast(str, raw_values["publisher"]).strip(),
            publication_type=cast(
                str, raw_values["publication_type"]
            ).strip(),
            legal_framework=cast(str, raw_values["legal_framework"]).strip(),
            location=cast(str, raw_values["location"]).strip(),
            description=cast(str, raw_values["description"]).strip(),
            keyword=keyword,
            url=_detail_url(raw_href, title),
            theme=theme,
        )
    return project


def _extract_page_projects(
    page: Any, keyword: str, theme: str = ""
) -> list[RIBProject]:
    """Read the rendered RIB result cards into typed projects.

    The portal appends cards to the listing as the page is scrolled.
    @spec REQ-19
    """
    cards = page.locator(RESULT_CARD_SELECTOR).evaluate_all(
        """items => items.map(item => {
            const text = item.innerText || '';
            const info = item.querySelector('.item-left.info');
            const date = item.querySelector('.item-right .date')?.innerText || '';
            const month = item.querySelector('.item-right .month')?.innerText || '';
            const titleNode = item.querySelector(
                '.item-left.info h1, .item-left.info h2, .item-left.info h3, ' +
                '.item-left.info h4, .item-left.info .title, ' +
                '.item-left.info .tender-title, .item-left.info strong'
            );
            const lines = (info?.innerText || '').split(/\\n+/)
                .map(line => line.trim()).filter(Boolean);
            const title = titleNode?.innerText?.trim() || lines[0] || '';
            const infoLines = lines.filter(line => line !== title);
            const detailLink = Array.from(item.querySelectorAll('a[href]'))
                .find(link => /\\/public\\/publications\\/\\d+/.test(link.getAttribute('href') || ''));
            const textLines = text.split(/\\n+/).map(value => value.trim());
            const labeled = (labels) => {
                const index = textLines.findIndex(value => labels.test(value));
                if (index < 0) return '';
                const sameLine = textLines[index]
                    .replace(labels, '').replace(/^[\\s:–-]+/, '').trim();
                return sameLine || textLines.slice(index + 1).find(Boolean) || '';
            };
            const publisher = labeled(/contracting authority|authority|auftraggeber/i) ||
                item.querySelector('.authority, .client, .contracting-authority')?.innerText?.trim() ||
                infoLines[0] || '';
            return {
                title,
                href: detailLink?.getAttribute('href') || null,
                published: [date, month].filter(Boolean).join(' '),
                deadline: labeled(/expiration time|submission deadline|deadline|offer period end|angebotsfrist|teilnahmefrist/i),
                publisher,
                publication_type: labeled(/tender procedures?|procedure|vergabeverfahren/i),
                legal_framework: labeled(/regulation|rechtsgrundlage/i),
                location: labeled(/execution place|place of execution|place of performance|ausführungsort|erfüllungsort/i),
                description: item.querySelector('.description, .item-description, .short-description')?.innerText?.trim() ||
                    labeled(/brief description|description|kurzbeschreibung/i)
            };
        })"""
    )
    if not isinstance(cards, list):
        raise ValueError("RIB result listing did not return a card list.")

    projects: list[RIBProject] = []
    for card_number, raw_card in enumerate(cast(list[object], cards), start=1):
        if not isinstance(raw_card, dict):
            raise ValueError(f"RIB result card {card_number} has invalid structure.")
        card = cast(dict[str, object], raw_card)
        project = parse_project_card(card, keyword, theme)
        if project is not None:
            projects.append(project)
    return projects


def _page_hit_count(page: Any) -> int:
    """Read the portal's total keyword-result count.

    The total is used to distinguish a complete listing from a failed scroll.
    @spec REQ-19
    """
    text = " ".join(page.locator("body").inner_text().replace("\u00a0", " ").split())
    match = re.search(r"\bhit:\s*([\d., ]+)", text, flags=re.IGNORECASE)
    if match is None:
        raise ValueError(f"Cannot read RIB result count from page text {text[:300]!r}.")
    count_text = re.sub(r"[.,\s]", "", match.group(1))
    count = int(count_text)
    return count


def _has_descending_publication_sort(page: Any) -> bool:
    """Check that the result page confirms publication-date descending sort.

    Failures are explicit because date-based early stopping depends on this order.
    @spec REQ-19
    """
    text = " ".join(page.locator("body").inner_text().replace("\u00a0", " ").split())
    is_descending = bool(
        re.search(r"Sorting:\s*Publikationsdatum\s+descending", text, re.IGNORECASE)
    )
    return is_descending


def _configure_page(page: Any) -> None:
    """Enable and verify the seven screenshot-selected RIB registries.

    The portal's default descending sort, blank location, 30 km radius, and
    further-option defaults are preserved; award search is not selected.
    @spec REQ-19
    """
    for registry_id, expected_label in REGISTRIES.items():
        selector = f'input[type="checkbox"][id="{registry_id}"]'
        locator = page.locator(selector)
        result = locator.evaluate(
            """(input, configuration) => {
                const expectedLabel = configuration.expectedLabel;
                const allLabels = configuration.allLabels;
                const label = document.querySelector(
                    `label[for="${input.id}"]`
                );
                let context = label?.innerText || '';
                let ancestor = input.parentElement;
                for (let depth = 0; !context.includes(expectedLabel) && ancestor && depth < 8; depth += 1) {
                    const candidate = ancestor.innerText || '';
                    const matchingLabels = allLabels.filter(name => candidate.includes(name));
                    if (matchingLabels.length === 1 && matchingLabels[0] === expectedLabel) {
                        context = candidate;
                    }
                    ancestor = ancestor.parentElement;
                }
                if (!context.includes(expectedLabel) ||
                    allLabels.some(name => name !== expectedLabel && context.includes(name))) {
                    throw new Error(`Registry ${input.id} is not labeled ${expectedLabel}`);
                }
                if (!input.checked) {
                    input.click();
                }
                const hidden = document.getElementById(`platformArray-${input.id}`);
                return {
                    checked: input.checked,
                    hiddenValue: hidden?.value || ''
                };
            }""",
            {
                "expectedLabel": expected_label,
                "allLabels": list(REGISTRIES.values()),
            },
        )
        if not isinstance(result, dict):
            raise ValueError(f"RIB registry {expected_label!r} returned invalid state.")
        state = cast(dict[str, object], result)
        if state.get("checked") is not True or state.get("hiddenValue") != "1":
            raise ValueError(f"Could not enable RIB registry {expected_label!r}.")

    location = page.locator('input[name="TenderSearchForm[location]"]').evaluate(
        "element => element.value"
    )
    radius = page.locator('input[name="TenderSearchForm[radius]"]').evaluate(
        "element => element.value"
    )
    if location not in ("", None):
        raise ValueError(f"RIB location filter must remain blank, got {location!r}.")
    if str(radius).strip() != "30":
        raise ValueError(f"RIB radius must remain 30 km, got {radius!r}.")
    if not _has_descending_publication_sort(page):
        raise ValueError("RIB sort is not publication date descending.")


def _submit_keyword(page: Any, keyword: str) -> None:
    """Submit one search term while retaining the configured registries.

    The public form performs a document navigation after its search field is
    submitted.
    @spec REQ-19
    """
    field = page.locator('input[name="TenderSearchForm[keyword]"]')
    with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
        field.fill(keyword)
        field.press("Enter")
    if not _has_descending_publication_sort(page):
        raise ValueError("RIB search did not retain publication-date descending sort.")


def _collect_keyword_projects(
    page: Any,
    keyword: str,
    theme: str,
    published_since: date,
) -> list[RIBProject]:
    """Collect a keyword's result cards through the cutoff or listing end.

    The search stops only when all results are loaded or the oldest loaded card
    is older than the cutoff in a descending-sorted listing.
    @spec REQ-19
    """
    total = _page_hit_count(page)
    unique: dict[str, RIBProject] = {}
    loaded_count = 0
    keep_loading = total > 0
    while keep_loading:
        projects = _extract_page_projects(page, keyword, theme)
        if len(projects) < loaded_count:
            raise ValueError("RIB result cards disappeared while scrolling.")
        publication_dates = [
            _parse_publication_date(project.published, project.title)
            for project in projects
        ]
        if any(
            newer < older
            for newer, older in zip(publication_dates, publication_dates[1:])
        ):
            raise ValueError(
                "RIB results are not sorted by publication date descending."
            )
        for project in projects:
            if _date_is_in_window(project, published_since):
                merge_project(unique, project)

        loaded_count = len(projects)
        oldest_date = publication_dates[-1] if publication_dates else None
        if loaded_count >= total or (
            oldest_date is not None and oldest_date < published_since
        ):
            keep_loading = False
        elif loaded_count == 0:
            raise ValueError(
                f"RIB reports {total} result(s) but rendered no cards for {keyword!r}."
            )
        else:
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            prior_count = loaded_count
            expected_count = min(prior_count + RESULTS_PER_BATCH, total)
            for _ in range(10):
                page.wait_for_timeout(500)
                current_count = page.locator(RESULT_CARD_SELECTOR).count()
                if current_count >= expected_count:
                    break
            else:
                raise RuntimeError(
                    f"RIB infinite scroll stopped at {loaded_count} of {total} "
                    f"results for {keyword!r} before reaching the date cutoff."
                )
    projects = list(unique.values())
    return projects


def _labeled_value(text: str, labels: tuple[str, ...]) -> str:
    """Find a labeled value in the text of a public RIB detail page.

    Values may follow a label on the same line or on the next non-empty line.
    """
    lines = [line.strip() for line in text.replace("\u00a0", " ").splitlines()]
    value = ""
    for index, line in enumerate(lines):
        for label in labels:
            match = re.match(
                rf"^{re.escape(label)}\s*:?\s*(.*)$",
                line,
                flags=re.IGNORECASE,
            )
            if match:
                value = match.group(1).strip()
                if not value:
                    for following in lines[index + 1 :]:
                        if following:
                            value = following
                            break
                if value.upper() in DETAIL_SECTION_LABELS:
                    value = ""
                break
        if value:
            break
    return value


def _enrich_project(page: Any, project: RIBProject) -> RIBProject:
    """Enrich a RIB result using its public detail page.

    Detail fields override card values only when the page exposes non-empty data.
    @spec REQ-19
    """
    listing_deadline = project.deadline
    if listing_deadline.strip().upper() in DETAIL_SECTION_LABELS:
        listing_deadline = ""
    detail_text = ""
    try:
        page.goto(project.url, wait_until="commit", timeout=10000)
        page.wait_for_function(
            "() => document.body?.innerText.includes('DATES AND DEADLINES')",
            timeout=10000,
        )
        detail_text = page.locator("body").inner_text()
    except PlaywrightTimeoutError as error:
        print(
            "Warning: RIB detail metadata timed out for "
            f"{project.url}; using listing fields. "
            f"{type(error).__name__}: {error}"
        )

    enriched = replace(
        project,
        publisher=_labeled_value(
            detail_text, ("Contracting authority", "Authority", "Auftraggeber")
        )
        or project.publisher,
        deadline=_labeled_value(
            detail_text,
            (
                "Application deadline",
                "Submission deadline",
                "Deadline",
                "Angebotsfrist",
                "Teilnahmefrist",
                "Expiration time",
            ),
        )
        or listing_deadline,
        location=_labeled_value(
            detail_text,
            ("Execution place", "Place of execution", "Ausführungsort"),
        )
        or project.location,
        publication_type=_labeled_value(
            detail_text,
            (
                "Tender procedures",
                "Tender procedure",
                "Procedure",
                "Vergabeverfahren",
            ),
        )
        or project.publication_type,
        legal_framework=_labeled_value(
            detail_text, ("Regulation", "Legal basis", "Rechtsgrundlage")
        )
        or project.legal_framework,
        description=_labeled_value(
            detail_text,
            ("Brief description", "Description", "Short description", "Kurzbeschreibung"),
        )
        or project.description,
    )
    return enriched


def search_rib_projects(
    themes: Iterable[HessenTheme] = THEMES,
    headless: bool = True,
    published_since: date = DEFAULT_PUBLISHED_SINCE,
) -> list[RIBProject]:
    """Search active RIB publications, filter by date, and merge keyword matches.

    All seven confirmed registries are enabled for every keyword, and only
    unique public detail URLs are returned.
    @spec REQ-19
    """
    if sync_playwright is None:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install playwright && "
            "python -m playwright install"
        )

    theme_list = [theme for theme in themes if theme.keywords]
    unique: dict[str, RIBProject] = {}
    if theme_list:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=headless)
            try:
                page = browser.new_page()
                page.goto(RIB_PUBLICATIONS_URL, wait_until="domcontentloaded")
                _configure_page(page)
                print(
                    "Including RIB tenders published on or after "
                    f"{published_since:%d.%m.%Y}."
                )
                for theme in theme_list:
                    print(
                        f"{THEME_COLOR}Monitoring RIB theme: "
                        f"{theme.name}{COLOR_RESET}"
                    )
                    for keyword in theme.keywords:
                        print(
                            f"{KEYWORD_COLOR}Monitoring RIB keyword: "
                            f"{keyword}{COLOR_RESET}"
                        )
                        _submit_keyword(page, keyword)
                        for project in _collect_keyword_projects(
                            page, keyword, theme.name, published_since
                        ):
                            merge_project(unique, project)
                    print()

                for key, project in list(unique.items()):
                    unique[key] = _enrich_project(page, project)
            finally:
                browser.close()

    projects = list(unique.values())
    return projects


def load_seen_projects(seen_file: str | Path) -> list[RIBProject]:
    """Load RIB's independent JSON history.

    Missing files produce an empty history; malformed JSON or records are
    surfaced rather than silently resetting the baseline.
    @spec REQ-08, REQ-19
    """
    path = Path(seen_file)
    projects: list[RIBProject] = []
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
                deadline = str(item.get("deadline", ""))
                if deadline.strip().upper() in DETAIL_SECTION_LABELS:
                    deadline = ""
                projects.append(
                    RIBProject(
                        published=str(item.get("published", "")),
                        deadline=deadline,
                        title=str(item.get("title", "")),
                        publisher=str(item.get("publisher", "")),
                        publication_type=str(
                            item.get("publication_type", "")
                        ),
                        legal_framework=str(item.get("legal_framework", "")),
                        location=str(item.get("location", "")),
                        description=str(item.get("description", "")),
                        keyword=str(item.get("keyword", "")),
                        url=str(item.get("url", "")),
                        theme=str(item.get("theme", "")),
                    )
                )
    return projects


def backup_existing_file(file_path: str | Path) -> None:
    """Copy an existing RIB history or CSV to its `.bk` backup.

    Missing files need no backup and are left unchanged.
    """
    path = Path(file_path)
    if path.exists():
        shutil.copy2(path, Path(f"{path}.bk"))


def save_seen_projects(
    projects: Iterable[RIBProject], seen_file: str | Path
) -> None:
    """Persist unique RIB history and back up changed JSON.

    The saved list merges matching detail URLs and preserves all attribution.
    @spec REQ-08, REQ-19
    """
    path = Path(seen_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    unique: dict[str, RIBProject] = {}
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
    projects: Iterable[RIBProject], output_file: str | Path
) -> None:
    """Export accumulated RIB history and back up any replaced CSV.

    The CSV uses the same unique project records as JSON history.
    """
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
                "publisher",
                "publication_type",
                "legal_framework",
                "location",
                "description",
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
                    project.publisher,
                    project.publication_type,
                    project.legal_framework,
                    project.location,
                    project.description,
                    project.theme,
                    project.keyword,
                    project.url,
                ]
            )


def main() -> None:
    """Run RIB search and print only unique new tenders.

    Persist the independent history and optionally export the accumulated list.
    @spec REQ-19
    """
    parser = argparse.ArgumentParser(
        description="Search RIB Tender publications for active IT tenders."
    )
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--seen-file", default=RIB_SEEN_FILE)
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
    found_projects = search_rib_projects(
        headless=not args.headed,
        published_since=args.published_since,
    )
    seen_keys = {project_identity(project) for project in seen_projects}
    unique_found: dict[str, RIBProject] = {}
    for project in found_projects:
        merge_project(unique_found, project)

    new_projects = [
        project
        for key, project in unique_found.items()
        if key not in seen_keys
    ]
    print_unique_results("RIB", new_projects)

    saved: dict[str, RIBProject] = {}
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
