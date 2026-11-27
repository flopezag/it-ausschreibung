from __future__ import annotations

from typing import Iterable


THEME_COLOR = "\033[96m"
KEYWORD_COLOR = "\033[93m"
COLOR_RESET = "\033[0m"


def _record_text(record: object, *attributes: str) -> str:
    value = ""
    for attribute in attributes:
        candidate = getattr(record, attribute, "")
        if isinstance(candidate, str) and candidate.strip():
            value = candidate.strip()
            break
    return value


def _display_values(value: str) -> str:
    values = [item.strip() for item in value.split(";") if item.strip()]
    result = ", ".join(values)
    return result


def print_unique_results(source: str, results: Iterable[object]) -> None:
    """Print unique new portal results after all searches finish. @spec REQ-17"""
    records = list(results)
    print(f"\n{len(records)} unique new {source} result(s):")
    for record in records:
        title = _record_text(record, "title")
        themes = _display_values(_record_text(record, "theme", "category"))
        keywords = _display_values(
            _record_text(record, "keyword", "technology_keyword")
        )
        matches = [source]
        if themes:
            matches.append(f"themes: {themes}")
        if keywords:
            matches.append(f"keywords: {keywords}")
        print(f"- [{' | '.join(matches)}] {title}")

        details = []
        detail_fields = (
            (("published", "announcement_date"), "Date"),
            (("deadline",), "Deadline"),
            (("publication_type", "procedure", "status"), "Type/status"),
            (("publisher", "location"), "Authority/location"),
            (("tender_number", "tender_action_number"), "Tender"),
            (("contracting_rule", "legal_framework"), "Rules"),
            (("technology_tree_path",), "ESA tree path"),
            (("selected_tree_path",), "Selected ESA path"),
        )
        for attributes, label in detail_fields:
            value = _record_text(record, *attributes)
            if value:
                details.append(f"{label}: {value}")
        if details:
            print(f"  {' | '.join(details)}")

        url = _record_text(record, "url")
        if url:
            print(f"  {url}")
