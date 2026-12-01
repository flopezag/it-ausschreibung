# =============================================================================
# Ausschreibungen Monitor — Monitor public procurement portals for IT-related tenders.
# Copyright attribution and application license have not been specified.
# Built with dbv-specs-ops · https://github.com/davidbuenov/dbv-specs-ops
# =============================================================================

from __future__ import annotations

import csv
import os
import shutil
from contextlib import redirect_stdout
from dataclasses import dataclass, replace
from datetime import datetime
from io import StringIO
from pathlib import Path
from typing import Callable, Iterable, TypeVar
from urllib.parse import urlsplit, urlunsplit

from analyse import (
    brandenburg_analysis,
    berlin_analysis,
    bw_analysis,
    dtvp_analysis,
    esa_star_analysis,
    giz_analysis,
    hessen_analysis,
    niedersachsen_analysis,
    nrw_analysis,
    rib_analysis,
    sachsen_analysis,
)
from analyse.browser_search import search_tenders_by_keyword
from analyse.models import Tender
from analyse.storage import save_seen_urls
from analyse.terminal import print_unique_results


@dataclass(frozen=True)
class CombinedNotice:
    source: str
    published: str
    deadline: str
    title: str
    publication_type: str
    client: str
    theme: str
    keyword: str
    url: str


@dataclass(frozen=True)
class SourceOutcome:
    source: str
    notices: tuple[CombinedNotice, ...]
    error: str = ""


T = TypeVar("T")

CSV_COLUMNS = (
    "source",
    "published",
    "deadline",
    "title",
    "publication_type",
    "client",
    "theme",
    "keyword",
    "url",
)

HISTORY_FILES = {
    "IT-Ausschreibung": "output/seen_it-ausschreibung.json",
    "DTVP": "output/seen_dtvp.json",
    "Brandenburg": "output/seen_brandenburg.json",
    "Baden-Württemberg": "output/seen_bw.json",
    "Berlin": "output/seen_berlin.json",
    "Niedersachsen": "output/seen_niedersachsen.json",
    "NRW": "output/seen_nrw.json",
    "ESA STAR": "output/seen_esa_star.json",
    "GIZ": "output/seen_giz.json",
    "Hessen": hessen_analysis.HESSEN_SEEN_FILE,
    "Sachsen": sachsen_analysis.SACHSEN_SEEN_FILE,
    "RIB": rib_analysis.RIB_SEEN_FILE,
}


def _normalize_text(value: str) -> str:
    return " ".join(value.split()).casefold()


def _normalize_date(value: str) -> str:
    normalized = _normalize_text(value)
    for date_format in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            normalized = datetime.strptime(value.strip(), date_format).date().isoformat()
            break
        except ValueError:
            continue
    return normalized


def _normalize_url(value: str) -> str:
    if not value.strip():
        return ""
    parts = urlsplit(value.strip())
    return urlunsplit(
        (
            parts.scheme.casefold(),
            parts.netloc.casefold(),
            parts.path.rstrip("/") or "/",
            parts.query,
            "",
        )
    )


def notice_identity(notice: CombinedNotice) -> tuple[str, str, str, str]:
    """Return the agreed cross-source identity fields. @spec REQ-10"""
    return (
        _normalize_text(notice.title),
        _normalize_date(notice.published),
        _normalize_text(notice.client),
        _normalize_url(notice.url),
    )


def _merge_values(*values: str) -> str:
    merged: list[str] = []
    for value in values:
        for item in value.split(";"):
            normalized = item.strip()
            if normalized and normalized not in merged:
                merged.append(normalized)
    return "; ".join(merged)


def deduplicate_notices(notices: Iterable[CombinedNotice]) -> list[CombinedNotice]:
    """Merge matching notices and metadata. @spec REQ-10, REQ-16"""
    unique: dict[tuple[str, str, str, str], CombinedNotice] = {}
    for notice in notices:
        key = notice_identity(notice)
        existing = unique.get(key)
        if existing is None:
            unique[key] = notice
            continue
        unique[key] = replace(
            existing,
            source=_merge_values(existing.source, notice.source),
            theme=_merge_values(existing.theme, notice.theme),
            keyword=_merge_values(existing.keyword, notice.keyword),
        )
    return list(unique.values())


def _record_value(record: object, *attributes: str) -> str:
    """Get the first populated field from a portal record. @spec REQ-16"""
    value = ""
    for attribute in attributes:
        candidate = getattr(record, attribute, "")
        if candidate:
            value = str(candidate)
            break
    return value


def _as_notice(
    record: object, source: str, theme: str = "", keyword: str = ""
) -> CombinedNotice:
    """Normalize portal-specific records. @spec REQ-10, REQ-16"""
    return CombinedNotice(
        source=source,
        published=_record_value(record, "published", "announcement_date"),
        deadline=_record_value(record, "deadline"),
        title=_record_value(record, "title"),
        publication_type=_record_value(
            record, "publication_type", "procedure", "status"
        ),
        client=_record_value(record, "publisher", "location"),
        theme=theme or _record_value(record, "theme", "category"),
        keyword=keyword or _record_value(
            record, "keyword", "technology_keyword"
        ),
        url=_record_value(record, "url"),
    )


def _run_history_source(
    source: str,
    seen_file: str | Path,
    load: Callable[[str | Path], list[T]],
    identity: Callable[[T], str],
    search: Callable[[set[str], bool], list[T]],
    merge: Callable[[dict[str, T], T], None],
    save: Callable[[Iterable[T], str | Path], None],
    headless: bool,
) -> SourceOutcome:
    """Run one portal while preserving its independent history. @spec REQ-10, REQ-16"""
    found: list[T] = []
    notices: list[CombinedNotice] = []
    error_message = ""
    try:
        history = load(seen_file)
        seen_keys = {identity(record) for record in history}
        found = search(seen_keys, headless)
        notices = deduplicate_notices(_as_notice(item, source) for item in found)

        saved: dict[str, T] = {}
        for record in [*history, *found]:
            merge(saved, record)
        save(saved.values(), seen_file)
    except Exception as error:
        notices = deduplicate_notices(
            _as_notice(item, source) for item in found
        )
        error_message = f"{type(error).__name__}: {error}"
    return SourceOutcome(source, tuple(notices), error_message)


def _run_it_ausschreibung(
    headless: bool,
    keyword_groups: dict[str, tuple[str, ...]],
    seen_file: str | Path,
) -> SourceOutcome:
    """Search and update the main portal's independent history. @spec REQ-10"""
    source = "IT-Ausschreibung"
    found_by_keyword: dict[str, list[Tender]] = {}
    notices: list[CombinedNotice] = []
    error_message = ""
    theme_for_keyword = {
        keyword: theme
        for theme, keywords in keyword_groups.items()
        for keyword in keywords
    }
    try:
        keywords = [keyword for group in keyword_groups.values() for keyword in group]
        found_by_keyword = search_tenders_by_keyword(keywords, headless=headless)
        for theme, theme_keywords in keyword_groups.items():
            theme_by_url: dict[str, Tender] = {}
            for keyword in theme_keywords:
                for tender in found_by_keyword.get(keyword, []):
                    theme_by_url[tender.url] = tender
                    notices.append(_as_notice(tender, source, theme, keyword))
            save_seen_urls(
                (tender.url for tender in theme_by_url.values()),
                seen_file,
                keyword=theme,
            )
    except Exception as error:
        notices = [
            _as_notice(
                tender,
                source,
                theme_for_keyword.get(keyword, ""),
                keyword,
            )
            for keyword, tenders in found_by_keyword.items()
            for tender in tenders
        ]
        error_message = f"{type(error).__name__}: {error}"
    return SourceOutcome(
        source,
        tuple(deduplicate_notices(notices)),
        error_message,
    )


def _search_esa_star(
    seen_keys: set[str], headless: bool
) -> list[esa_star_analysis.ESAStarTender]:
    """Flatten and merge ESA row results by tender URL. @spec REQ-16"""
    row_results = esa_star_analysis.search_esa_star_tenders(
        headless=headless
    )
    tenders: dict[str, esa_star_analysis.ESAStarTender] = {}
    for row_result in row_results:
        for tender in row_result.tenders:
            esa_star_analysis.merge_tender(tenders, tender)
    return list(tenders.values())


def _run_quietly(operation: Callable[[], SourceOutcome]) -> SourceOutcome:
    output = StringIO()
    with redirect_stdout(output):
        outcome = operation()
    for line in output.getvalue().splitlines():
        if line.startswith("Warning:"):
            print(line)
    return outcome


def _export_csv(notices: Iterable[CombinedNotice], output_file: str | Path) -> None:
    path = Path(output_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, Path(f"{path}.bk"))
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for notice in notices:
            writer.writerow({column: getattr(notice, column) for column in CSV_COLUMNS})


def run_combined_monitor(
    headless: bool = True,
    csv_file: str | Path | None = None,
    keyword_groups: dict[str, tuple[str, ...]] | None = None,
) -> int:
    """Publish unique notices from every configured portal. @spec REQ-10, REQ-16"""
    if keyword_groups is None:
        from analyse.cli import THEME_KEYWORDS

        keyword_groups = THEME_KEYWORDS

    history_files = dict(HISTORY_FILES)
    history_files["IT-Ausschreibung"] = os.getenv(
        "SEEN_FILE", history_files["IT-Ausschreibung"]
    )
    outcomes = [
        _run_quietly(
            lambda: _run_it_ausschreibung(
                headless,
                keyword_groups,
                history_files["IT-Ausschreibung"],
            )
        ),
        _run_quietly(
            lambda: _run_history_source(
                "DTVP",
                history_files["DTVP"],
                dtvp_analysis.load_seen_announcements,
                dtvp_analysis.announcement_identity,
                lambda seen, visible: dtvp_analysis.search_dtvp_announcements(
                    headless=visible, seen_keys=seen
                ),
                dtvp_analysis.merge_announcement,
                dtvp_analysis.save_seen_announcements,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "Brandenburg",
                history_files["Brandenburg"],
                brandenburg_analysis.load_seen_projects,
                brandenburg_analysis.project_identity,
                lambda seen, visible: brandenburg_analysis.search_brandenburg_projects(
                    headless=visible, seen_keys=seen
                ),
                brandenburg_analysis.merge_project,
                brandenburg_analysis.save_seen_projects,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "Baden-Württemberg",
                history_files["Baden-Württemberg"],
                bw_analysis.load_seen_projects,
                bw_analysis.project_identity,
                lambda seen, visible: bw_analysis.search_bw_projects(
                    headless=visible, seen_keys=seen
                ),
                bw_analysis.merge_project,
                bw_analysis.save_seen_projects,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "Berlin",
                history_files["Berlin"],
                berlin_analysis.load_seen_projects,
                berlin_analysis.project_identity,
                lambda seen, visible: berlin_analysis.search_berlin_projects(
                    headless=visible, seen_keys=seen
                ),
                berlin_analysis.merge_project,
                berlin_analysis.save_seen_projects,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "Niedersachsen",
                history_files["Niedersachsen"],
                niedersachsen_analysis.load_seen_projects,
                niedersachsen_analysis.project_identity,
                lambda seen, visible: niedersachsen_analysis.search_niedersachsen_projects(
                    headless=visible, seen_keys=seen
                ),
                niedersachsen_analysis.merge_project,
                niedersachsen_analysis.save_seen_projects,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "NRW",
                history_files["NRW"],
                nrw_analysis.load_seen_projects,
                nrw_analysis.project_identity,
                lambda seen, visible: nrw_analysis.search_nrw_projects(
                    headless=visible, seen_keys=seen
                ),
                nrw_analysis.merge_project,
                nrw_analysis.save_seen_projects,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "ESA STAR",
                history_files["ESA STAR"],
                esa_star_analysis.load_seen_tenders,
                esa_star_analysis.tender_identity,
                _search_esa_star,
                esa_star_analysis.merge_tender,
                esa_star_analysis.save_seen_tenders,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "GIZ",
                history_files["GIZ"],
                giz_analysis.load_seen_announcements,
                giz_analysis.announcement_identity,
                lambda seen, visible: giz_analysis.search_giz_announcements(
                    headless=visible, seen_keys=seen
                ),
                giz_analysis.merge_announcement,
                giz_analysis.save_seen_announcements,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "Hessen",
                history_files["Hessen"],
                hessen_analysis.load_seen_projects,
                hessen_analysis.project_identity,
                lambda seen, visible: hessen_analysis.search_hessen_projects(
                    headless=visible
                ),
                hessen_analysis.merge_project,
                hessen_analysis.save_seen_projects,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "Sachsen",
                history_files["Sachsen"],
                sachsen_analysis.load_seen_projects,
                sachsen_analysis.project_identity,
                lambda seen, visible: sachsen_analysis.search_sachsen_projects(
                    headless=visible
                ),
                sachsen_analysis.merge_project,
                sachsen_analysis.save_seen_projects,
                headless,
            ),
        ),
        _run_quietly(
            lambda: _run_history_source(
                "RIB",
                history_files["RIB"],
                rib_analysis.load_seen_projects,
                rib_analysis.project_identity,
                lambda seen, visible: rib_analysis.search_rib_projects(
                    headless=visible
                ),
                rib_analysis.merge_project,
                rib_analysis.save_seen_projects,
                headless,
            ),
        ),
    ]

    for outcome in outcomes:
        status = f"FAILED ({outcome.error})" if outcome.error else "OK"
        print(f"{outcome.source}: {status}; {len(outcome.notices)} current match(es).")

    unique_notices = deduplicate_notices(
        notice for outcome in outcomes for notice in outcome.notices
    )
    print_unique_results(
        "monitor-all",
        unique_notices,
        include_source=True,
        heading=f"\n{len(unique_notices)} unique current-run notice(s):",
    )

    export_failed = False
    if csv_file:
        try:
            _export_csv(unique_notices, csv_file)
        except OSError as error:
            export_failed = True
            print(f"Combined CSV export failed: {type(error).__name__}: {error}")

    return int(export_failed or any(outcome.error for outcome in outcomes))
