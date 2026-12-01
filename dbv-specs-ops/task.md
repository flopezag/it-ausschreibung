# Project Backlog — Ausschreibungen Monitor

## Project Context

* **Goal:** Find IT-related public procurement opportunities across multiple portals, retain their history, and make new notices reviewable.
* **Current state:** Active development. The main monitor and standalone DTVP, Brandenburg, BW, Berlin, Niedersachsen, NRW, ESA STAR, GIZ, Hessen, Sachsen, and RIB search modules are present; `monitor-all` attempts all twelve sources.
* **Last technical decision:** Keep per-portal histories independent and merge current-run results by normalized title, date, client, and URL.
* **Validation:** RIB and combined-monitor tests: 24 passed. Full suite: 185 passed, 1 pre-existing Brandenburg theme-configuration failure. Changed-file lint reports no errors.
* **Next step:** Resolve the pre-existing Brandenburg theme-configuration test failure.

## Checklist

- [x] Search IT-Ausschreibung by keyword/theme, extract and deduplicate tender URLs.
- [x] Rename the application display name to `Ausschreibungen Monitor` in project metadata, documentation, source headers, and the default scheduled-task label.
- [x] Persist the main monitor's seen URLs in `output/seen_it-ausschreibung.json` by default, retaining support for `SEEN_FILE`/`--seen-file` overrides and `.bk` backups.
- [x] Store all default portal JSON histories and their `.bk` backups in the repository's `output/` directory.
- [x] Report total, new, and already-seen IT-Ausschreibung matches on every monitor run.
- [x] Add `monitor-all` for five portals, four-field cross-source deduplication, and combined current-run CSV output (REQ-10).
- [x] Show matching source, theme, and keyword metadata on each combined CLI result.
- [x] Extract IT-Ausschreibung publication date, deadline, publication type, and public `Auftraggeber` address.
- [x] Export main monitor results to CSV when requested.
- [x] Add standalone DTVP themed/CPV search with publication-date filtering, URL deduplication, persistent history, and optional CSV output.
- [x] Add standalone Brandenburg search with publication-date filtering, URL deduplication, persistent history, and optional CSV output.
- [x] Add standalone GIZ search for AI, Cybersecurity, and Software/data terms, including inclusive date filtering, pagination, persistent history, and optional CSV output.
- [x] Add standalone Baden-Württemberg search using Brandenburg's six themes and exact keyword lists, with active-tender filtering, isolated history, date filtering, pagination, legal-framework export, and optional CSV output (REQ-11).
- [x] Add standalone Berlin announcement search using the BW workflow, independent history, theme/keyword metadata, inclusive date filtering, pagination, and optional CSV export (REQ-12).
- [x] Add standalone Niedersachsen announcement search using the BW theme set, active tender type filter, independent history, pagination, and optional CSV export (REQ-13).
- [x] Implement standalone ESA STAR search using Country `DE`, full live Technology Tree paths, transparent mappings for five screenshot/live discrepancies, per-row reporting, independent history, and optional CSV export (REQ-14).
- [x] Color ESA STAR category and technology-keyword output using the shared terminal colors (REQ-14).
- [x] Implement the standalone NRW Vergabemarktplatz search with Niedersachsen's themes, active tender filtering, independent history, pagination, and optional CSV export (REQ-15).
- [x] Add standalone Hessen search using NRW's exact themes/keywords, deduplicate by detail URL, and retain independent history (REQ-16).
- [x] Expand `monitor-all` to all portal integrations and report/export cross-source unique results while preserving separate histories (REQ-16).
- [x] Apply ESA-style colored attribution and indented result formatting to `search`, `monitor`, `monitor-all`, and all standalone portal analyses; retain unique counts and merged metadata (REQ-17).
- [x] Add Sachsen search with Hessen's themes, inclusive 20 Nov 2026 cutoff, independent new-only history, and `monitor-all` integration (REQ-18).
- [x] Add RIB Tender search with Hessen's themes, all seven screenshot-selected registries, inclusive 20 Nov 2026 cutoff, independent new-only history, CSV export, and `monitor-all` integration (REQ-19).
- [x] Add English ChatGPT phase prompts for Spec, Plan, Build, Test, Simplify, Ship, and optional Maintain.
- [x] Complete initial project specifications, as-is architecture, and project context after owner confirmation.
- [ ] Resolve the pre-existing Brandenburg theme-configuration test failure; latest full run: 184 passed, 1 failed.
- [x] Specify and approve REQ-10: run all five portals together, preserve independent histories, report per-source failures, and merge only exact title/date/client/link matches.
- [ ] Improve CLI help to clearly describe `search`, `monitor`, and `install-task`.
- [ ] Audit all application functions and add a descriptive multi-line docstring following [PEP 257](https://peps.python.org/pep-0257/#multi-line-docstrings).
- [ ] Add focused tests for `analyse.cli.parse_args()` and `analyse.cli.main()`, including empty keywords, invalid JSON, and malformed CSV-style keyword input.
- [ ] Add runtime validation for keyword values accepted by `analyse.browser_search` and `analyse.tasks`.
- [ ] Convert project imports consistently to fully qualified package imports.
- [ ] Replace direct `print()` calls with logging in `analyse.monitor` and `analyse.cli`.
- [ ] Investigate and document the specific Pylance message that needs correction; the original backlog item did not identify its text or location.
- [ ] Define an observable email delivery status before uncommenting send-related tests.
- [ ] Resolve contributor count, author/company attribution, and application license.
- [x] Use the root `CHANGELOG.md` for application release notes; preserve `dbv-specs-ops/CHANGELOG.md`, which documents the bundled framework.
- [ ] Add an IT-Ausschreibung search mode for multiple result pages; assess incremental/date-filtered search to keep large result sets manageable.
- [ ] Consider a dry-run mode that searches without changing seen-history files.
- [ ] Consider configuration for SMTP settings and default history/export paths.
- [ ] Add Windows scheduled-task uninstall support or detect/update an existing task.
- [ ] Add portal integrations: evergabe.de, Bayern, and EU Funding & Tenders.
- [ ] Decide whether packaging (`pyproject.toml`), Docker/portable environment support, or a status endpoint is needed for the intended deployment model; a status endpoint is only applicable if the CLI becomes a resident service.
- [ ] Clarify whether the historic grouped-keyword monitor verification item is fully covered by the current attribution tests and a live run.

## Technical Debt

- Main monitor has email formatting/SMTP utilities but no exposed send outcome; tests for sending are temporarily commented.
- Combined output is current-run only; accumulated all-source history export is not part of REQ-10.
- External portal selectors and search behavior can change without notice.
- Test coverage percentage has not been measured.
- The first `dbv-lint.py` run during adoption reported existing findings; current `--changed` output has no errors and retains a legacy traceability warning for requirements without `@spec` coverage.
- The `check` helper now invokes the all-portal workflow in one command.
- The standalone root `TODO.md` was consolidated into this project backlog; completed historical entries are omitted because current completed work is tracked above.

---

## Context Snapshot

> **Last updated:** 2026-12-01
> **Exact point:** Implemented and validated the approved RIB Tender integration (REQ-19), including live detail-timeout fallback and refreshed history.
> **Decision:** Reuse Hessen's exact themes/keywords and the 20.11.2026 cutoff; enable all seven registries shown, leave contracting-authority and location filters unset, and retain the portal's 30 km radius and default additional options.
> **Validation:** 24 focused tests pass; the full suite has 185 passes and the known unrelated Brandenburg configuration failure. The refreshed independent history contains 43 unique notices with corrected deadline/procedure metadata; lint, compilation, CLI help, shell syntax, and targeted whitespace checks passed.
> **Next action:** Resolve the known Brandenburg test failure (separate backlog item).
