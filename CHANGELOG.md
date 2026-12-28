# Changelog

## Unreleased

### Improvements & fixes

- Search queries now understand `lang:` and `ext:` qualifiers, normalize `PT` / `por` to Portuguese, and scan up to 10 filtered pages (enough for the reported six-page case).

## v2.0.3

[Full release notes](docs/releases/v2.0.3.md)

### Improvements & fixes

- **Restored the cover preview**, which v2.0.2 broke: the image fetch used a response form Calibre's browser does not support, so every book showed "No Cover Available".
- Raised the cover timeouts so mirrors answering in 5–14 seconds still show their cover.
- Added an offline regression test for the cover fetch (suite: 12/12).

## v2.0.2

[Full release notes](docs/releases/v2.0.2.md)

### Improvements & fixes

- **CSV import works without a status column:** lists with only title/author/ISBN now import instead of silently loading zero books, and ISBNs are detected even when a cell directly abuts the number.
- **Closing the window during a download** no longer leaves a background worker behind that can open an invisible prompt.
- **Retry Failed** refuses while a download is running instead of marking rows queued with nothing to download them.
- **Download Selected** on books already downloaded now says so instead of reporting that all downloads failed.
- **Failed downloads report the real error** in the log instead of always "Could not resolve download links".
- **Mirrors found on open-slum.org** are offered for confirmation instead of being added to your mirror list automatically.
- **Large CSV imports** check the library once per book instead of twice, so the dialog stays responsive.
- **Preferences written by download threads** are applied on the UI thread, avoiding a rare crash in the config writer.
- **Leaner code:** shared widgets moved out of `dialog.py` into `ui_widgets.py`, an unused Designer form removed, and one place now owns each button style and the version banner.

## v2.0.1

[Full release notes](docs/releases/v2.0.1.md)

### Improvements & fixes

- Fixed a `RuntimeError` on window resize after an in-window completion prompt closed — the deleted overlay reference is now cleared.

## v2.0 "Negasonic Teenage Warhead ☢️"

[Full release notes](docs/releases/v2.0.md)

### New features

- **One Downloads view:** the separate Queued segment is gone. Books waiting to start now appear in the Downloading view, counted together with active downloads.
- **Popups open in front:** click-triggered dialogs raise themselves; completion messages and prompts render in-window so they cannot open behind the plugin on Wayland.

### Improvements & fixes

- **Bookracy removed:** the service no longer resolves, so the Bookracy backend, dual-engine failover, and "Retry with Bookracy" action are gone. LibGen search and downloads are unaffected.
- **Download integrity:** temp-file writes with size verification, atomic destination reservation, and restored TLS certificate verification.
- **Queue and worker reliability:** crashed workers always emit `all_done`, "Download Selected" respects the selection, hidden rows are skipped, and auto-retry is capped at two passes.
- **Import fixes:** CSV importer handles UTF-16, hyphenated ISBNs, and unusual delimiters without clobbering Hardcover preferences; summaries count only books actually added.
- **Search and mirrors:** concurrent-search guard, sanitized mirror extensions, async pings, plus fixes for stale `first_link`, language resets, and queue totals after single removals.
- **Cleanup:** removed the dead `hardcover.py` module and its unused preferences.

## v1.90b "Ducky"

[Full release notes](docs/releases/v1.90b.md)

### New features

- **Copy Diagnostics:** One-click button in the Mirrors and Queue tabs copies your OS, Calibre version, mirror latencies, and session log for bug reports.
- **Cleaner queue view:** The live activity log is hidden by default; triple-click (or right-click) the version badge to reveal it and the animations.

### Improvements & fixes

- Download summaries now report only the CDNs used in that download, not speed data from earlier sessions.
- Removed the dead `libgen.me` mirror so automatic mirror selection never routes searches to an empty page.
- Fixed a dual-engine crash caused by duplicate arguments during failover downloads.
- Fixed a search-queue race that made progress counters jump or skip numbers.
- Latency pings no longer switch the working primary mirror mid-session.
- Simplified the dialog by removing the duplicate Bookracy retry, the fake download pause, and redundant sort buttons.

## [v1.80b-rc1 "Mithrandir"] - 2026-10-28

### Community
- 💬 **Telegram Group:** [Join @devvdump on Telegram](https://t.me/devvdump)

### Highlights & Modular Architecture
- **Modularized Subdialog Architecture**: Extracted `CsvImportDialog` into `csv_importer.py` and `ReviewImportDialog` into `review_dialog.py`, purging over 580 lines of inline clutter, dead progress delegates, and obsolete imports from `dialog.py`.
- **Decoupled Backend Providers**: Fully isolated `BookracyProvider` with native JSON parsing and direct MD5/title fallback methods; `DualEngineProvider` cleanly coordinates failover without duplicate fallback inquiries.
- **Queue Batch Operations**: Added batch `extend` and `remove_indices` to `QueueManager`, reducing bulk queue staging from $O(N \cdot M)$ table redraws to $O(N+M)$ with a single clean refresh.
- **Resumable Search Queue Pause**: Pausing a search queue run now retains and evicts completed records, allowing pause and resume without re-querying finished titles.
- **Strict Backend Mirror Isolation**: Restored strict mirror pool isolation (`bookracy` mode returns only the Bookracy API; `libgen` excludes Bookracy; `dual` combines both) and re-added the Active API Backend dropdown to Preferences.
- **Packaging Integrity**: Added `csv_importer.py` and `review_dialog.py` to plugin build sources and added guarded dual-mode imports in `ui.py`.

## [v1.70b] (Beta API Backend Edition)

### Fixes
- **Startup Crash Fix:** Load-time `ImportError` (missing backend API after a merge) resolved — plugin now loads and registers the toolbar button in Calibre.

### Highlights
- **Bookracy Search Provider:** Added support for https://bookracy.com as an optional source queried concurrently with LibGen mirrors.
- **Dual-Stage Failover Retry:** When all LibGen mirrors fail to download a book, automatically queries Bookracy with exact MD5 match first, then falls back to Title + Author query with format matching.
- **"Retry with Bookracy" Queue Action:** Instant one-click button in the Queue tab to retry failed or pending downloads directly through Bookracy.
- **Live "Bookracy Fallback" Toggle:** Checkbox directly in the Queue toolbar to toggle automatic Bookracy failover on the fly.
- **Isolated Settings Section:** Standalone "Bookracy Provider & Fallback" group box in Preferences to keep Bookracy configuration strictly separated from LibGen mirrors.

## [v1.50] - 2026-09-15

### Highlights
- **Hardcover Reading Lists:** Sync "Want to Read" and custom shelves straight into your download queue with automatic duplicate detection.
- **Search Existing Library Books:** Highlight books in Calibre and batch-search working mirrors without manual typing.
- **Optimized Download Speeds:** 512 KB streaming buffers, smart connection limits, and automatic Cloudflare 503 bypasses for reliable transfers.
- **Modernized UI & Live Metrics:** Real-time speed tiers, exact MB transferred, ETA countdowns, and movable tabs.
- **Instant Mirror Failover:** Automatic fallback to fastest responsive mirrors with live latency indicators.

### Community & Discussion
- 💬 **Discord:** [Join the Discord Community](https://discord.gg/x2cZK7MT)
- 🤖 **Reddit:** [r/booksdev](https://reddit.com/r/booksdev)

### Detailed Changes
- **Hardcover Reading List & Shelf Downloader:** Directly sync personal reading lists and shelves ("Want to Read", "Currently Reading", custom lists) via Hardcover.app API token. Includes automatic skipping of books already in your Calibre library, ISBN matching, and one-click queue staging.
- **Search Selected Calibre Book Records:** Select one or multiple books in your Calibre library and click "Search Record(s)" to initiate an automated serialized search queue across mirrors without typing queries.
- **Configurable Download Concurrency & 512 KB Buffer:** New UI spinbox for concurrent file downloads (1–4), defaulted to 1 to maximize bandwidth concentration and defeat CDN rate-limiting, backed by quadrupled 512 KB transfer buffers.
- **Streamlined Top Search Bar:** Clean primary row with search input, format, language, search, and Hardcover; secondary parameters tucked into an expandable `[⚙ Filters ▾]` drawer that persists its state across sessions.
- **Modern Vector Progress Bars & Verbose Metrics:** Replaced retro ASCII bars with native `ProgressBarDelegate` rendering smooth rounded progress bars showing detailed bytes transferred (`MB / MB`), live speed icons (`⚡`, `🚀`, `📥`), and ETA countdowns.
- **Dedicated Bulk Download Progress Bar:** Added an overall session progress bar in the Queue tab showing batch completion (`X / Y books (Z%)`), speed, and ETA.
- **CDN Hotlink 503 Resolution:** Fixed Cloudflare HTTP 503 errors by dynamically injecting valid mirror origin Referers across multi-segment and single-stream transfers.
- **Tuned Segmented Concurrency:** Calibrated range-request concurrency to 2–3 parallel connections per file with per-segment User-Agent rotation to prevent Cloudflare rate-limiting.
- **Emoji-Rich Live Mirror & CDN Status:** Real-time side panel showing connection states with indicators (`🟢`/`🔴`, `📶`, `⚡`), and session-end fastest CDN rankings with trophies (`🏆`, `🥈`, `🥉`).
- **Search Progress Bar:** Added an animated progress bar in the search tab for live mirror queries and serialized Calibre search steps.
- **Collapsible Activity Log:** Converted the static 120px activity log into an expandable panel (`▶ Live Activity Log`) to maximize table rows.
- **IndexError & Download Race Fix:** Resolved `IndexError` in `on_item_progress` / `on_item_status` with bounds checking and protected queue modifications during active downloads.
- **Reorderable Dialog Tabs:** Tabs can now be rearranged via drag-and-drop (`QTabWidget.setMovable(True)`), with dynamic tab switching and order persistence across restarts.
- **Queue Segmentation & Retention Policy:** Separate views for `Queued`, `Downloading`, `Downloaded`, and `Failed` (removed "All"). Auto-prunes history records older than $X$ days with configurable history limits.
- **Persistent Table Column Widths:** Preserves header column dimensions across dialog restarts for search results, queue, and mirrors tables.
- **Pending Searches Tracker:** Zero-result queries are automatically captured in a quick-retry dropdown.
- **Multi-Language Selector:** Combobox with individual checkable language items and compact short code badges.
- **⚡ Fast Mode:** Probes mirrors with a tight 3s timeout, instantly routing dead or slow mirrors to the Failed queue for rapid recovery.
- **Discard Dead Mirrors:** One-click removal of failed or unreachable mirrors after connection tests.
- **Qt Event Loop Fix:** Resolved `QApplication` import error during batch event processing.


## [v1.0.1 "Godzila"] - 2026-09-12

- **Fixed Failed Downloads:** Resolved silent download and resolution failures across newer mirrors (`.li`, `.vg`, `.la`) caused by anti-scraping checks.
- **Animated Cover Previews:** Added a smooth text spinner animation (`⠋ 📖`) in the preview pane while covers load.
- **Instant Cover Caching:** Book covers are now cached in-memory; previously loaded covers display with zero latency.
- **Preserved Book Proportions:** Fixed cover image stretching so book covers retain their natural aspect ratios.
- **Version Indicators:** Current version is now prominently visible in the window title and in the bottom status bar next to the cat.

## [v1.0.0 "Godzila"] - 2026-09-11

- **Animated Status Cat:** Added an ASCII companion cat (`(=^.^=)`) in the status bar that animates and reacts while searching and downloading.
- **Faster Downloads:** Queue up entire book series and download up to 3 books simultaneously with live speed meters.
- **Book Cover Previews:** Click any book in your search results or queue to instantly preview its original book cover.
- **Compact Two-Row Search Bar:** Reorganized all search options, category filters, and mirrors into a tidy two-row panel so it fits nicely on any screen size.
- **Live Mirror Auto-Recovery:** Automatically finds and connects to working LibGen mirrors whenever your default one is slow or unreachable.
- **Retro ASCII Progress:** Clean text progress bars inside the queue table replace clunky loading bars.
- **Download Summaries:** Shows total time taken, file sizes, and completion stats after every bulk download run.
