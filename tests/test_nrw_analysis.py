# =============================================================================
# Ausschreibungen Monitor — Monitor public procurement portals for IT-related tenders.
# Copyright attribution and application license have not been specified.
# Built with dbv-specs-ops · https://github.com/davidbuenov/dbv-specs-ops
# =============================================================================
from __future__ import annotations

import base64
import csv
import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import analyse.niedersachsen_analysis as niedersachsen_analysis
import analyse.nrw_analysis as nrw_analysis
from analyse.nrw_analysis import (
    NRWProject,
    NRWTheme,
    THEMES,
    _extract_page_projects,
    _is_within_date_window,
    _page_numbers,
    _search_url,
    _split_publication_type,
    _subtract_months,
    load_seen_projects,
    merge_project,
    parse_project_row,
    project_identity,
    save_projects_csv,
    save_seen_projects,
)


def test_theme_configuration_matches_niedersachsen_exactly():
    """@spec REQ-15"""
    assert {
        theme.name: theme.keywords for theme in THEMES
    } == {
        theme.name: theme.keywords for theme in niedersachsen_analysis.THEMES
    }


def test_search_url_encodes_active_tender_and_all_contracting_rules():
    """@spec REQ-15"""
    parsed = urlsplit(_search_url("Künstliche Intelligenz"))
    payload_text = base64.urlsafe_b64decode(
        parsed.fragment + "=" * (-len(parsed.fragment) % 4)
    ).decode("utf-8")
    payload = json.loads(payload_text)

    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{parsed.query}" == (
        nrw_analysis.NRW_SEARCH_URL
    )
    assert payload == {
        "cpvCodes": [],
        "contractingRules": ["VOL", "VOB", "VSVGV", "SEKTVO", "OTHER"],
        "publicationTypes": ["Tender"],
        "location": {},
        "pageNumber": "1",
        "searchText": "Künstliche Intelligenz",
        "sort": {
            "order": [
                {
                    "property": "PROJECT_PUBLICATION_DATE_LNG",
                    "direction": "DESC",
                }
            ]
        },
    }


def test_parse_project_row_maps_listing_fields_and_relative_url():
    """@spec REQ-15"""
    assert parse_project_row(
        [
            "16.11.2026",
            "02.12.2026",
            "Ersatzbeschaffung kritischer Netzwerkinfrastruktur",
            "VgV Ausschreibung",
            "Niersverband",
            "",
        ],
        "Netzwerkinfrastruktur",
        "/VMPCenter/public/company/projectForwarding.do?pid=1137912",
        "Cybersecurity",
    ) == NRWProject(
        published="16.11.2026",
        deadline="02.12.2026",
        title="Ersatzbeschaffung kritischer Netzwerkinfrastruktur",
        publication_type="Ausschreibung",
        contracting_rule="VgV",
        publisher="Niersverband",
        keyword="Netzwerkinfrastruktur",
        url=(
            "https://www.evergabe.nrw.de/VMPCenter/public/company/"
            "projectForwarding.do?pid=1137912"
        ),
        theme="Cybersecurity",
    )


def test_split_publication_type_handles_tnw_and_unfamiliar_values():
    """@spec REQ-15"""
    assert _split_publication_type("VgV TNW") == ("VgV", "TNW")
    assert _split_publication_type("Sonstige Ausschreibung") == (
        "Sonstige",
        "Ausschreibung",
    )
    assert _split_publication_type("New notice type") == ("", "New notice type")


def test_parse_project_row_skips_incomplete_rows_and_rejects_missing_url():
    """@spec REQ-15"""
    assert parse_project_row(["", "", "  "], "Software") is None
    assert parse_project_row(["16.11.2026", "nv"], "Software") is None
    with pytest.raises(ValueError, match="has no detail URL"):
        parse_project_row(
            ["16.11.2026", "02.12.2026", "Tender", "VgV Ausschreibung", "Agency"],
            "Software",
        )


def test_extract_page_projects_reads_listing_and_public_project_url():
    """@spec REQ-15"""
    class FakeLocator:
        def all(self):
            raise AssertionError("result rows must be read as one snapshot")

        def evaluate_all(self, expression: str):
            assert "row.querySelectorAll" in expression
            return [
                {
                    "cells": [
                        "16.11.2026",
                        "02.12.2026",
                        "Network infrastructure",
                        "VgV Ausschreibung",
                        "Niersverband",
                        "",
                    ],
                    "href": (
                        "/VMPCenter/public/company/"
                        "projectForwarding.do?pid=1137912"
                    ),
                }
            ]

    class FakePage:
        def locator(self, selector: str):
            assert selector == "#resultContent table tbody tr"
            return FakeLocator()

    assert _extract_page_projects(
        FakePage(), "Network", "Cybersecurity"
    ) == [
        NRWProject(
            "16.11.2026",
            "02.12.2026",
            "Network infrastructure",
            "Ausschreibung",
            "VgV",
            "Niersverband",
            "Network",
            (
                "https://www.evergabe.nrw.de/VMPCenter/public/company/"
                "projectForwarding.do?pid=1137912"
            ),
            "Cybersecurity",
        )
    ]


def test_extract_page_projects_skips_no_results_placeholder_row():
    """@spec REQ-15"""
    class FakeLocator:
        def evaluate_all(self, expression: str):
            return [
                {
                    "cells": ["Es wurden keine passenden Bekanntmachungen gefunden."],
                    "href": None,
                }
            ]

    class FakePage:
        def locator(self, selector: str):
            assert selector == "#resultContent table tbody tr"
            return FakeLocator()

    assert _extract_page_projects(FakePage(), "Bildverarbeitung") == []


def test_extract_page_projects_rejects_malformed_snapshot_rows():
    """@spec REQ-15"""
    class FakeLocator:
        def evaluate_all(self, expression: str):
            return [{"cells": "not a cell list", "href": None}]

    class FakePage:
        def locator(self, selector: str):
            assert selector == "#resultContent table tbody tr"
            return FakeLocator()

    with pytest.raises(ValueError, match="has invalid cells"):
        _extract_page_projects(FakePage(), "Bildverarbeitung")


def test_publication_date_window_is_inclusive_and_rejects_bad_dates():
    """@spec REQ-15"""
    cutoff = date(2026, 8, 19)
    assert _is_within_date_window(
        NRWProject("19.08.2026", "", "On cutoff", "", "", "", "", "/notice"),
        cutoff,
    )
    assert not _is_within_date_window(
        NRWProject("18.08.2026", "", "Before cutoff", "", "", "", "", "/notice"),
        cutoff,
    )
    assert _subtract_months(date(2026, 10, 31), 2) == date(2026, 8, 31)
    with pytest.raises(ValueError, match="expected DD.MM.YYYY"):
        _is_within_date_window(
            NRWProject("unknown", "", "Bad date", "", "", "", "", "/notice"),
            cutoff,
        )


def test_page_numbers_parse_total_and_reject_unexpected_text():
    """@spec REQ-15"""
    class FakeLocator:
        def __init__(self, text: str):
            self.text = text

        def inner_text(self) -> str:
            return self.text

    class FakePage:
        def __init__(self, text: str):
            self.text = text

        def locator(self, selector: str) -> FakeLocator:
            assert selector == "#resultContent .browsePagesText"
            return FakeLocator(self.text)

    assert _page_numbers(
        FakePage("Seite: 2 von 3 - Gesamteinträge: 45")
    ) == (2, 3)
    with pytest.raises(ValueError, match="Cannot read NRW"):
        _page_numbers(FakePage("pagination changed"))


def test_merge_project_deduplicates_by_url_and_combines_keywords_and_themes():
    """@spec REQ-15"""
    projects: dict[str, NRWProject] = {}
    first = NRWProject(
        "16.11.2026",
        "02.12.2026",
        "Network infrastructure",
        "Ausschreibung",
        "VgV",
        "Agency",
        "Network; Network",
        "https://example.de/notice/1",
        "Cybersecurity; Cybersecurity",
    )
    second = replace(
        first,
        title="Different title",
        keyword="SIEM",
        theme="Software",
    )

    merge_project(projects, first)
    merge_project(projects, second)

    assert len(projects) == 1
    merged = projects[project_identity(first)]
    assert merged.title == first.title
    assert merged.keyword == "Network; SIEM"
    assert merged.theme == "Cybersecurity; Software"


def test_history_persists_and_backs_up_only_changed_content(tmp_path: Path):
    """@spec REQ-08, REQ-15"""
    history = tmp_path / "seen_nrw.json"
    first = NRWProject(
        "16.11.2026",
        "02.12.2026",
        "First",
        "Ausschreibung",
        "VgV",
        "Agency",
        "Network",
        "https://example.de/1",
        "Cybersecurity",
    )
    second = replace(first, title="Second", url="https://example.de/2")

    save_seen_projects([first], history)
    first_content = history.read_text(encoding="utf-8")
    save_seen_projects([first, second, first], history)
    backup = Path(f"{history}.bk")
    assert backup.read_text(encoding="utf-8") == first_content
    assert load_seen_projects(history) == [first, second]

    backup_content = backup.read_text(encoding="utf-8")
    current_content = history.read_text(encoding="utf-8")
    save_seen_projects([first, second], history)
    assert history.read_text(encoding="utf-8") == current_content
    assert backup.read_text(encoding="utf-8") == backup_content


def test_load_seen_projects_rejects_non_list_json(tmp_path: Path):
    """@spec REQ-08, REQ-15"""
    history = tmp_path / "seen_nrw.json"
    history.write_text(json.dumps({"invalid": True}), encoding="utf-8")
    with pytest.raises(ValueError, match="Expected a JSON list"):
        load_seen_projects(history)


def test_save_projects_csv_writes_nrw_fields_and_backup(tmp_path: Path):
    """@spec REQ-15"""
    output = tmp_path / "nrw_results.csv"
    output.write_text("previous CSV", encoding="utf-8")
    save_projects_csv(
        [
            NRWProject(
                "16.11.2026",
                "02.12.2026",
                "Network infrastructure",
                "Ausschreibung",
                "VgV",
                "Niersverband",
                "Network",
                "https://example.de/notice/1",
                "Cybersecurity",
            )
        ],
        output,
    )

    with output.open(encoding="utf-8", newline="") as file:
        rows = list(csv.reader(file))
    assert Path(f"{output}.bk").read_text(encoding="utf-8") == "previous CSV"
    assert rows == [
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
        ],
        [
            "16.11.2026",
            "02.12.2026",
            "Network infrastructure",
            "Ausschreibung",
            "VgV",
            "Niersverband",
            "Cybersecurity",
            "Network",
            "https://example.de/notice/1",
        ],
    ]


def test_search_filters_seen_projects_paginates_and_merges_keyword_matches(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    """@spec REQ-15, REQ-17"""
    class FakePage:
        def __init__(self):
            self.current_page = 0
            self.total_pages = 2
            self.keyword = ""
            self.visited: list[tuple[str, int, dict[str, object]]] = []
            self.next_clicks = 0
            self.closed = False

        def goto(self, url: str, wait_until: str) -> None:
            assert wait_until == "commit"
            parsed = urlsplit(url)
            payload = json.loads(
                base64.urlsafe_b64decode(
                    parsed.fragment + "=" * (-len(parsed.fragment) % 4)
                ).decode("utf-8")
            )
            self.current_page = int(payload["pageNumber"])
            assert self.current_page == 1
            self.keyword = str(payload["searchText"])
            self.visited.append((self.keyword, self.current_page, payload))

        def close(self) -> None:
            self.closed = True

        def locator(self, selector: str):
            assert selector == "#nextPage"
            return FakeNextPageLink(self)

        def wait_for_function(
            self, expression: str, arg: int, timeout: int
        ) -> None:
            assert "browsePagesText" in expression
            assert arg == self.current_page
            assert timeout == 60000

    class FakeNextPageLink:
        def __init__(self, page: FakePage):
            self.page = page

        def count(self) -> int:
            return int(self.page.current_page < self.page.total_pages)

        def click(self) -> None:
            self.page.current_page += 1
            self.page.next_clicks += 1

    class FakeBrowser:
        def __init__(self):
            self.pages: list[FakePage] = []
            self.closed = False

        def new_context(self):
            return self

        def new_page(self):
            page = FakePage()
            self.pages.append(page)
            return page

        def close(self) -> None:
            self.closed = True

    class FakePlaywright:
        def __init__(self):
            self.chromium = self
            self.browser = FakeBrowser()

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, _exc_value, _traceback):
            return None

        def launch(self, headless: bool):
            assert headless
            return self.browser

    fake_playwright = FakePlaywright()
    monkeypatch.setattr(
        nrw_analysis,
        "sync_playwright",
        lambda: fake_playwright,
    )
    monkeypatch.setattr(
        nrw_analysis,
        "_wait_for_results",
        lambda _page: None,
    )
    monkeypatch.setattr(
        nrw_analysis,
        "_page_numbers",
        lambda page: (page.current_page, page.total_pages),
    )

    seen = NRWProject(
        "16.11.2026",
        "02.12.2026",
        "Previously seen",
        "Ausschreibung",
        "VgV",
        "Agency",
        "Software",
        "https://example.de/seen",
        "Software",
    )
    fresh = replace(
        seen,
        title="Fresh project",
        keyword="Software",
        url="https://example.de/fresh",
    )
    second_match = replace(fresh, keyword="SBOM", theme="Cybersecurity")

    def extract_projects(page, keyword, _theme):
        projects = {
            ("Software", 1): [seen, fresh],
            ("Software", 2): [],
            ("SBOM", 1): [second_match],
            ("SBOM", 2): [],
        }
        return projects[(keyword, page.current_page)]

    monkeypatch.setattr(
        nrw_analysis,
        "_extract_page_projects",
        extract_projects,
    )
    results = nrw_analysis.search_nrw_projects(
        themes=(NRWTheme("Software", ("Software", "SBOM")),),
        seen_keys={project_identity(seen)},
        published_since=date(2026, 8, 19),
    )

    assert [project.url for project in results] == [
        seen.url,
        fresh.url,
    ]
    assert results[1].keyword == "Software; SBOM"
    assert results[1].theme == "Software; Cybersecurity"
    assert fake_playwright.browser.closed
    assert len(fake_playwright.browser.pages) == 2
    assert [
        (keyword, page_number)
        for page in fake_playwright.browser.pages
        for keyword, page_number, _ in page.visited
    ] == [
        ("Software", 1),
        ("SBOM", 1),
    ]
    assert sum(page.next_clicks for page in fake_playwright.browser.pages) == 2
    assert all(page.closed for page in fake_playwright.browser.pages)
    assert all(
        payload["publicationTypes"] == ["Tender"]
        and payload["contractingRules"] == list(nrw_analysis.CONTRACTING_RULES)
        for page in fake_playwright.browser.pages
        for _, _, payload in page.visited
    )
    output = capsys.readouterr().out
    assert output.count("Fresh project") == 1
    assert (
        f"{nrw_analysis.THEME_COLOR}[Software, Cybersecurity]"
        f"{nrw_analysis.COLOR_RESET} "
        f"{nrw_analysis.KEYWORD_COLOR}Software, SBOM"
        f"{nrw_analysis.COLOR_RESET}"
    ) in output
    assert output.rindex("Monitoring NRW keyword: SBOM") < output.index(
        "unique new NRW result(s)"
    )
    assert "Previously seen" not in output


def test_search_raises_when_portal_does_not_advance_to_the_next_page(
    monkeypatch: pytest.MonkeyPatch,
):
    """@spec REQ-15"""
    class FakeNextPageLink:
        def count(self) -> int:
            return 1

        def click(self) -> None:
            pass

    class FakePage:
        current_page = 1
        total_pages = 2

        def goto(self, url: str, wait_until: str) -> None:
            assert wait_until == "commit"
            parsed = urlsplit(url)
            payload = json.loads(
                base64.urlsafe_b64decode(
                    parsed.fragment + "=" * (-len(parsed.fragment) % 4)
                ).decode("utf-8")
            )
            assert payload["pageNumber"] == "1"

        def locator(self, selector: str):
            assert selector == "#nextPage"
            return FakeNextPageLink()

        def wait_for_function(
            self, expression: str, arg: int, timeout: int
        ) -> None:
            assert "browsePagesText" in expression
            assert arg == 2
            assert timeout == 60000

        def close(self) -> None:
            pass

    class FakeBrowser:
        def __init__(self):
            self.page = FakePage()

        def new_context(self):
            return self

        def new_page(self):
            return self.page

        def close(self) -> None:
            pass

    class FakePlaywright:
        def __init__(self):
            self.chromium = self
            self.browser = FakeBrowser()

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, _exc_value, _traceback):
            return None

        def launch(self, headless: bool):
            assert headless
            return self.browser

    fake_playwright = FakePlaywright()
    monkeypatch.setattr(nrw_analysis, "sync_playwright", lambda: fake_playwright)
    monkeypatch.setattr(nrw_analysis, "_wait_for_results", lambda _page: None)
    monkeypatch.setattr(
        nrw_analysis,
        "_page_numbers",
        lambda page: (page.current_page, page.total_pages),
    )
    monkeypatch.setattr(
        nrw_analysis,
        "_extract_page_projects",
        lambda *_args: [],
    )

    with pytest.raises(
        ValueError,
        match="did not advance to page 2; portal reported 1",
    ):
        nrw_analysis.search_nrw_projects(
            themes=(NRWTheme("Software", ("Software",)),),
            published_since=date(2026, 8, 19),
        )


def test_main_does_not_save_history_if_portal_search_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """@spec REQ-15"""
    history = tmp_path / "seen_nrw.json"
    history.write_text("[]", encoding="utf-8")
    previous_content = history.read_text(encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["analyse.nrw_analysis", "--seen-file", str(history)],
    )
    monkeypatch.setattr(
        nrw_analysis,
        "search_nrw_projects",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("portal unavailable")),
    )

    with pytest.raises(RuntimeError, match="portal unavailable"):
        nrw_analysis.main()

    assert history.read_text(encoding="utf-8") == previous_content
    assert not Path(f"{history}.bk").exists()
