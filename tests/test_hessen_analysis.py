# =============================================================================
# Ausschreibungen Monitor — Monitor public procurement portals for IT-related tenders.
# Copyright attribution and application license have not been specified.
# Built with dbv-specs-ops · https://github.com/davidbuenov/dbv-specs-ops
# =============================================================================
from __future__ import annotations

import csv
import json
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import analyse.hessen_analysis as hessen_analysis
import analyse.nrw_analysis as nrw_analysis
from analyse.hessen_analysis import (
    HessenProject,
    HessenTheme,
    _extract_page_projects,
    _next_page_start,
    _search_url,
    load_seen_projects,
    merge_project,
    parse_search_result,
    project_identity,
    save_projects_csv,
    save_seen_projects,
    search_hessen_projects,
)


def test_hessen_themes_match_nrw_exactly():
    """@spec REQ-16"""
    assert {
        theme.name: theme.keywords for theme in hessen_analysis.THEMES
    } == {
        theme.name: theme.keywords for theme in nrw_analysis.THEMES
    }


def test_search_url_selects_active_tenders_and_encodes_keyword():
    """@spec REQ-16"""
    parsed = urlsplit(_search_url("Künstliche Intelligenz", start=25))

    assert parsed.path.endswith("PublicationSearchControllerServlet")
    assert parse_qs(parsed.query, keep_blank_values=True) == {
        "function": ["SearchPublications"],
        "PublicationType": [""],
        "Searchkey": ["Künstliche Intelligenz"],
        "Category": ["InvitationToTender"],
        "thContext": ["publications"],
        "Order": ["desc"],
        "OrderBy": ["Publishing"],
        "Max": ["25"],
        "Start": ["25"],
    }


def test_parse_search_result_extracts_listing_metadata_and_public_url():
    """@spec REQ-16"""
    project = parse_search_result(
        "Softwarepflege für den Anlagenverbund",
        "(VG-3000-2026-0075)",
        "UVgO/VgV, Öffentliche Ausschreibung",
        "HZD",
        "02.12.2026 10:00",
        "PublicationControllerServlet?function=Detail&TOID=123",
        "Software",
        "Software",
    )

    assert project == HessenProject(
        published="",
        deadline="02.12.2026 10:00",
        title="Softwarepflege für den Anlagenverbund",
        tender_number="(VG-3000-2026-0075)",
        publication_type="UVgO/VgV, Öffentliche Ausschreibung",
        publisher="HZD",
        keyword="Software",
        url=(
            "https://vergabe.hessen.de/NetServer/"
            "PublicationControllerServlet?function=Detail&TOID=123"
        ),
        theme="Software",
    )


def test_parse_search_result_skips_empty_title_and_rejects_missing_url():
    """@spec REQ-16"""
    assert parse_search_result("", "", "", "", "", None, "Software") is None
    with pytest.raises(ValueError, match="has no detail URL"):
        parse_search_result(
            "A tender", "VG-1", "Open", "Agency", "01.01.2027", None, "AI"
        )


def test_extract_page_projects_reads_card_fields_from_snapshot():
    """@spec REQ-16"""
    class FakeLocator:
        def evaluate_all(self, expression: str):
            assert "items => items.map" in expression
            return [
                {
                    "href": "PublicationControllerServlet?function=Detail&TOID=123",
                    "title": "Network monitoring services",
                    "tenderNumber": "(VG-1)",
                    "publicationType": "UVgO, Öffentliche Ausschreibung",
                    "publisher": "HZD",
                    "deadline": "02.12.2026 10:00",
                }
            ]

    class FakePage:
        def locator(self, selector: str):
            assert (
                selector
                == (
                    'section[aria-label="Ergebnisliste"] '
                    'div[role="listitem"][data-category="InvitationToTender"]'
                )
            )
            return FakeLocator()

    assert _extract_page_projects(FakePage(), "Network", "Cybersecurity") == [
        HessenProject(
            "",
            "02.12.2026 10:00",
            "Network monitoring services",
            "(VG-1)",
            "UVgO, Öffentliche Ausschreibung",
            "HZD",
            "Network",
            (
                "https://vergabe.hessen.de/NetServer/"
                "PublicationControllerServlet?function=Detail&TOID=123"
            ),
            "Cybersecurity",
        )
    ]


def test_next_page_start_uses_next_offset_and_stops_at_last_page():
    """@spec REQ-16"""
    class FakeLocator:
        def __init__(self, hrefs: list[str]):
            self.hrefs = hrefs

        def evaluate_all(self, expression: str):
            assert "links => links.map" in expression
            return self.hrefs

    class FakePage:
        def __init__(self, hrefs: list[str]):
            self.hrefs = hrefs

        def locator(self, selector: str):
            assert selector == 'nav[role="pagination"] a[href]'
            return FakeLocator(self.hrefs)

    assert _next_page_start(
        FakePage(
            [
                "?Start=0&Searchkey=Software",
                "?Start=25&Searchkey=Software",
                "?Start=50&Searchkey=Software",
            ]
        ),
        0,
    ) == 25
    assert _next_page_start(
        FakePage(["?Start=0&Searchkey=Software"]),
        0,
    ) is None


def test_search_reads_all_pages_and_deduplicates_result_urls(monkeypatch):
    """@spec REQ-16"""
    class FakeLocator:
        def __init__(self, page: "FakePage", selector: str):
            self.page = page
            self.selector = selector

        def inner_text(self) -> str:
            assert self.selector == ".tableSwitch h2"
            return "Insgesamt 2 Suchergebnisse"

        def evaluate_all(self, expression: str):
            if self.selector == 'nav[role="pagination"] a[href]':
                hrefs = ["?Start=0&Searchkey=Software"]
                if self.page.start == 0:
                    hrefs.append("?Start=25&Searchkey=Software")
                return hrefs
            assert (
                self.selector
                == (
                    'section[aria-label="Ergebnisliste"] '
                    'div[role="listitem"][data-category="InvitationToTender"]'
                )
            )
            number = self.page.start // 25 + 1
            return [
                {
                    "href": f"PublicationControllerServlet?function=Detail&TOID={number}",
                    "title": f"Result {number}",
                    "tenderNumber": f"(VG-{number})",
                    "publicationType": "Ausschreibung",
                    "publisher": "HZD",
                    "deadline": "02.12.2026 10:00",
                }
            ]

    class FakePage:
        def __init__(self):
            self.start = 0

        def goto(self, url: str, wait_until: str) -> None:
            assert wait_until == "domcontentloaded"
            self.start = int(parse_qs(urlsplit(url).query)["Start"][0])

        def locator(self, selector: str) -> FakeLocator:
            return FakeLocator(self, selector)

    class FakeBrowser:
        def __init__(self):
            self.page = FakePage()

        def new_page(self) -> FakePage:
            return self.page

        def close(self) -> None:
            pass

    class FakePlaywright:
        def __init__(self):
            self.chromium = self
            self.browser = FakeBrowser()

        def __enter__(self) -> "FakePlaywright":
            return self

        def __exit__(self, exc_type, exc_value, traceback) -> None:
            pass

        def launch(self, headless: bool) -> FakeBrowser:
            assert headless
            return self.browser

    monkeypatch.setattr(
        hessen_analysis, "sync_playwright", lambda: FakePlaywright()
    )
    projects = search_hessen_projects(
        themes=(HessenTheme("AI", ("Software",)),)
    )

    assert [project.title for project in projects] == ["Result 1", "Result 2"]
    assert all(not project.published for project in projects)


def test_main_prints_unique_results_after_all_keyword_searches(
    tmp_path: Path, monkeypatch, capsys
):
    """@spec REQ-16, REQ-17 Print a single deduplicated final Hessen list."""
    project = HessenProject(
        "",
        "02.12.2026",
        "Tender title",
        "VG-1",
        "Open procedure",
        "Agency",
        "Software; DevSecOps",
        "https://vergabe.hessen.de/notice/1",
        "Software; Cybersecurity",
    )
    history = tmp_path / "hessen.json"
    monkeypatch.setattr(
        "sys.argv",
        ["analyse_hessen", "--seen-file", str(history)],
    )
    monkeypatch.setattr(
        hessen_analysis,
        "search_hessen_projects",
        lambda headless: [project, project],
    )

    hessen_analysis.main()

    output = capsys.readouterr().out
    assert output.count("Tender title") == 1
    assert (
        f"{hessen_analysis.THEME_COLOR}[Software, Cybersecurity]"
        f"{hessen_analysis.COLOR_RESET} "
        f"{hessen_analysis.KEYWORD_COLOR}Software, DevSecOps"
        f"{hessen_analysis.COLOR_RESET}"
    ) in output


def test_main_does_not_list_previously_seen_results_as_new(
    tmp_path: Path, monkeypatch, capsys
):
    """@spec REQ-17"""
    project = HessenProject(
        "",
        "02.12.2026",
        "Previously seen tender",
        "VG-1",
        "Open procedure",
        "Agency",
        "Software",
        "https://vergabe.hessen.de/notice/1",
        "Software",
    )
    history = tmp_path / "hessen.json"
    save_seen_projects([project], history)
    monkeypatch.setattr(
        "sys.argv",
        ["analyse_hessen", "--seen-file", str(history)],
    )
    monkeypatch.setattr(
        hessen_analysis,
        "search_hessen_projects",
        lambda headless: [project],
    )

    hessen_analysis.main()

    output = capsys.readouterr().out
    assert "0 unique new Hessen result(s)" in output
    assert "Previously seen tender" not in output


def test_merge_project_combines_keywords_and_themes_by_detail_url():
    """@spec REQ-16"""
    first = HessenProject(
        "", "02.12.2026", "Title", "VG-1", "Open", "HZD", "Software",
        "https://vergabe.hessen.de/notice/1", "Software",
    )
    duplicate = replace(first, keyword="DevSecOps", theme="Cybersecurity")
    unique: dict[str, HessenProject] = {}

    merge_project(unique, first)
    merge_project(unique, duplicate)

    assert len(unique) == 1
    merged = unique[project_identity(first)]
    assert merged.keyword == "Software; DevSecOps"
    assert merged.theme == "Software; Cybersecurity"


def test_history_and_csv_persist_fields_and_back_up_changed_files(
    tmp_path: Path,
):
    """@spec REQ-08, REQ-16"""
    history = tmp_path / "seen_hessen.json"
    output = tmp_path / "hessen.csv"
    project = HessenProject(
        "", "02.12.2026", "Title", "VG-1", "Open", "HZD", "Software",
        "https://vergabe.hessen.de/notice/1", "Software",
    )
    save_seen_projects([project], history)
    old_history = history.read_text(encoding="utf-8")
    changed = replace(project, title="Updated title")
    save_seen_projects([changed], history)

    assert Path(f"{history}.bk").read_text(encoding="utf-8") == old_history
    assert load_seen_projects(history) == [changed]

    output.write_text("old CSV", encoding="utf-8")
    save_projects_csv([changed], output)
    with output.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert Path(f"{output}.bk").read_text(encoding="utf-8") == "old CSV"
    assert rows[0]["tender_number"] == "VG-1"
    assert rows[0]["published"] == ""


def test_load_seen_projects_rejects_non_list_json(tmp_path: Path):
    """@spec REQ-08, REQ-16"""
    history = tmp_path / "seen_hessen.json"
    history.write_text(json.dumps({"invalid": True}), encoding="utf-8")

    with pytest.raises(ValueError, match="Expected a JSON list"):
        load_seen_projects(history)
