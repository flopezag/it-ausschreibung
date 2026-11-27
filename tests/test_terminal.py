from dataclasses import dataclass

from analyse.terminal import print_unique_results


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
        "[DTVP | themes: Cybersecurity, Software | "
        "keywords: SIEM, SBOM]"
    ) in output
    assert "Date: 10.11.2026" in output
    assert "Deadline: 16.12.2026" in output
    assert "Type/status: Ausschreibung" in output
    assert "Authority/location: Agency" in output
    assert "https://example.test/tender/1" in output
