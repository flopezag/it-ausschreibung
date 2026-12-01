from dataclasses import dataclass

from analyse.terminal import (
    COLOR_RESET,
    KEYWORD_COLOR,
    THEME_COLOR,
    print_unique_results,
)


@dataclass(frozen=True)
class PortalNotice:
    title: str
    url: str
    theme: str
    keyword: str
    published: str
    deadline: str
    publication_type: str
    publisher: str
    source: str = ""
    client: str = ""


def test_print_unique_results_includes_merged_attribution_and_portal_fields(
    capsys,
):
    """@spec REQ-17"""
    notice = PortalNotice(
        title="IT security tender",
        url="https://example.test/tender/1",
        theme="Cybersecurity; Software",
        keyword="SIEM; SBOM",
        published="10.11.2026",
        deadline="16.12.2026",
        publication_type="Ausschreibung",
        publisher="Agency",
    )

    print_unique_results("DTVP", [notice])

    output = capsys.readouterr().out
    assert output.count("IT security tender") == 1
    assert (
        f"{THEME_COLOR}[Cybersecurity, Software]{COLOR_RESET} "
        f"{KEYWORD_COLOR}SIEM, SBOM{COLOR_RESET}"
    ) in output
    assert "Date: 10.11.2026" in output
    assert "Deadline: 16.12.2026" in output
    assert "Type/status: Ausschreibung" in output
    assert "Authority/location: Agency" in output
    assert "Results: 1\n  - IT security tender" in output
    assert "    https://example.test/tender/1" in output


def test_print_unique_results_formats_cross_portal_attribution(capsys):
    """@spec REQ-17"""
    notice = PortalNotice(
        title="Shared tender",
        url="https://example.test/tender/2",
        theme="AI; Software",
        keyword="LLM; CMS",
        published="10.11.2026",
        deadline="16.12.2026",
        publication_type="Ausschreibung",
        publisher="",
        source="IT-Ausschreibung; DTVP",
        client="Agency",
    )

    print_unique_results(
        "monitor-all",
        [notice],
        include_source=True,
        heading="\n1 unique current-run notice(s):",
    )

    output = capsys.readouterr().out
    assert "\033[96m[IT-Ausschreibung, DTVP | themes: AI, Software]\033[0m" in output
    assert "\033[93mkeywords: LLM, CMS\033[0m" in output
    assert "Authority/location: Agency" in output
    assert "Results: 1\n  - Shared tender" in output
