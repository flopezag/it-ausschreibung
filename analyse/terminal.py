from __future__ import annotations

from typing import Iterable, Mapping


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


def _display_values(value: str | Iterable[str]) -> str:
    items = value.split(";") if isinstance(value, str) else value
    values = [item.strip() for item in items if item.strip()]
    return ", ".join(values)


def print_unique_results(
    source: str,
    results: Iterable[object],
    *,
    themes_by_url: Mapping[str, Iterable[str]] | None = None,
    keywords_by_url: Mapping[str, Iterable[str]] | None = None,
    include_source: bool = False,
    heading: str | None = None,
) -> None:
    """Print formatted unique results after searches finish. @spec REQ-17"""
    records = list(results)
    print(heading or f"\n{len(records)} unique new {source} result(s):")
    for record in records:
        title = _record_text(record, "title")
        url = _record_text(record, "url")
        theme_values = (
            themes_by_url.get(url, ())
            if themes_by_url is not None
            else _record_text(record, "theme", "category")
        )
        keyword_values = (
            keywords_by_url.get(url, ())
            if keywords_by_url is not None
            else _record_text(record, "keyword", "technology_keyword")
        )
        themes = _display_values(theme_values)
        keywords = _display_values(keyword_values)
        labels: list[str] = []
        if include_source:
            sources = _display_values(_record_text(record, "source"))
            if sources:
                labels.append(sources)
        if themes:
            labels.append(f"themes: {themes}" if include_source else themes)
        if not labels:
            labels.append(source)
        keyword_label = f"keywords: {keywords}" if include_source else keywords
        attribution = " | ".join(labels)
        keyword_part = (
            f" {KEYWORD_COLOR}{keyword_label}{COLOR_RESET}" if keyword_label else ""
        )
        print(f"\n{THEME_COLOR}[{attribution}]{COLOR_RESET}{keyword_part}")
        detail_fields = (
            (("published", "announcement_date"), "Date"),
            (("deadline",), "Deadline"),
            (("publication_type", "procedure", "status"), "Type/status"),
            (("publisher", "location", "client"), "Authority/location"),
            (("tender_number", "tender_action_number"), "Tender"),
            (("contracting_rule", "legal_framework"), "Rules"),
            (("technology_tree_path",), "ESA tree path"),
            (("selected_tree_path",), "Selected ESA path"),
        )
        for attributes, label in detail_fields:
            value = _record_text(record, *attributes)
            if value:
                print(f"  {label}: {value}")

        print("  Results: 1")
        if title:
            print(f"  - {title}")
        if url:
            print(f"    {url}")
