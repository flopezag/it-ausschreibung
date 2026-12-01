from __future__ import annotations

import csv
import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

import analyse.hessen_analysis as hessen_analysis
import analyse.rib_analysis as rib_analysis
from analyse.rib_analysis import (
    DEFAULT_PUBLISHED_SINCE,
    REGISTRIES,
    RIBProject,
    _collect_keyword_projects,
    _configure_page,
    _date_is_in_window,
    _enrich_project,
    _parse_publication_date,
    load_seen_projects,
    merge_project,
    parse_project_card,
    project_identity,
    save_projects_csv,
    save_seen_projects,
)


def _project(
    title: str = "RIB IT tender",
    published: str = "20.11.2026",
    keyword: str = "Datenanalyse",
    theme: str = "AI",
    url: str = "https://www.myorder.rib.de/public/publications/12345",
) -> RIBProject:
    """Create a representative RIB result for focused tests.

    The defaults reflect the inclusive cutoff and public detail-link format.
    """
    return RIBProject(
        published=published,
        deadline="12.12.2026 10:00",
        title=title,
        publisher="Stadtverwaltung",
        publication_type="Open procedure",
        legal_framework="VgV",
        location="Berlin",
        description="IT services",
        keyword=keyword,
        url=url,
        theme=theme,
    )


def _card(title: str, published: str, index: int) -> dict[str, object]:
    """Build a scraped card mapping with the fields required by the parser.

    The generated URL follows the live public detail route.
    """
    return {
        "title": title,
        "published": published,
        "href": f"/public/publications/{index}",
        "deadline": "",
        "publisher": "Public authority",
        "publication_type": "",
        "legal_framework": "",
        "location": "",
        "description": "",
    }


def test_rib_themes_reuse_the_exact_hessen_keyword_configuration():
    """Verify RIB uses Hessen's complete keyword configuration.

    The integration must not drift into a separately-maintained keyword list.
    @spec REQ-19
    """
    assert rib_analysis.THEMES == hessen_analysis.THEMES


def test_registry_configuration_matches_the_seven_screenshot_labels():
    """Verify every selected RIB registry and its expected visible label.

    Numeric input identifiers must remain tied to the correct platform names.
    @spec REQ-19
    """
    assert REGISTRIES == {
        "1": "Vergabeplattform Bayern",
        "2": "Vergabeplattform Berlin",
        "5": "Vergabeplattform Wuppertal",
        "4": "Vergabeplattform Stuttgart",
        "101": "Vergabeplattform Hannover",
        "7": "Vergabeplattform der GMSH",
        "3": "RIB eVergabe",
    }
    assert len(REGISTRIES) == 7


def test_configure_page_enables_registries_and_preserves_search_defaults():
    """Verify the form has all registries enabled and screenshot defaults intact.

    Location stays empty, radius remains 30 km, and award search is untouched.
    @spec REQ-19
    """
    class FakeLocator:
        def __init__(self, selector: str):
            self.selector = selector

        def evaluate(self, _expression: str, expected_label=None):
            if self.selector.startswith('input[type="checkbox"]'):
                registry_id = self.selector.split('id="')[1].split('"')[0]
                assert expected_label["expectedLabel"] == REGISTRIES[registry_id]
                assert expected_label["allLabels"] == list(REGISTRIES.values())
                return {"checked": True, "hiddenValue": "1"}
            if "location" in self.selector:
                return ""
            if "radius" in self.selector:
                return "30"
            raise AssertionError(f"Unexpected selector: {self.selector}")

        def inner_text(self):
            return "Sorting: Publikationsdatum descending"

    class FakePage:
        def locator(self, selector: str):
            if selector == "body":
                return FakeLocator(selector)
            return FakeLocator(selector)

    _configure_page(FakePage())


def test_parse_publication_date_accepts_german_english_and_numeric_values():
    """Normalize supported localized RIB date strings.

    The inclusive cutoff must compare dates independent of display language.
    @spec REQ-19
    """
    assert _parse_publication_date("20.11.2026") == date(2026, 11, 20)
    assert _parse_publication_date("20 Nov 2026") == date(2026, 11, 20)
    assert _parse_publication_date("20. November 2026") == date(2026, 11, 20)
    assert _parse_publication_date("Nov 20, 2026") == date(2026, 11, 20)


def test_parse_project_card_normalizes_date_and_validates_public_detail_url():
    """Extract the card fields and reject non-public or absent detail links.

    Detail links form the independent history key.
    @spec REQ-19
    """
    project = parse_project_card(
        {
            "title": "  Procurement of IT services ",
            "published": "20. November 2026",
            "href": "/public/publications/9876",
            "deadline": "12.12.2026 10:00",
            "publisher": "City",
            "publication_type": "Open",
            "legal_framework": "VgV",
            "location": "Berlin",
            "description": "IT support",
        },
        "IT services",
        "Software",
    )

    assert project == RIBProject(
        published="20.11.2026",
        deadline="12.12.2026 10:00",
        title="Procurement of IT services",
        publisher="City",
        publication_type="Open",
        legal_framework="VgV",
        location="Berlin",
        description="IT support",
        keyword="IT services",
        url="https://www.myorder.rib.de/public/publications/9876",
        theme="Software",
    )
    with pytest.raises(ValueError, match="no public detail URL"):
        parse_project_card(
            {"title": "No link", "published": "20.11.2026", "href": None},
            "term",
        )
    with pytest.raises(ValueError, match="no public detail URL"):
        parse_project_card(
            {
                "title": "External",
                "published": "20.11.2026",
                "href": "https://example.com/public/publications/9876",
            },
            "term",
        )


def test_date_filter_is_inclusive_and_rejects_malformed_values():
    """Include the exact cutoff date and fail on an unreadable publication date.

    Invalid dates are not treated as either new or old.
    @spec REQ-19
    """
    cutoff = date(2026, 11, 20)
    assert _date_is_in_window(_project(), cutoff)
    assert not _date_is_in_window(
        _project(published="19.11.2026"),
        cutoff,
    )
    with pytest.raises(ValueError, match="Cannot parse RIB publication date"):
        _date_is_in_window(_project(published="not a date"), cutoff)


def test_merge_project_combines_keywords_and_themes_by_detail_url():
    """Merge matching keyword results once and preserve all attribution.

    The public detail URL is the stable identity even when title metadata varies.
    @spec REQ-19
    """
    projects: dict[str, RIBProject] = {}
    first = _project(keyword="Datenanalyse", theme="AI")
    second = replace(
        first,
        deadline="07.01.2027 09:00",
        publication_type="Verhandlungsverfahren",
        keyword="Softwaretest",
        theme="Software",
    )

    merge_project(projects, first)
    merge_project(projects, second)

    assert len(projects) == 1
    assert projects[project_identity(first)].keyword == "Datenanalyse; Softwaretest"
    assert projects[project_identity(first)].theme == "AI; Software"
    assert projects[project_identity(first)].deadline == "07.01.2027 09:00"
    assert (
        projects[project_identity(first)].publication_type
        == "Verhandlungsverfahren"
    )


def test_scroll_collects_twenty_card_batches_and_stops_at_cutoff():
    """Load another 20-card batch, include the boundary date, then stop.

    Results older than the cutoff are excluded even when the portal has more.
    @spec REQ-19
    """
    class FakeLocator:
        def __init__(self, page, selector: str):
            self.page = page
            self.selector = selector

        def evaluate_all(self, _expression: str):
            return self.page.batches[self.page.batch_index]

        def count(self):
            return len(self.page.batches[self.page.batch_index])

    class FakeBody:
        def inner_text(self):
            return "hit: 60\nSorting: Publikationsdatum descending"

    class FakePage:
        def __init__(self):
            first = [
                _card(
                    f"First batch {index}",
                    (date(2026, 12, 10) - timedelta(days=index)).strftime(
                        "%d.%m.%Y"
                    ),
                    index,
                )
                for index in range(20)
            ]
            second = [
                _card(
                    f"Second batch {index}",
                    date(2026, 11, 20 - index).strftime("%d.%m.%Y"),
                    index + 20,
                )
                for index in range(20)
            ]
            third = [
                _card(f"Third batch {index}", "01.11.2026", index + 40)
                for index in range(20)
            ]
            self.batches = [first, first + second, first + second + third]
            self.batch_index = 0
            self.scroll_count = 0

        def locator(self, selector: str):
            if selector == "body":
                return FakeBody()
            return FakeLocator(self, selector)

        def evaluate(self, _expression: str):
            self.scroll_count += 1
            self.batch_index = min(self.batch_index + 1, len(self.batches) - 1)

        def wait_for_timeout(self, _milliseconds: int):
            pass

    page = FakePage()
    projects = _collect_keyword_projects(
        page,
        "Datenanalyse",
        "AI",
        date(2026, 11, 20),
    )

    assert page.scroll_count == 1
    assert len(projects) == 21
    assert projects[-1].published == "20.11.2026"
    assert all(
        _parse_publication_date(project.published) >= date(2026, 11, 20)
        for project in projects
    )


def test_scroll_failure_before_cutoff_is_reported():
    """Raise rather than silently accepting an incomplete RIB listing.

    A stalled scroll before the cutoff would otherwise omit matching tenders.
    @spec REQ-19
    """
    class FakeLocator:
        def evaluate_all(self, _expression: str):
            return [
                _card(
                    f"Current result {index}",
                    "25.11.2026",
                    index,
                )
                for index in range(20)
            ]

        def count(self):
            return 20

    class FakeBody:
        def inner_text(self):
            return "hit: 40\nSorting: Publikationsdatum descending"

    class FakePage:
        def locator(self, selector: str):
            if selector == "body":
                return FakeBody()
            return FakeLocator()

        def evaluate(self, _expression: str):
            pass

        def wait_for_timeout(self, _milliseconds: int):
            pass

    with pytest.raises(RuntimeError, match="infinite scroll stopped at 20 of 40"):
        _collect_keyword_projects(
            FakePage(),
            "Datenanalyse",
            "AI",
            date(2026, 11, 20),
        )


def test_detail_page_enrichment_overrides_listing_metadata():
    """Read RIB detail-page authority, deadline, place, and procedure fields.

    Missing detail values leave the listing card's existing data intact.
    @spec REQ-19
    """
    class FakeBody:
        def inner_text(self):
            return (
                "Contracting authority\nCity of Berlin\n"
                "Application deadline\n07.01.2027 09:00\n"
                "Expiration time\nAWARD PERIOD\n06.04.2027\n"
                "Execution place\nBerlin\nTender procedures\n"
                "Verhandlungsverfahren mit Teilnahmewettbewerb\n"
                "Regulation\nVgV\nBrief description\nIT services"
            )

    class FakePage:
        def __init__(self):
            self.url = ""
            self.detail_ready = False

        def goto(self, url: str, wait_until: str, timeout: int):
            assert wait_until == "commit"
            assert timeout == 10000
            self.url = url

        def wait_for_function(self, expression: str, timeout: int):
            assert "DATES AND DEADLINES" in expression
            assert timeout == 10000
            self.detail_ready = True

        def locator(self, _selector: str):
            assert self.detail_ready
            return FakeBody()

    project = _project()
    enriched = _enrich_project(FakePage(), project)

    assert enriched.publisher == "City of Berlin"
    assert enriched.deadline == "07.01.2027 09:00"
    assert enriched.location == "Berlin"
    assert (
        enriched.publication_type
        == "Verhandlungsverfahren mit Teilnahmewettbewerb"
    )
    assert enriched.legal_framework == "VgV"
    assert enriched.description == "IT services"


def test_load_history_cleans_the_award_period_placeholder(tmp_path):
    """Remove a portal heading that was mistaken for a deadline in old data.

    Corrected live results can replace the affected saved detail fields.
    @spec REQ-19
    """
    path = tmp_path / "seen_rib.json"
    project = replace(_project(), deadline="AWARD PERIOD")
    path.write_text(
        json.dumps(
            [
                {
                    "published": project.published,
                    "deadline": project.deadline,
                    "title": project.title,
                    "publisher": project.publisher,
                    "publication_type": project.publication_type,
                    "legal_framework": project.legal_framework,
                    "location": project.location,
                    "description": project.description,
                    "keyword": project.keyword,
                    "url": project.url,
                    "theme": project.theme,
                }
            ]
        ),
        encoding="utf-8",
    )

    assert load_seen_projects(path)[0].deadline == ""


def test_detail_enrichment_does_not_report_award_period_as_deadline():
    """Keep an award-period heading out of the deadline field.

    The portal can show a future award date beneath the `AWARD PERIOD` label.
    @spec REQ-19
    """
    class FakeBody:
        def inner_text(self):
            return "Expiration time\nAWARD PERIOD\n06.04.2027"

    class FakePage:
        def __init__(self):
            self.detail_ready = False

        def goto(self, _url: str, wait_until: str, timeout: int):
            assert wait_until == "commit"
            assert timeout == 10000

        def wait_for_function(self, expression: str, timeout: int):
            assert "DATES AND DEADLINES" in expression
            assert timeout == 10000
            self.detail_ready = True

        def locator(self, _selector: str):
            assert self.detail_ready
            return FakeBody()

    project = replace(_project(), deadline="AWARD PERIOD")

    assert _enrich_project(FakePage(), project).deadline == ""


def test_detail_navigation_timeout_falls_back_to_listing_and_warns(
    monkeypatch, capsys
):
    """Keep the search usable when optional RIB detail navigation stalls.

    The timeout is visible, and valid listing metadata is retained.
    @spec REQ-19
    """
    class FakePage:
        def goto(self, _url: str, wait_until: str, timeout: int):
            assert wait_until == "commit"
            assert timeout == 10000
            raise rib_analysis.PlaywrightTimeoutError("detail request stalled")

    project = replace(_project(), deadline="APPLICATION")
    enriched = _enrich_project(FakePage(), project)

    assert enriched.deadline == ""
    assert enriched.title == project.title
    assert enriched.publisher == project.publisher
    assert "Warning: RIB detail metadata timed out" in capsys.readouterr().out


def test_history_roundtrip_merges_and_backs_up_changes(tmp_path):
    """Persist unique RIB history and back up changed JSON.

    Reloading the history must preserve every matched theme and keyword.
    @spec REQ-08, REQ-19
    """
    seen_file = tmp_path / "seen_rib.json"
    first = _project()
    second = replace(first, keyword="Softwaretest", theme="Software")

    save_seen_projects([first], seen_file)
    original = seen_file.read_text(encoding="utf-8")
    save_seen_projects([first, second], seen_file)

    loaded = load_seen_projects(seen_file)
    assert len(loaded) == 1
    assert loaded[0].keyword == "Datenanalyse; Softwaretest"
    assert loaded[0].theme == "AI; Software"
    assert Path(f"{seen_file}.bk").read_text(encoding="utf-8") == original
    assert json.loads(seen_file.read_text(encoding="utf-8"))[0]["url"] == first.url


def test_csv_export_contains_rib_fields(tmp_path):
    """Export all required listing and detail metadata to CSV.

    CSV output contains one row per accumulated unique detail URL.
    @spec REQ-19
    """
    output = tmp_path / "rib.csv"
    project = _project()

    save_projects_csv([project], output)

    with output.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert rows == [
        {
            "published": project.published,
            "deadline": project.deadline,
            "title": project.title,
            "publisher": project.publisher,
            "publication_type": project.publication_type,
            "legal_framework": project.legal_framework,
            "location": project.location,
            "description": project.description,
            "theme": project.theme,
            "keyword": project.keyword,
            "url": project.url,
        }
    ]


def test_cli_shows_only_new_unique_results_and_saves_full_history(
    tmp_path, monkeypatch, capsys
):
    """Run the standalone CLI with isolated history and optional CSV.

    Previously seen results are retained in storage but not repeated in output.
    @spec REQ-19
    """
    seen_file = tmp_path / "seen_rib.json"
    csv_file = tmp_path / "rib.csv"
    already_seen = _project(title="Known tender")
    new_project = _project(
        title="New tender",
        keyword="Softwaretest",
        theme="Software",
        url="https://www.myorder.rib.de/public/publications/45678",
    )
    save_seen_projects([already_seen], seen_file)
    monkeypatch.setattr(
        "sys.argv",
        [
            "rib_analysis.py",
            "--seen-file",
            str(seen_file),
            "--csv-file",
            str(csv_file),
            "--published-since",
            "2026-11-21",
        ],
    )
    calls = {}

    def search_rib_projects(headless: bool, published_since: date):
        """Record CLI search options and return controlled test results.

        Duplicate and already-seen records exercise the new-only output path.
        """
        calls.update(headless=headless, published_since=published_since)
        return [already_seen, new_project, new_project]

    monkeypatch.setattr(rib_analysis, "search_rib_projects", search_rib_projects)

    rib_analysis.main()

    output = capsys.readouterr().out
    assert calls == {"headless": True, "published_since": date(2026, 11, 21)}
    assert "1 unique new RIB result(s):" in output
    assert "New tender" in output
    assert "Known tender" not in output
    with csv_file.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert [row["title"] for row in rows] == ["Known tender", "New tender"]
    assert DEFAULT_PUBLISHED_SINCE == date(2026, 11, 20)
