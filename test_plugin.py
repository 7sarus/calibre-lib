#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Offline unit & regression tests for LibGen Downloader plugin.
Verifies parsing fixtures, deduplication, diagnostic collection, and module integrity.
Run via: calibre-debug test_plugin.py
"""

import sys
import os
from bs4 import BeautifulSoup

# Ensure current directory is on path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scraper import LibgenScraper, LibgenBook, HTML_PARSER
from log_collector import collect_diagnostics
import config


# ----------------------------------------------------------------------
# HTML Fixtures for LibGen Table Formats
# ----------------------------------------------------------------------

HTML_LIBGEN_PLUS = """
<table id="tablelibgen">
  <tbody>
    <tr>
      <td>Dune</td>
      <td>Frank Herbert</td>
      <td>Chilton</td>
      <td>1965</td>
      <td>English</td>
      <td>412</td>
      <td>2 MB</td>
      <td>EPUB</td>
      <td><a href="/ads.php?md5=a1b2c3d4e5f60718293a4b5c6d7e8f90">Download</a></td>
    </tr>
  </tbody>
</table>
"""

HTML_COMICS_COLSPAN = """
<table id="tablelibgen">
  <tbody>
    <tr>
      <td colspan="5">Watchmen #01 (1986)<nobr> [Series]</nobr></td>
      <td>32</td>
      <td>45 MB</td>
      <td>CBR</td>
      <td><a href="/ads.php?md5=b2c3d4e5f60718293a4b5c6d7e8f90a1">Download</a></td>
    </tr>
  </tbody>
</table>
"""

HTML_CLASSIC_TABLE = """
<table class="c" rules="rows">
  <tr>
    <td>ID</td><td>Author</td><td>Title</td><td>Publisher</td><td>Year</td>
    <td>Pages</td><td>Language</td><td>Size</td><td>Extension</td><td>Mirrors</td>
  </tr>
  <tr>
    <td>1001</td>
    <td>Isaac Asimov</td>
    <td><font color="green">[Foundation 01]</font> Foundation</td>
    <td>Gnome Press</td>
    <td>1951</td>
    <td>255</td>
    <td>English</td>
    <td>1.5 MB</td>
    <td>EPUB</td>
    <td><a href="http://libgen.is/get.php?md5=c3d4e5f60718293a4b5c6d7e8f90a1b2">Mirror 1</a></td>
  </tr>
</table>
"""


def test_imports():
    print("[1/13] Testing module imports and dual-mode compatibility...")
    import ui
    import dialog
    import workers
    import queue_manager
    import review_dialog
    import csv_importer
    import log_collector
    print("  ✓ All 9 core plugin modules imported cleanly.")


def test_parsing_libgen_plus():
    print("[2/13] Testing LibGen Plus (#tablelibgen) HTML parser...")
    scraper = LibgenScraper(mirrors=["https://libgen.li"])
    soup = BeautifulSoup(HTML_LIBGEN_PLUS, HTML_PARSER)
    books = scraper._parse_search_page(soup, "https://libgen.li")
    assert len(books) == 1, f"Expected 1 book, got {len(books)}"
    b = books[0]
    assert b.title == "Dune", f"Unexpected title: {b.title}"
    assert b.author == "Frank Herbert", f"Unexpected author: {b.author}"
    assert b.extension == "EPUB", f"Unexpected extension: {b.extension}"
    assert b.md5 == "a1b2c3d4e5f60718293a4b5c6d7e8f90", f"Unexpected md5: {b.md5}"
    print("  ✓ Standard LibGen Plus row parsed accurately.")


def test_parsing_comics_colspan():
    print("[3/13] Testing Comics collapsed colspan=5 parser...")
    scraper = LibgenScraper(mirrors=["https://libgen.li"])
    soup = BeautifulSoup(HTML_COMICS_COLSPAN, HTML_PARSER)
    books = scraper._parse_search_page(soup, "https://libgen.li")
    assert len(books) == 1, f"Expected 1 book, got {len(books)}"
    b = books[0]
    assert "Watchmen" in b.title, f"Unexpected title: {b.title}"
    assert b.extension == "CBR", f"Unexpected extension: {b.extension}"
    assert b.md5 == "b2c3d4e5f60718293a4b5c6d7e8f90a1", f"Unexpected md5: {b.md5}"
    print("  ✓ Collapsed Comics colspan=5 row parsed without IndexError.")


def test_parsing_classic_table():
    print("[4/13] Testing Classic LibGen (table.c) parser...")
    scraper = LibgenScraper(mirrors=["https://libgen.li"])
    soup = BeautifulSoup(HTML_CLASSIC_TABLE, HTML_PARSER)
    books = scraper._parse_search_page(soup, "https://libgen.li")
    assert len(books) == 1, f"Expected 1 book, got {len(books)}"
    b = books[0]
    assert "Foundation" in b.title, f"Unexpected title: {b.title}"
    assert b.author == "Isaac Asimov", f"Unexpected author: {b.author}"
    assert b.extension == "EPUB", f"Unexpected extension: {b.extension}"
    assert b.md5 == "c3d4e5f60718293a4b5c6d7e8f90a1b2", f"Unexpected md5: {b.md5}"
    print("  ✓ Classic table.c row parsed with series tag preservation.")


def test_deduplication_and_diagnostics():
    print("[5/13] Testing book deduplication & diagnostic collector...")
    scraper = LibgenScraper(mirrors=["https://libgen.li"])

    b1 = LibgenBook()
    b1.md5 = "11111111111111111111111111111111"
    b1.title = "Neuromancer"
    b1.author = "William Gibson"
    b1.extension = "PDF"

    b2 = LibgenBook()
    b2.md5 = "11111111111111111111111111111111"
    b2.title = "Neuromancer"
    b2.author = "William Gibson"
    b2.extension = "EPUB"

    # Deduplication should collapse identical MD5s and keep preferred format (EPUB)
    deduped = scraper._deduplicate_books([b1, b2], preferred_format="EPUB")
    assert len(deduped) == 1, f"Expected 1 deduped book, got {len(deduped)}"
    assert deduped[0].extension == "EPUB", f"Expected preferred format EPUB, got {deduped[0].extension}"
    print("  ✓ MD5 deduplication successfully prioritized preferred format.")

    # Diagnostic collector check
    report = collect_diagnostics(session_log="[TEST] Log collector test")
    assert "LibGen Downloader Diagnostic Report" in report
    assert "OS / Platform" in report
    assert "Calibre Version" in report
    assert "[TEST] Log collector test" in report
    print("  ✓ Diagnostic collector generated complete Markdown report.")

    # Session CDN isolation check
    config.reset_session_cdns()
    assert config.get_session_cdns() == []
    config.record_cdn_speed("download.library.lol", 1500.0)
    session_cdns = config.get_session_cdns()
    assert len(session_cdns) == 1
    assert session_cdns[0][0] == "download.library.lol"
    config.record_cdn_speed("libgen.li", 2500.0)
    session_cdns2 = config.get_session_cdns()
    assert session_cdns2[0][0] == "libgen.li"
    config.reset_session_cdns()
    assert config.get_session_cdns() == []
    print("  ✓ Session CDN isolation verified (uncontacted CDNs excluded).")


def test_ui_easter_egg_and_visibility():
    print("[6/13] Testing UI easter egg gating and activity log visibility...")
    from qt.core import QApplication, Qt, QMouseEvent, QPointF, QEvent
    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    import dialog
    # With the plugin installed, dialog may bind calibre_plugins' config copy
    dialog.prefs["show_download_stats"] = False
    dlg = dialog.LibgenDialog(gui=None)
    assert dlg.show_stats is False
    assert dlg.live_activity_container.isHidden() is True, "Live activity container must be hidden by default"

    # Simulate 3 clicks on version badge to activate easter egg
    ev = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(0, 0), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    dlg.version_click_count = 2
    dlg.on_version_badge_clicked(ev)
    assert dlg.show_stats is True
    assert dlg.live_activity_container.isHidden() is False, "Live activity container must be visible after 3 clicks"

    # Simulate 3 clicks again to hide
    dlg.version_click_count = 2
    dlg.on_version_badge_clicked(ev)
    assert dlg.show_stats is False
    assert dlg.live_activity_container.isHidden() is True, "Live activity container must be hidden again"

    # Verify redundant buttons are hidden
    assert dlg.fetch_mirrors_btn.isHidden() is True, "fetch_mirrors_btn should be hidden"
    assert dlg.clear_queue_btn.isHidden() is True, "clear_queue_btn should be hidden"
    assert dlg.pause_download_btn.isHidden() is True, "pause_download_btn should be hidden"
    assert dlg.sort_speed_btn.isHidden() is True, "sort_speed_btn should be hidden"
    print("  ✓ Redundant GUI buttons verified hidden.")
    print("  ✓ Easter egg toggle and live activity log visibility verified.")
    dlg.close()


def test_background_completion_popups():
    print("[7/13] Testing background completion uses in-window overlay...")
    from qt.core import QApplication, QEvent, QMessageBox
    import dialog

    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    dlg = dialog.LibgenDialog(gui=None)

    log_path = "/tmp/libgen_popups.log"
    try:
        before = open(log_path, encoding="utf-8").read().count("FILTER ERROR")
    except FileNotFoundError:
        before = 0
    dlg.eventFilter(dlg, QEvent(QEvent.Type.Show))
    try:
        after = open(log_path, encoding="utf-8").read().count("FILTER ERROR")
    except FileNotFoundError:
        after = 0
    assert after == before, "eventFilter must accept QEvent.Type.Show"

    native_calls = []
    originals = {}
    for name in ("information", "warning", "question", "critical"):
        originals[name] = getattr(QMessageBox, name)
        def recorder(*a, _n=name, **k):
            native_calls.append((_n, a[1] if len(a) > 1 else ""))
            return QMessageBox.StandardButton.Yes
        setattr(QMessageBox, name, staticmethod(recorder))
    overlay_calls = []
    original_ask = dialog.InWindowMessageBox._ask
    def fake_ask(cls, parent, title, text, buttons):
        overlay_calls.append(title)
        return buttons[0][1]
    dialog.InWindowMessageBox._ask = classmethod(fake_ask)
    try:
        dlg.show_stats = True
        dlg.on_bulk_all_done([], 1, False)
        closing_probe = []
        original_probe = dialog.InWindowMessageBox._ask

        def probe_ask(cls, parent, title, text, buttons):
            closing_probe.append(title)
            return buttons[0][1]

        dialog.InWindowMessageBox._ask = classmethod(probe_ask)
        try:
            dlg._closing = True
            dlg.on_bulk_all_done([], 1, False)
        finally:
            dialog.InWindowMessageBox._ask = original_probe
            dlg._closing = False
        assert not closing_probe, f"closing dialog opened a modal: {closing_probe}"
    finally:
        dialog.InWindowMessageBox._ask = original_ask
        for name, original in originals.items():
            setattr(QMessageBox, name, original)
    assert not native_calls, f"background completion opened native dialogs: {native_calls}"
    assert "Download Failed" in overlay_calls, overlay_calls
    assert "Preserve Failed Downloads?" in overlay_calls, overlay_calls
    print("  ✓ Completion messages stay in-window; no native dialogs opened.")
    dlg.close()


def test_overlay_cleanup():
    print("[8/13] Testing in-window overlay cleanup before resize...")
    from qt.core import (QApplication, QEventLoop, QMessageBox, QPushButton,
                         QResizeEvent, QSize, QTimer)
    import dialog

    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    dlg = dialog.LibgenDialog(gui=None)

    def click_yes():
        for btn in dlg.findChildren(QPushButton):
            if btn.text() == "Yes":
                btn.click()
                return
        raise AssertionError("overlay Yes button not found")
    QTimer.singleShot(0, click_yes)
    result = dialog.InWindowMessageBox.question(dlg, "Preserve Failed Downloads?", "Keep failed items?")
    assert result == QMessageBox.StandardButton.Yes

    loop = QEventLoop()
    QTimer.singleShot(100, loop.quit)
    loop.exec()  # deliver deferred delete of the overlay
    assert getattr(dlg, "completion_overlay", None) is None, "stale overlay reference"
    dlg.resizeEvent(QResizeEvent(QSize(900, 700), dlg.size()))
    print("  ✓ Resize after overlay close is clean.")
    dlg.close()


def test_bandwidth_panel():
    print("[9/13] Testing sidebar bandwidth panel...")
    import time
    import tempfile
    from qt.core import QApplication
    import dialog

    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    prev_bytes = dialog.prefs.get("all_time_download_bytes", 0)
    prev_secs = dialog.prefs.get("all_time_download_seconds", 0.0)
    prev_action = dialog.prefs.get("download_action", "Import to Calibre")
    prev_queue = list(dialog.prefs.get("saved_queue_items", []) or [])
    dialog.prefs["all_time_download_bytes"] = 2048 * 1024
    dialog.prefs["all_time_download_seconds"] = 1.0
    dialog.prefs["download_action"] = "Save to Folder"
    try:
        dlg = dialog.LibgenDialog(gui=None)
        dummy_book = LibgenBook()
        dummy_book.title = "Test"
        dummy_book.author = "Tester"
        dummy_book.extension = "epub"
        dummy_book.md5 = "0" * 32
        dlg.queue_manager.set_items([{"book": dummy_book, "status": "Queued"}])
        assert dlg.bw_current_label.text() == "0 KB/s"
        assert dlg.bw_download_label.text() == "—"
        assert dlg.bw_session_label.text() == "—"
        assert dlg.bw_alltime_label.text() == "2.00 MB/s"

        dlg._bw_run_start = time.time() - 1.0
        dlg.on_item_progress(0, 512 * 1024, 1024 * 1024, 1500.0)
        assert dlg.bw_current_label.text() == "1.46 MB/s", dlg.bw_current_label.text()
        assert dlg.bw_download_label.text() != "—"
        assert dlg.bw_session_label.text() != "—"

        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(b"x" * (1024 * 1024))
            tmp_path = tf.name
        try:
            orig_ask = dialog.InWindowMessageBox._ask
            orig_show_stats = dlg.show_stats
            dlg.show_stats = False
            dialog.InWindowMessageBox._ask = classmethod(lambda cls, p, t, m, b: b[0][1])
            try:
                dlg.bulk_start_time = time.time() - 2.0
                dlg._bw_run_start = dlg.bulk_start_time
                dlg.on_bulk_all_done([{"index": 0, "book": dummy_book, "file_path": tmp_path}], 0, False)
            finally:
                dialog.InWindowMessageBox._ask = orig_ask
                dlg.show_stats = orig_show_stats
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        assert dlg.bw_current_label.text() == "0 KB/s"
        assert dlg.bw_download_label.text() != "—"
        assert dlg.bw_session_label.text() != "—"
        assert dialog.prefs["all_time_download_bytes"] == 3072 * 1024
        dlg.close()
        print("  ✓ Bandwidth panel live, session, and all-time updates verified.")
    finally:
        dialog.prefs["all_time_download_bytes"] = prev_bytes
        dialog.prefs["all_time_download_seconds"] = prev_secs
        dialog.prefs["download_action"] = prev_action
        dialog.prefs["saved_queue_items"] = prev_queue


def test_auto_download_queued():
    print("[10/13] Testing auto-download toggle, enqueue pickup, and queue resume...")
    from qt.core import QApplication
    import dialog
    from workers import BulkDownloadWorker

    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    prev_auto = dialog.prefs.get("auto_download_queued", True)
    prev_queue = list(dialog.prefs.get("saved_queue_items", []) or [])
    dialog.prefs["auto_download_queued"] = True
    try:
        dlg = dialog.LibgenDialog(gui=None)
        # Keep the fixture immune to whatever language/format the local user saved.
        dlg.lang_combo.add_checkable_items(config.SUPPORTED_LANGUAGES, ["Any"])
        dlg.format_combo.blockSignals(True)
        dlg.format_combo.setCurrentText("Any")
        dlg.format_combo.blockSignals(False)
        assert not hasattr(dlg, "fast_mode_checkbox"), "fast_mode_checkbox should be removed"
        assert not hasattr(dlg, "auto_retry_checkbox"), "auto_retry_checkbox should be removed"
        started_calls = []
        dlg.start_bulk_download = lambda target_indices=None: started_calls.append(list(target_indices) if target_indices is not None else None)

        b1 = LibgenBook()
        b1.title = "Book 1"
        b1.author = "Author 1"
        b1.extension = "EPUB"
        b1.detail_url = "https://libgen.li/ads.php?md5=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

        b2 = LibgenBook()
        b2.title = "Book 2"
        b2.author = "Author 2"
        b2.extension = "EPUB"
        b2.detail_url = "https://libgen.li/ads.php?md5=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

        dlg.queue_manager.set_items([])
        dlg.search_results = [b1, b2]
        dlg.populate_results_table()
        dlg.results_table.selectRow(0)
        dlg.queue_selected_results()
        assert started_calls == [[0]], f"Expected auto-start for [0], got {started_calls}"

        class DummyWorker:
            def __init__(self):
                self.enqueued = []
            def isRunning(self):
                return True
            def enqueue_indices(self, idxs):
                self.enqueued.extend(idxs)

        dummy_worker = DummyWorker()
        dlg.download_worker = dummy_worker
        dlg.session_target_indices = [0]
        dlg.session_total = 1
        dlg.results_table.selectRow(0)
        dlg.queue_selected_results()
        assert dummy_worker.enqueued == [1], f"Expected live enqueue [1], got {dummy_worker.enqueued}"
        assert dlg.session_total == 2, f"Expected session_total 2, got {dlg.session_total}"

        w = BulkDownloadWorker(dlg.queue_manager, target_indices=[0])
        assert [idx for idx, _ in w._collect_pending(set(), set())] == [0]
        w.enqueue_indices([1])
        assert [idx for idx, _ in w._collect_pending({0}, {0})] == [1]

        # Retry Failed must refuse while a download runs, without touching rows
        warned = []
        orig_warning = dialog.QMessageBox.warning
        dialog.QMessageBox.warning = staticmethod(lambda *a, **k: warned.append(a[1] if len(a) > 1 else ""))
        try:
            dlg.queue_manager.set_items([{"book": b1, "status": "Failed: timeout"}])
            dlg.download_worker = DummyWorker()
            dlg.retry_failed_downloads()
        finally:
            dialog.QMessageBox.warning = orig_warning
        assert warned, "retry_failed_downloads must warn while a download runs"
        assert dlg.queue_manager[0]["status"].startswith("Failed"), dlg.queue_manager[0]["status"]

        # Download Selected on an already-downloaded row must not start a worker
        dlg.download_worker = None
        started_calls.clear()
        dlg.queue_manager.set_items([{"book": b1, "status": "Downloaded"}])
        dlg.search_results = [b1]
        dlg.populate_results_table()
        dlg.results_table.selectRow(0)
        dlg.download_selected_now()
        assert started_calls == [], f"already-downloaded row started a worker: {started_calls}"

        # One shared guard: a running search blocks both start paths
        class DummySearch:
            def isRunning(self):
                return True
        dlg.search_worker = DummySearch()
        dlg.start_search_queue()
        assert dlg.search_queue_worker is None, "queue search started over a running search"
        dlg.search_worker = None

        # Restore a queued queue for the auto-resume assertions below
        dlg.queue_manager.set_items([{"book": b1, "status": "Queued"}, {"book": b2, "status": "Queued"}])

        dlg.download_worker = None
        started_calls.clear()
        dlg.auto_download_checkbox.setChecked(False)
        dlg._auto_resume_queued()
        assert started_calls == [], f"Should not auto-resume when disabled, got {started_calls}"

        dlg.auto_download_checkbox.setChecked(True)
        assert started_calls == [[0, 1]], f"Expected auto-resume on toggle ON, got {started_calls}"

        dlg.close()
        print("  ✓ Auto-download trigger, active worker enqueue, and resume verified.")
    finally:
        dialog.prefs["auto_download_queued"] = prev_auto
        dialog.prefs["saved_queue_items"] = prev_queue


def test_csv_import_without_status():
    print("[11/13] Testing CSV import without a status column...")
    import tempfile
    from qt.core import QApplication
    import csv_importer

    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    dlg = csv_importer.CsvImportDialog(None)
    fd, path = tempfile.mkstemp(suffix=".csv", text=True)
    try:
        import os as _os
        with _os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("title,author,isbn\n")
            f.write("Dune,Frank Herbert,9780441013593\n")
            f.write("Neuromancer,William Gibson,9780441569595\n")
        dlg.parse_csv_file(path)
        assert len(dlg.fetched_books) == 2, f"Expected 2 rows without a status column, got {len(dlg.fetched_books)}"
        assert dlg.fetched_books[0]["title"] == "Dune", dlg.fetched_books[0]
        assert dlg.fetched_books[0]["best_isbn"] == "9780441013593", dlg.fetched_books[0]
    finally:
        try:
            import os as _os
            _os.remove(path)
        except OSError:
            pass
        dlg.close()
    print("  ✓ Statusless CSV parses every row (was silently returning zero).")


def test_cover_fetch_response_close():
    print("[12/13] Testing cover fetch against a mechanize-style response...")
    from qt.core import QApplication
    import workers

    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])

    closed = []

    class FakeResp:
        # Calibre's browser returns mechanize wrappers: no __enter__/__exit__.
        def __init__(self):
            self._data = b"\xff\xd8\xff\xe0" + b"x" * 2000

        def read(self, n=-1):
            out, self._data = self._data[:n], self._data[n:]
            return out

        def close(self):
            closed.append(True)

    class FakeBrowser:
        addheaders = []

        def open(self, url, timeout=None):
            return FakeResp()

    class FakeScraper:
        USER_AGENT = "test-agent"

        def __init__(self, timeout=5):
            pass

        def _get_browser(self):
            return FakeBrowser()

        def resolve_details(self, url, timeout=None):
            return None, "https://libgen.li/covers/1/" + "a" * 32 + ".jpg"

        def get_fallback_detail_urls(self, url):
            return [url]

    book = LibgenBook()
    book.title = "Cover Test"
    book.detail_url = "https://libgen.li/ads.php?md5=" + "a" * 32
    book.cover_url = ""

    original = workers.LibgenScraper
    result = {}
    workers.LibgenScraper = FakeScraper
    try:
        w = workers.CoverFetchWorker(book)
        w.cover_fetched.connect(lambda data, url: result.update(bytes=len(data)))
        w.cover_failed.connect(lambda url: result.update(failed=True))
        w.run()
    finally:
        workers.LibgenScraper = original

    assert result.get("bytes"), f"cover fetch must not fail on a context-manager-less response: {result}"
    assert closed, "cover response was not closed"
    print("  ✓ Cover bytes fetched and the response closed without using `with`.")


def test_language_filter_and_pagination():
    print("[13/13] Testing language aliases, inline operators, and pagination...")
    from contextlib import contextmanager
    import dialog
    from qt.core import QApplication

    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])

    def _page_html(rows):
        trs = "".join(
            f"<tr><td>{t}</td><td>Rachel Amphlett</td><td>Pub</td><td>2020</td>"
            f"<td>{lang}</td><td>200</td><td>1 MB</td><td>EPUB</td>"
            f"<td><a href='/ads.php?md5={md5}'>Get</a></td></tr>"
            for t, lang, md5 in rows
        )
        return f"<table id='tablelibgen'><tbody>{trs}</tbody></table>".encode("utf-8")

    # Page 1: 25 English/Spanish/blank rows; Page 2: 1 Portuguese row
    page1_rows = [(f"Book {i}", "Spanish" if i == 0 else ("" if i == 1 else "English"), f"{i:032x}") for i in range(25)]
    page2_rows = [("Livro PT", "Portuguese", f"{99:032x}")]
    middle_pages = {
        page: [(f"Book {page}-{i}", "English", f"{page * 100 + i:032x}") for i in range(25)]
        for page in range(2, 6)
    }
    page6_rows = [("Livro PT 6", "Portuguese", f"{600:032x}")]
    requested = []

    class FakeResp:
        def __init__(self, data):
            self._data = data
        def read(self, n=-1):
            out, self._data = self._data[:n], self._data[n:]
            return out
        def close(self):
            pass

    class FakeScraper(LibgenScraper):
        def _get_browser(self):
            return object()
        @contextmanager
        def _open_url(self, b, url, timeout=None):
            requested.append(url)
            page = int(url.split("page=", 1)[1].split("&", 1)[0]) if "page=" in url else 1
            if "req=Haruki+Murakami" in url:
                rows = page6_rows if page == 6 else middle_pages.get(page, page1_rows)
            elif "req=NoMatch" in url:
                rows = [(f"No match {page}-{i}", "English", f"{page * 1000 + i:032x}") for i in range(25)]
            else:
                rows = page2_rows if page == 2 else page1_rows
            yield FakeResp(_page_html(rows))

    s = FakeScraper(mirrors=["https://libgen.li"])
    # Finds PT on page 2 even in Prioritize mode
    pt = s.search("Rachel Amphlett", preferred_language=["Portuguese"], filter_mode="Prioritize", max_results=5, auto_field_fallback=False)
    assert [b.language for b in pt] == ["Portuguese"], f"Expected only Portuguese, got {[(b.title, b.language) for b in pt]}"
    assert any("page=2" in u for u in requested), f"Expected pagination to page 2, got {requested}"

    pt_code = s.search("Rachel Amphlett", preferred_language=["PT"], preferred_format="EPUB", filter_mode="Strict", max_results=5, auto_field_fallback=False)
    assert [(b.language, b.extension) for b in pt_code] == [("Portuguese", "EPUB")], (
        f"Expected PT to match Portuguese, got {[(b.language, b.extension) for b in pt_code]}"
    )

    # Zero matches must return [] instead of falling back to English/Spanish
    de = s.search("Rachel Amphlett", preferred_language=["German"], filter_mode="Prioritize", max_results=5, auto_field_fallback=False)
    assert de == [], f"Expected 0 German matches, got {[(b.title, b.language) for b in de]}"

    requested.clear()
    inline = s.search(
        "Haruki Murakami lang:por ext:epub",
        preferred_language=["Any"],
        preferred_format="Any",
        filter_mode="Prioritize",
        max_results=5,
        auto_field_fallback=False,
    )
    inline_urls = [url for url in requested if "req=Haruki+Murakami" in url]
    assert len(inline_urls) == 6, f"Expected cleaned query to scan six pages, got {inline_urls}"
    assert "&page=6" in inline_urls[-1], f"Expected page 6, got {inline_urls[-1]}"
    assert [(b.language, b.extension) for b in inline] == [("Portuguese", "EPUB")], (
        f"Expected the page-six Portuguese EPUB, got {[(b.title, b.language, b.extension) for b in inline]}"
    )

    requested.clear()
    no_match = s.search(
        "NoMatch",
        preferred_language=["Portuguese"],
        filter_mode="Strict",
        max_results=5,
        auto_field_fallback=False,
    )
    no_match_urls = [url for url in requested if "req=NoMatch" in url]
    assert no_match == [] and len(no_match_urls) == 10, (
        f"Expected no matches and a 10-page safety stop, got {len(no_match)} rows from {len(no_match_urls)} pages"
    )

    # Table filter hides mismatched and blank language rows immediately
    dlg = dialog.LibgenDialog(gui=None)
    b_en = LibgenBook(); b_en.title = "EN"; b_en.language = "English"; b_en.extension = "EPUB"
    b_pt = LibgenBook(); b_pt.title = "PT"; b_pt.language = "Portuguese"; b_pt.extension = "EPUB"
    b_blank = LibgenBook(); b_blank.title = "Blank"; b_blank.language = ""; b_blank.extension = "EPUB"
    dlg.search_results = [b_en, b_pt, b_blank]
    dlg.populate_results_table()
    dlg.lang_combo.add_checkable_items(config.SUPPORTED_LANGUAGES, ["Portuguese"])
    dlg.filter_results_table()
    hidden_by_title = {
        dlg.results_table.item(r, 0).text(): dlg.results_table.isRowHidden(r)
        for r in range(dlg.results_table.rowCount())
    }
    assert hidden_by_title == {"EN": True, "PT": False, "Blank": True}, f"Unexpected hidden map: {hidden_by_title}"
    dlg.lang_combo.add_checkable_items(["PT"], ["PT"])
    dlg.filter_results_table()
    pt_alias_hidden = {
        dlg.results_table.item(r, 0).text(): dlg.results_table.isRowHidden(r)
        for r in range(dlg.results_table.rowCount())
    }
    assert pt_alias_hidden == hidden_by_title, f"PT alias did not preserve the Portuguese table filter: {pt_alias_hidden}"
    dlg.close()
    print("  ✓ Language aliases, pagination, inline operators, and table filters verified.")


def main():
    print("====================================================================")
    print("  LibGen Downloader Offline Unit & Regression Test Suite")
    print("====================================================================\n")
    try:
        test_imports()
        test_parsing_libgen_plus()
        test_parsing_comics_colspan()
        test_parsing_classic_table()
        test_deduplication_and_diagnostics()
        test_ui_easter_egg_and_visibility()
        test_background_completion_popups()
        test_overlay_cleanup()
        test_bandwidth_panel()
        test_auto_download_queued()
        test_csv_import_without_status()
        test_cover_fetch_response_close()
        test_language_filter_and_pagination()
        print("\n====================================================================")
        print("  ✓ ALL OFFLINE TESTS PASSED CLEANLY (13/13)")
        print("====================================================================")
        return 0
    except AssertionError as e:
        import traceback
        traceback.print_exc()
        print(f"\n✗ ASSERTION FAILED: {e}")
        return 1
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"\n✗ UNEXPECTED ERROR: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
