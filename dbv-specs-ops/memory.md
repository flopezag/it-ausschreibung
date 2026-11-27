# Project Memory — Ausschreibungen Monitor

## Active Context

- **NRW scope:** Implemented as a standalone monitor using Niedersachsen's six themes, active tenders, and independent `output/seen_nrw.json`; also included in `monitor-all`. A live `Software` query returned 64 notices; the result table exposed publication date, deadline, title, rule/type, publisher, and public detail URLs.
- **NRW live check:** The loading state was transient. The portal returned 1,411 unfiltered notices and 64 matches for `Software`; a zero-match result for `Datenanalyse` was rendered successfully.
- **Development state:** Python CLI that searches public procurement portals. The main IT-Ausschreibung search and standalone DTVP, Brandenburg, BW, Berlin, Niedersachsen, NRW, ESA STAR, GIZ, and Hessen modules are present.
- **Standalone result output:** REQ-17 has been approved and implemented: individual portals defer tender details until searches finish, then show unique new matches with merged attribution. The known Brandenburg keyword-configuration mismatch remains unrelated.
- **Immediate focus:** Default portal JSON histories and `.bk` backups now live under repository-root `output/`; configurable `--seen-file` paths and scheduled CSV output are unchanged.
- **Validation:** REQ-17 focused tests: 132 passed with the known Brandenburg configuration mismatch deselected; full suite: 155 passed and one pre-existing Brandenburg configuration failure. Lint still reports three pre-existing return-placement errors in Brandenburg, DTVP, and GIZ.
- **Owner-confirmed adoption baseline:** Python/Playwright/Chromium/pytest, local JSON history, optional CSV output, English SDD documentation, no integrated desktop AI, and no agent-facing web API.
- **Still unspecified:** Contributor count, author/company attribution, and the application's license.

## Technical Decision Log

- **2026-10-23 — Separate portal modules [INFERRED]:** Keep portal-specific selectors, parsing, date filtering, and history in independent modules because each procurement portal has a distinct search interface.
- **2026-10-23 — Local history [INFERRED]:** Use per-portal JSON files and optional CSV exports; the project has no database or hosted backend.
- **2026-10-23 — Browser automation [INFERRED]:** Use Playwright/Chromium for the interactive procurement portals.
- **2026-10-23 — Preserve framework changelog [CONFIRMED by repository evidence]:** `dbv-specs-ops/CHANGELOG.md` identifies itself as the changelog for dbv-specs-ops. Do not add application release entries there. The project owner must decide the product changelog location.
- **2026-11-11 — Combined portal result identity [CONFIRMED]:** The combined CLI searches all five configured portals and merges results only when normalized title, publication date, client, and URL match; source names and keyword/theme metadata remain visible. For IT-Ausschreibung, use the public `Auftraggeber` address as client data when the organization name is unavailable.
- **2026-11-13 — Berlin announcement fields [CONFIRMED]:** The Berlin listing exposes an execution location rather than a named contracting authority in its cards; retain it as `location`. Keep the Berlin module and `output/seen_berlin.json` independent and do not add it to the five-source `monitor-all` flow.
- **2026-11-13 — Niedersachsen tender scope [CONFIRMED]:** Select the `Tender` publication category and exclude `ExAnte`/`ExPost`. Result rows can display `Ausschreibung` or `TNW`; retain those displayed values and the separate contracting rule. Keep history in `output/seen_niedersachsen.json` and do not add it to `monitor-all`.
- **2026-11-13 — ESA STAR path reconciliation [CONFIRMED]:** Use the live ESA Technology Keywords tree as the selector when it differs from the supplied screenshot. Preserve and report both the original row path and the exact selected live path; keep all 32 row/category associations and query each unique live path once. Do not impose an additional date cutoff.
- **2026-11-13 — Product name [CONFIRMED]:** Use `Ausschreibungen Monitor` as the application display name and default Windows scheduled-task name. Preserve portal names, module names, data filenames, and the repository path.
- **2026-11-13 — Output location [CONFIRMED]:** Store default portal history JSON and its `.bk` backup in repository-root `output/`; keep configurable `--seen-file` overrides and framework/configuration JSON in their existing locations.

- **2026-11-26 — Combined monitor scope [CONFIRMED]:** The owner requested Hessen as a standalone search and confirmed that `monitor-all` must include every existing portal integration plus Hessen. Preserve each portal's independent history and standalone command; merge only by the existing four-field combined identity.
- **2026-11-26 — Standalone result output [CONFIRMED]:** The owner requested each standalone portal analysis to display only unique new tenders after all keyword/path searches. Keep progress output, merge matching attribution, preserve per-portal history/CSV, and retain ESA STAR per-path counts.

## Lessons Learned

- NRW search results render asynchronously through a JSON endpoint. Wait for the result-count heading and pagination before parsing; the listing exposes dates, title, rule/type, publisher, and public `projectForwarding.do` links.
- Extract NRW result rows in one `evaluate_all` snapshot rather than reading a list of lazy cell locators one by one; async page refreshes can invalidate later cell locators and cause Playwright timeouts.
- NRW pagination must use the in-page `#nextPage` control: requesting page 2 in a fresh URL can return page 1. Wait for and verify the page counter before extracting the next page.
- Give each NRW keyword a fresh page. Reusing the SPA can leave the prior keyword's page counter visible while the next JSON search is loading, causing an initial-page check to report an old page such as 16.
- The NRW document can stall before `DOMContentLoaded`; use Playwright's `commit` navigation milestone, then wait for the portal's result heading and pagination before parsing.
- Live check on 2026-11-17: the project WSL environment timed out navigating to NRW and could not connect with `curl`, while WSL requests to Niedersachsen and `example.com` succeeded. Treat this as NRW-host connectivity, not evidence to extend the Playwright timeout.
- The application has email-body formatting and SMTP utility code, but current monitor behavior does not provide a result indicating whether an email was sent. The send-related tests remain commented until the observable status is designed.
- Portal keyword full-text search can be noisy. A title match alone is not proof that the tender's full scope is relevant.
- The BW results page contains a hidden responsive detail table as well as the visible listing. Extraction must scope to `table.tableHorizontalHeader` so hidden detail rows are not mistaken for notices.
- Berlin's listing cards expose `Online seit`, procedure, execution location, deadline, and an external `data-href` on the details button; pagination uses a `start` query parameter.
- Niedersachsen's active `Tender` filter returns both rows labeled `Ausschreibung` and `TNW`. Pagination submits through `.browseForward` to a separate results endpoint while preserving form state; wait for its page counter to advance.
- Hessen's public search accepts `Searchkey` and exposes title, tender number, type, authority, deadline, and detail URL; neither its listing nor public detail page exposes publication date, so leave that field empty.
- The local repository may contain unrelated uncommitted changes. Inspect and preserve them; do not revert without explicit direction.

## 🚫 Rejection Memory

- No implementation approaches have been tested and rejected for this application yet.

## Relationship Map

- `analyse.py` → `analyse.cli` → `analyse.browser_search` for the main search command.
- `analyse.cli` → `analyse.monitor` → `analyse.storage` for new-tender detection and history persistence.
- `analyse.monitor` formats email content; `analyse.mailer` provides SMTP sending but delivery status is not exposed by the monitor.
- `analyse.cli` → `analyse.combined_monitor` → each portal's structured search/history functions for the one-command all-portal workflow.
- `analyse.tasks` creates a Windows Task Scheduler invocation of the main CLI.
- `analyse.dtvp_analysis`, `analyse.brandenburg_analysis`, `analyse.bw_analysis`, `analyse.berlin_analysis`, `analyse.niedersachsen_analysis`, `analyse.nrw_analysis`, and `analyse.giz_analysis` are independent portal-specific searchers, with local history and optional CSV output.
- `tests/` contains unit tests for the main monitor and each standalone portal module.
