from __future__ import annotations

import csv
import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import analyse.hessen_analysis as hessen_analysis
import analyse.nrw_analysis as nrw_analysis
import analyse.sachsen_analysis as sachsen_analysis
from analyse.sachsen_analysis import (
    DEFAULT_PUBLISHED_SINCE,
    SachsenProject,
    SachsenTheme,
    _extract_page_projects,
    _is_within_date_window,
    _next_page_start,
    _search_url,
    load_seen_projects,
    merge_project,
    parse_project_row,
    project_identity,
    save_projects_csv,
    save_seen_projects,
    search_sachsen_projects,
)


OID = "54321-NetTender-1a23095e880-257e428634e0a9a"
DETAIL_URL = (
    "https://www.evergabe.sachsen.de/NetServer/"
    "PublicationControllerServlet?function=Detail&TOID="
    f"{OID}&Category=InvitationToTender"
)


def _project(
    title: str = "Sachsen IT tender",
    published: str = "20.11.2026",
    keyword: str = "Datenanalyse",
    theme: str = "AI",
    url: str = DETAIL_URL,
) -> SachsenProject:
    return SachsenProject(
        published=published,
        deadline="22.01.2027 10:00",
        title=title,
        publication_type="Öffentliche Ausschreibung",
        legal_framework="VOL/VgV",
        publisher="Sächsische Staatskanzlei",
        keyword=keyword,
        url=url,
        theme=theme,
    )


def test_sachsen_themes_match_hessen_and_nrw_exactly():
    """@spec REQ-18"""
    expected = {theme.name: theme.keywords for theme in hessen_analysis.THEMES}

    assert {theme.name: theme.keywords for theme in sachsen_analysis.THEMES} == expected
    assert {theme.name: theme.keywords for theme in sachsen_analysis.THEMES} == {
        theme.name: theme.keywords for theme in nrw_analysis.THEMES
    }


def test_search_url_filters_active_tenders_and_encodes_cutoff_and_offset():
    """@spec REQ-18"""
    parsed = urlsplit(
        _search_url(
            "Künstliche Intelligenz",
            published_since=date(2026, 11, 20),
            start=25,
        )
    )

    assert parsed.path.endswith("PublicationSearchControllerServlet")
    assert parse_qs(parsed.query) == {
        "function": ["Search"],
        "Searchkey": ["Künstliche Intelligenz"],
        "Category": ["InvitationToTender"],
        "TenderLaw": ["All"],
        "TenderKind": ["All"],
        "StartDate": ["1795129200000"],
        "date": ["20.11.2026"],
        "Start": ["25"],
    }
    assert DEFAULT_PUBLISHED_SINCE == date(2026, 11, 20)


def test_parse_project_row_extracts_fields_and_public_detail_url():
    """@spec REQ-18"""
    project = parse_project_row(
        (
            "20.11.2026",
            "Beschaffung einer Softwarelösung",
            "Landesamt Sachsen",
            "Offenes Verfahren",
            "VOL/VgV",
            "22.01.2027 10:00",
        ),
        OID,
        "Softwaretest",
        "Software",
    )

    assert project == SachsenProject(
        published="20.11.2026",
        deadline="22.01.2027 10:00",
        title="Beschaffung einer Softwarelösung",
        publication_type="Offenes Verfahren",
        legal_framework="VOL/VgV",
        publisher="Landesamt Sachsen",
        keyword="Softwaretest",
        url=DETAIL_URL,
        theme="Software",
    )
    assert parse_project_row(("", "", "", "", "", ""), OID, "term") is None


def test_parse_project_row_rejects_missing_public_detail_oid():
    """@spec REQ-18"""
    with pytest.raises(ValueError, match="no public detail OID"):
        parse_project_row(
            (
                "20.11.2026",
                "Ausschreibung",
                "Agency",
                "Open",
                "VOL/VgV",
                "22.01.2027",
            ),
            None,
            "term",
        )


def test_extract_page_projects_reads_only_active_result_rows():
    """@spec REQ-18"""
    class FakeLocator:
        def evaluate_all(self, expression: str):
            assert "row.getAttribute('data-oid')" in expression
            return [
                {
                    "oid": OID,
                    "cells": [
                        "20.11.2026",
                        "Beschaffung einer Softwarelösung",
                        "Landesamt Sachsen",
                        "Offenes Verfahren",
                        "VOL/VgV",
                        "22.01.2027 10:00",
                    ],
                }
            ]

    class FakePage:
        def locator(self, selector: str):
            assert selector == (
                'table.tableHorizontalHeader '
                'tr.publicationDetail[data-category="InvitationToTender"]'
            )
            return FakeLocator()

    assert _extract_page_projects(FakePage(), "Softwaretest", "Software") == [
        SachsenProject(
            published="20.11.2026",
            deadline="22.01.2027 10:00",
            title="Beschaffung einer Softwarelösung",
            publication_type="Offenes Verfahren",
            legal_framework="VOL/VgV",
            publisher="Landesamt Sachsen",
            keyword="Softwaretest",
            url=DETAIL_URL,
            theme="Software",
        )
    ]


def test_date_filter_is_inclusive_and_rejects_malformed_dates():
    """@spec REQ-18"""
    assert _is_within_date_window(_project(), date(2026, 11, 20))
    assert not _is_within_date_window(
        _project(published="19.11.2026"),
        date(2026, 11, 20),
    )

    with pytest.raises(ValueError, match="expected DD.MM.YYYY"):
        _is_within_date_window(
            _project(published="unknown"),
            date(2026, 11, 20),
        )


def test_next_page_start_uses_later_offsets_and_rejects_invalid_values():
    """@spec REQ-18"""
    class FakeLocator:
        def evaluate_all(self, _expression: str):
            return [
                "PublicationSearchControllerServlet?function=Search&Start=0",
                "PublicationSearchControllerServlet?function=Search&Start=25",
                "PublicationSearchControllerServlet?function=Search&Start=50",
            ]

    class FakePage:
        def locator(self, selector: str):
            assert selector == "ul.pagination a[href]"
            return FakeLocator()

    assert _next_page_start(FakePage(), 0) == 25
    assert _next_page_start(FakePage(), 25) == 50

    class InvalidPage:
        def locator(self, _selector: str):
            return type(
                "InvalidLocator",
                (),
                {"evaluate_all": lambda self, expression: ["?Start=bad"]},
            )()

    with pytest.raises(ValueError, match="Cannot read Sachsen pagination"):
        _next_page_start(InvalidPage(), 0)


def test_merge_project_combines_keywords_and_themes_by_detail_url():
    """@spec REQ-18"""
    projects: dict[str, SachsenProject] = {}
    first = _project(keyword="Datenanalyse", theme="AI")
    second = replace(first, keyword="Softwaretest", theme="Software")

    merge_project(projects, first)
    merge_project(projects, second)

    assert len(projects) == 1
    merged = projects[project_identity(first)]
    assert merged.keyword == "Datenanalyse; Softwaretest"
    assert merged.theme == "AI; Software"


def test_search_filters_dates_paginates_and_merges_keyword_matches(monkeypatch):
    """@spec REQ-18"""
    class FakePage:
        def goto(self, url: str, wait_until: str):
            assert wait_until == "domcontentloaded"
            query = parse_qs(urlsplit(url).query)
            self.keyword = query["Searchkey"][0]
            self.start = int(query["Start"][0])

    class FakeBrowser:
        def new_page(self):
            return FakePage()

        def close(self):
            pass

    class FakePlaywright:
        chromium = None

        def __enter__(self):
            self.chromium = self
            return self

        def __exit__(self, _type, _value, _traceback):
            pass

        def launch(self, headless: bool):
            assert headless is False
            return FakeBrowser()

    monkeypatch.setattr(
        sachsen_analysis,
        "sync_playwright",
        lambda: FakePlaywright(),
    )

    def extract(page, keyword, theme):
        project = _project(keyword=keyword, theme=theme)
        if keyword == "Datenanalyse" and page.start == 0:
            return [project, _project(published="19.11.2026")]
        if keyword == "Datenanalyse" and page.start == 25:
            return [project]
        return [
            replace(
                project,
                keyword=keyword,
                theme=theme,
                title="Second Sachsen tender",
                url="https://example.test/sachsen/second",
            )
        ]

    monkeypatch.setattr(sachsen_analysis, "_extract_page_projects", extract)
    monkeypatch.setattr(
        sachsen_analysis,
        "_next_page_start",
        lambda page, start: (
            25 if page.keyword == "Datenanalyse" and start == 0 else None
        ),
    )

    projects = search_sachsen_projects(
        themes=(SachsenTheme("AI", ("Datenanalyse", "Softwaretest")),),
        headless=False,
        published_since=date(2026, 11, 20),
    )

    assert [project.title for project in projects] == [
        "Sachsen IT tender",
        "Second Sachsen tender",
    ]
    assert projects[0].keyword == "Datenanalyse"
    assert projects[1].keyword == "Softwaretest"


def test_seen_history_roundtrip_merges_and_backs_up_changes(tmp_path):
    """@spec REQ-08, REQ-18"""
    seen_file = tmp_path / "seen_sachsen.json"
    first = _project(keyword="Datenanalyse")
    second = replace(first, keyword="Softwaretest", theme="Software")

    save_seen_projects([first], seen_file)
    original = seen_file.read_text(encoding="utf-8")
    save_seen_projects([first, second], seen_file)

    assert load_seen_projects(seen_file) == [
        replace(first, keyword="Datenanalyse; Softwaretest", theme="AI; Software")
    ]
    assert json.loads(Path(f"{seen_file}.bk").read_text(encoding="utf-8")) == [
        asdict_project(first)
    ]
    assert Path(f"{seen_file}.bk").read_text(encoding="utf-8") == original


def asdict_project(project: SachsenProject) -> dict[str, str]:
    """Return a project mapping for exact history-backup assertions."""
    return {
        "published": project.published,
        "deadline": project.deadline,
        "title": project.title,
        "publication_type": project.publication_type,
        "legal_framework": project.legal_framework,
        "publisher": project.publisher,
        "keyword": project.keyword,
        "url": project.url,
        "theme": project.theme,
    }


def test_csv_export_includes_sachsen_fields(tmp_path):
    """@spec REQ-18"""
    output = tmp_path / "sachsen.csv"
    project = _project()

    save_projects_csv([project], output)

    with output.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert rows == [
        {
            "published": project.published,
            "deadline": project.deadline,
            "title": project.title,
            "publication_type": project.publication_type,
            "legal_framework": project.legal_framework,
            "publisher": project.publisher,
            "theme": project.theme,
            "keyword": project.keyword,
            "url": project.url,
        }
    ]


def test_cli_prints_only_unseen_since_baseline_and_exports_history(
    tmp_path, monkeypatch, capsys
):
    """@spec REQ-18"""
    seen_file = tmp_path / "seen_sachsen.json"
    csv_file = tmp_path / "sachsen.csv"
    already_seen = _project(title="Known tender")
    new_project = _project(
        title="New tender",
        keyword="Softwaretest",
        theme="Software",
        url="https://example.test/sachsen/new",
    )
    save_seen_projects([already_seen], seen_file)
    monkeypatch.setattr(
        "sys.argv",
        [
            "sachsen_analysis.py",
            "--seen-file",
            str(seen_file),
            "--csv-file",
            str(csv_file),
        ],
    )
    monkeypatch.setattr(
        sachsen_analysis,
        "search_sachsen_projects",
        lambda headless, published_since: [
            already_seen,
            new_project,
        ],
    )

    sachsen_analysis.main()

    output = capsys.readouterr().out
    assert "1 unique new Sachsen result(s):" in output
    assert "New tender" in output
    assert "Known tender" not in output
    with csv_file.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert [row["title"] for row in rows] == ["Known tender", "New tender"]
