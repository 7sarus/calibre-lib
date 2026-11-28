#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Core HTML scraping and mirror management for LibGen.
"""

import os
import re
import time
import shutil
import threading
import concurrent.futures
from contextlib import contextmanager
from urllib.parse import urljoin, quote_plus, urlparse
from bs4 import BeautifulSoup
from calibre import browser

try:
    from calibre_plugins.libgen_store.config import PERMANENT_MIRRORS, DEFAULT_FALLBACK_MIRRORS
except ImportError:
    try:
        from config import PERMANENT_MIRRORS, DEFAULT_FALLBACK_MIRRORS
    except ImportError:
        PERMANENT_MIRRORS = ("https://libgen.li",)
        DEFAULT_FALLBACK_MIRRORS = (
            "https://libgen.vg",
            "https://libgen.la",
            "https://libgen.gl",
            "https://libgen.bz",
        )

# Use lxml if available (2-4× faster parsing), fall back to html.parser
try:
    import lxml  # noqa: F401
    HTML_PARSER = "lxml"
except ImportError:
    HTML_PARSER = "html.parser"

# Thread-local storage for browser instance reuse
_thread_local = threading.local()

# Precompiled regex patterns — avoids recompilation on every book row
_RE_NONWORD = re.compile(r'[\W_]+')
_RE_BRACKETS = re.compile(r'\[.*?\]|\(.*?\)')
_RE_MD5 = re.compile(r'(?i)(?:md5=|[/\\])([a-f0-9]{32})\b')
_RE_WORD = re.compile(r'\w+')
_RE_MIRROR = re.compile(r"^https?://(?:(?:www\.)?libgen\.[a-z]{2,}|api\.bookracy\.com)(?::\d+)?/?$", re.IGNORECASE)

_MAX_HTML_BYTES = 8 * 1024 * 1024
_MAX_JSON_BYTES = 1024 * 1024


def _read_capped(resp, limit):
    """Reads a response body but refuses anything larger than limit bytes."""
    data = resp.read(limit + 1)
    if len(data) > limit:
        raise Exception(f"Response exceeded {limit} bytes")
    return data


def _clean_mirror_url(url):
    clean = (url or "").strip().rstrip("/")
    if not clean:
        return ""
    if not clean.startswith(("http://", "https://")):
        clean = "https://" + clean
    if not _RE_MIRROR.match(clean):
        return ""
    return clean.lower()


class LibgenBook:
    def __init__(self):
        self.id = ""
        self.md5 = ""
        self.title = ""
        self.author = ""
        self.publisher = ""
        self.year = ""
        self.language = ""
        self.pages = ""
        self.size = ""
        self.extension = ""
        self.detail_url = ""
        self.download_url = ""
        self.cover_url = ""

    def __repr__(self):
        return f"<LibgenBook '{self.title}' by '{self.author}' [{self.extension}]>"


class LibgenScraper:
    DEFAULT_FALLBACK_MIRRORS = DEFAULT_FALLBACK_MIRRORS
    DEFAULT_MIRRORS = list(dict.fromkeys(list(PERMANENT_MIRRORS) + list(DEFAULT_FALLBACK_MIRRORS)))

    USER_AGENT = (
        "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
    )

    # Diverse User-Agents for segment rotation — each parallel segment
    # presents a different browser identity to defeat per-UA throttling.
    _UA_POOL = [
        "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
        "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:129.0) Gecko/20100101 Firefox/129.0",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    ]

    @staticmethod
    def fetch_live_mirrors():
        """Fetches active LibGen mirrors from open-slum.org tracker."""
        import urllib.request
        import re
        mirrors = set()
        try:
            req = urllib.request.Request("https://open-slum.org/libgen.html", headers={"User-Agent": LibgenScraper.USER_AGENT})
            with urllib.request.urlopen(req, timeout=10) as resp:
                html = _read_capped(resp, _MAX_HTML_BYTES).decode("utf-8")
                # find all <a ... href="https://libgen.*"...>
                matches = re.findall(r'href="(https://libgen\.[a-z]+)"', html, re.IGNORECASE)
                for m in matches:
                    mirrors.add(m.lower())
        except Exception:
            pass
        return list(mirrors)

    def __init__(self, mirrors=None, timeout=20):
        cleaned = [_clean_mirror_url(m) for m in (mirrors or self.DEFAULT_MIRRORS)]
        self.mirrors = [m for m in cleaned if m] or list(self.DEFAULT_MIRRORS)
        self.timeout = timeout
        self._mirror_cooldowns = {}  # mirror -> (fail_count, next_retry_time)

    def _is_cooled_down(self, mirror):
        if mirror not in self._mirror_cooldowns:
            return True
        fails, next_retry = self._mirror_cooldowns[mirror]
        return time.monotonic() >= next_retry

    def _record_failure(self, mirror):
        fails = self._mirror_cooldowns.get(mirror, (0, 0))[0] + 1
        delay = min(2 ** fails, 60)
        self._mirror_cooldowns[mirror] = (fails, time.monotonic() + delay)

    @contextmanager
    def _open_url(self, browser, url_or_req, timeout=None):
        resp = browser.open(url_or_req, timeout=timeout) if timeout else browser.open(url_or_req)
        try:
            yield resp
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def _get_browser(self):
        """Returns a thread-local cached browser instance for connection reuse."""
        b = getattr(_thread_local, "browser", None)
        if b is None:
            b = browser()
            b.set_handle_robots(False)
            b.set_handle_refresh(False)
            b.set_handle_equiv(False)
            b.addheaders = [("User-Agent", self.USER_AGENT)]
            _thread_local.browser = b
        return b

    def search(
        self,
        query,
        search_field="",
        category="",
        selected_mirror=None,
        max_results=5,
        preferred_language="Any",
        preferred_format="Any",
        filter_mode="Prioritize",
        unique_results=True,
        progress_callback=None,
        partial_results_callback=None,
        abort_check=None,
        auto_field_fallback=True,
    ):
        """
        Search LibGen mirrors concurrently for books matching the query.
        First mirror to return results wins; all others are cancelled.
        Includes automatic cascade fallback to 'All Fields' if a specific field yields no results.
        """

        encoded_query = quote_plus(query.strip())

        # Determine mirror order: selected mirror first (if valid), followed by remaining mirrors
        mirror_order = list(self.mirrors)
        if selected_mirror and selected_mirror != "Auto":
            clean_selected = selected_mirror.strip().rstrip("/")
            mirror_order = [clean_selected] + [m for m in mirror_order if m.rstrip("/") != clean_selected]

        clean_mirrors = []
        seen_mirrors = set()
        for mirror in mirror_order:
            clean = mirror.strip().rstrip("/") if mirror else ""
            if clean and clean not in seen_mirrors:
                clean_mirrors.append(clean)
                seen_mirrors.add(clean)
        total_mirrors = len(clean_mirrors)
        if total_mirrors == 0:
            return []

        # Concurrent first-result-wins: fire searches to all mirrors, return first success
        found_event = threading.Event()

        if isinstance(preferred_language, (list, tuple, set)):
            pref_langs = [str(l).strip().lower() for l in preferred_language if str(l).strip()]
        else:
            pref_langs = [l.strip().lower() for l in (preferred_language or "").split(",") if l.strip()]
        has_lang_filter = bool(pref_langs) and ("any" not in pref_langs)

        def book_matches_lang(b):
            if not has_lang_filter:
                return True
            return any(l in (b.language or "").lower() for l in pref_langs)

        pref_fmt = (preferred_format or "").strip().upper()
        has_format_filter = bool(pref_fmt and pref_fmt != "ANY")

        def book_matches_fmt(b):
            if not has_format_filter:
                return True
            return (getattr(b, "extension", "") or "").strip().upper() == pref_fmt

        def book_matches_filters(b):
            return book_matches_lang(b) and book_matches_fmt(b)

        has_any_filter = has_lang_filter or has_format_filter

        # Fetch enough for filtering without forcing every normal search to parse 100+ rows.
        if search_field == "i":
            fetch_count = max(max_results * 2, 5)
        elif has_any_filter:
            fetch_count = min(100, max(max_results * 8, 40))
        else:
            fetch_count = min(60, max(max_results * 4, 20))

        is_field_search = bool(search_field)
        field_map = {"t": "title", "a": "author", "s": "series", "p": "publisher", "y": "year", "i": "identifier"}
        classic_col = field_map.get(search_field, "def")
        modern_field_param = f"&columns%5B%5D={search_field}" if search_field else ""
        modern_topic_param = f"&topics%5B%5D={category}" if category else "&topics%5B%5D=l&topics%5B%5D=f"

        def _build_search_url(mirror):
            if "api.bookracy.com" in mirror.lower():
                return f"{mirror}/api/books?query={encoded_query}&limit={fetch_count}&page=1&lang=all"
            is_classic = any(h in mirror.lower() for h in ["libgen.is", "libgen.rs", "libgen.st"])
            if is_classic:
                return f"{mirror}/search.php?req={encoded_query}&column={classic_col}&res={fetch_count}"
            return f"{mirror}/index.php?req={encoded_query}{modern_field_param}{modern_topic_param}&res={fetch_count}"

        def _search_mirror(mirror):
            if found_event.is_set() or (abort_check and abort_check()):
                return None, mirror
            if not self._is_cooled_down(mirror):
                return None, mirror
            try:
                b = self._get_browser()
                try:
                    if "api.bookracy.com" in mirror.lower():
                        b.addheaders = [("User-Agent", self.USER_AGENT), ("Accept", "application/json"), ("Origin", "https://bookracy.com"), ("Referer", "https://bookracy.com/")]
                    else:
                        b.addheaders = [("User-Agent", self.USER_AGENT)]
                except AttributeError:
                    pass
                search_url = _build_search_url(mirror)

                with self._open_url(b, search_url, timeout=self.timeout) as resp:
                    if found_event.is_set() or (abort_check and abort_check()):
                        return None, mirror
                    content = _read_capped(resp, _MAX_HTML_BYTES)
                
                if "api.bookracy.com" in mirror.lower():
                    import json
                    data = json.loads(content)
                    result = self._parse_bookracy_json(data)
                else:
                    soup = content if isinstance(content, BeautifulSoup) else BeautifulSoup(content, HTML_PARSER)
                    result = self._parse_search_page(soup, mirror)

                if result:
                    self._mirror_cooldowns.pop(mirror, None)  # Reset on success
                    return result, mirror
            except Exception as e:
                self._record_failure(mirror)
            return None, mirror

        books = []
        collected_books = []
        winning_mirror = ""
        mirrors_done = 0
        current_match_count = 0  # Cache to avoid recomputing on mirror misses
        last_ranked_books = []
        last_matching_books = []

        def _notify_progress(mirror, current_found):
            if progress_callback:
                try:
                    progress_callback(mirrors_done, total_mirrors, mirror, current_found, max_results)
                except TypeError:
                    try:
                        progress_callback(mirrors_done, total_mirrors, mirror)
                    except Exception:
                        pass
                except Exception:
                    pass

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(total_mirrors, 5))
        try:
            futures = {pool.submit(_search_mirror, m): m for m in clean_mirrors}
            for fut in concurrent.futures.as_completed(futures):
                if abort_check and abort_check():
                    raise Exception("Search stopped by user")
                mirrors_done += 1
                curr_mirror = futures[fut]

                try:
                    candidates, mirror = fut.result()
                    if candidates:
                        if not winning_mirror:
                            winning_mirror = mirror
                            try:
                                try:
                                    from calibre_plugins.libgen_store.config import record_successful_mirror
                                except (ImportError, ModuleNotFoundError):
                                    from config import record_successful_mirror
                                record_successful_mirror(mirror)
                            except Exception:
                                pass

                        collected_books.extend(candidates)

                        # Filter for unique if applied
                        processed_books = self._deduplicate_books(collected_books, preferred_format) if unique_results else list(collected_books)

                        # Filter and rank based on language, format preferences, and query relevance
                        ranked_current = self._filter_and_rank(
                            processed_books,
                            preferred_language=preferred_language,
                            preferred_format=preferred_format,
                            filter_mode=filter_mode,
                            query=query,
                        )
                        matching_filter_books = [b for b in ranked_current if book_matches_filters(b)]
                        last_ranked_books = ranked_current
                        last_matching_books = matching_filter_books
                        current_match_count = len(matching_filter_books) if has_any_filter else len(ranked_current)
                        _notify_progress(mirror, min(current_match_count, max_results))
                        if partial_results_callback:
                            preview_books = matching_filter_books if has_any_filter else ranked_current
                            try:
                                partial_results_callback(preview_books[:max_results], mirror)
                            except Exception:
                                pass

                        # Return immediately when target number of filter-matching books is found!
                        if current_match_count >= max_results:
                            found_event.set()
                            books = matching_filter_books[:max_results] if has_any_filter else ranked_current[:max_results]
                            break
                    else:
                        # Mirror returned nothing — no new books, skip redundant recompute
                        _notify_progress(curr_mirror, min(current_match_count, max_results))
                except Exception:
                    pass

                if found_event.is_set():
                    break
        finally:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except TypeError:
                pool.shutdown(wait=False)

        if not books and collected_books:
            if has_any_filter and last_matching_books:
                books = last_matching_books[:max_results]
            elif filter_mode != "Strict":
                books = last_ranked_books[:max_results]

        # If targeted field query (e.g. Series 's', Title 't') returned 0 language matches, cascade to All Fields
        if not books and is_field_search and auto_field_fallback:
            return self.search(
                query=query,
                search_field="",
                category=category,
                selected_mirror=selected_mirror,
                max_results=max_results,
                preferred_language=preferred_language,
                preferred_format=preferred_format,
                filter_mode=filter_mode,
                unique_results=unique_results,
                progress_callback=progress_callback,
                partial_results_callback=partial_results_callback,
                abort_check=abort_check,
                auto_field_fallback=False,
            )

        return books

    def _parse_bookracy_json(self, data):
        return BookracyProvider.parse_books_json(data)

    def _parse_search_page(self, soup, mirror):
        """
        Parses search result tables across LibGen Plus (#tablelibgen) and standard Libgen formats (table.c).
        """
        books = []

        # Format 1: LibGen Plus (#tablelibgen)
        table = soup.select_one("#tablelibgen tbody") or soup.select_one("#tablelibgen")
        if table:
            rows = table.find_all("tr")
            for r in rows:
                cells = r.find_all("td")
                first_link = None
                author, publisher, year, language, pages, size, extension = "", "", "", "", "", "", ""
                detail_url = ""
                
                # Format 1A: Comic/Magazine collapsed row (colspan=5)
                if len(cells) == 5 and cells[0].has_attr("colspan"):
                    title_node = cells[0]
                    for tag in title_node.find_all("nobr"):
                        tag.decompose()
                    title = title_node.get_text(" ", strip=True)
                    pages = cells[1].get_text(strip=True)
                    size = cells[2].get_text(strip=True)
                    extension = cells[3].get_text(strip=True).upper()
                    if len(cells) > 4:
                        first_link = cells[4].find("a")
                elif len(cells) >= 8:
                    title_node = cells[0]
                    for tag in title_node.find_all("nobr"):
                        tag.decompose()
                    title = title_node.get_text(" ", strip=True)
                    author = cells[1].get_text(" ", strip=True)
                    publisher = cells[2].get_text(" ", strip=True)
                    year = cells[3].get_text(strip=True)
                    language = cells[4].get_text(strip=True)
                    pages = cells[5].get_text(strip=True)
                    size = cells[6].get_text(strip=True)
                    extension = cells[7].get_text(strip=True).upper()
                    if len(cells) > 8:
                        first_link = cells[8].find("a")
                else:
                    continue
                if first_link and first_link.get("href"):
                    detail_url = urljoin(mirror, first_link["href"])

                if not title:
                    continue

                cover_url = ""
                img_node = r.find("img")
                if img_node and img_node.get("src") and "blank.png" not in img_node["src"]:
                    cover_url = urljoin(mirror, img_node["src"])

                book = LibgenBook()
                md5_m = _RE_MD5.search(detail_url)
                book.md5 = md5_m.group(1).lower() if md5_m else ""
                book.title = title
                book.author = author
                book.publisher = publisher
                book.year = year
                book.language = language
                book.pages = pages
                book.size = size
                book.extension = extension
                book.detail_url = detail_url
                book.cover_url = cover_url
                books.append(book)

            if books:
                return books

        # Format 2: Classic LibGen (<table class="c"> or table[rules="rows"])
        classic_table = soup.select_one("table.c") or soup.find("table", attrs={"rules": "rows"})
        if classic_table:
            rows = classic_table.find_all("tr")
            for r in rows:
                cells = r.find_all("td")
                if len(cells) < 9:
                    continue
                # Skip header row
                if cells[0].get_text(strip=True).upper() in ["ID", ""]:
                    continue

                author = cells[1].get_text(" ", strip=True)
                title_node = cells[2]
                title_a = title_node.find("a")
                title = title_a.get_text(" ", strip=True) if title_a else title_node.get_text(" ", strip=True)

                # Check for series prefix in <font color="green">[Series]</font>
                series_fonts = [f.get_text(strip=True) for f in title_node.find_all("font", color="green")]
                if series_fonts:
                    title = f"[{' '.join(series_fonts)}] {title}"

                publisher = cells[3].get_text(" ", strip=True)
                year = cells[4].get_text(strip=True)
                pages = cells[5].get_text(strip=True)
                language = cells[6].get_text(strip=True)
                size = cells[7].get_text(strip=True)
                extension = cells[8].get_text(strip=True).upper()

                detail_url = ""
                if len(cells) > 9:
                    m_a = cells[9].find("a")
                    if m_a and m_a.get("href"):
                        detail_url = urljoin(mirror, m_a["href"])

                if not title:
                    continue

                book = LibgenBook()
                md5_m = _RE_MD5.search(detail_url)
                book.md5 = md5_m.group(1).lower() if md5_m else ""
                book.title = title
                book.author = author
                book.publisher = publisher
                book.year = year
                book.language = language
                book.pages = pages
                book.size = size
                book.extension = extension
                book.detail_url = detail_url
                book.cover_url = ""
                books.append(book)

        return books

    def _deduplicate_books(self, books, preferred_format="Any"):
        """
        Deduplicates books using MD5, file size, and metadata fields (title, author,
        language, extension).
        - If MD5 matches an already seen book, it is an identical file across mirrors.
        - If (clean_title, clean_author, lang, extension, size) matches, it is the same
          release/file even if one mirror lacked MD5 in its URL.
        - Distinct formats (EPUB vs PDF) and distinct sizes (different scans/editions)
          are preserved.
        - Preserves the preferred format or best-filled metadata entry.
        """
        unique_books = []
        md5_map = {}   # md5 -> index in unique_books
        meta_map = {}  # meta_key -> index in unique_books
        pref_fmt = (preferred_format or "").strip().upper()

        for b in books:
            # 1. Resolve MD5
            md5 = getattr(b, "md5", "") or ""
            if not md5 and getattr(b, "detail_url", ""):
                m = _RE_MD5.search(b.detail_url)
                if m:
                    md5 = m.group(1).lower()
                    b.md5 = md5

            # 2. Build normalized meta key: title + author + lang + ext + size
            raw_title = (b.title or "").lower()
            clean_title = _RE_BRACKETS.sub('', raw_title)
            clean_title = _RE_NONWORD.sub('', clean_title)
            if not clean_title:
                clean_title = _RE_NONWORD.sub('', raw_title)

            clean_author = _RE_NONWORD.sub('', (b.author or "").lower())
            lang = (b.language or "").strip().lower()
            ext = (b.extension or "").strip().upper()
            size_key = _RE_NONWORD.sub('', (b.size or "").lower())

            meta_key = (clean_title, clean_author, lang, ext, size_key)

            # 3. Check for duplicates
            dup_idx = None
            if md5 and md5 in md5_map:
                dup_idx = md5_map[md5]
            elif meta_key in meta_map:
                dup_idx = meta_map[meta_key]

            if dup_idx is None:
                # New unique book
                idx = len(unique_books)
                unique_books.append(b)
                if md5:
                    md5_map[md5] = idx
                if clean_title:
                    meta_map[meta_key] = idx
            else:
                # Existing duplicate found
                existing = unique_books[dup_idx]
                # If incoming book matches preferred format, swap it
                if pref_fmt and pref_fmt != "ANY":
                    if b.extension == pref_fmt and existing.extension != pref_fmt:
                        unique_books[dup_idx] = b
                # Link MD5 and meta_key if previously missing
                if md5 and md5 not in md5_map:
                    md5_map[md5] = dup_idx
                if meta_key not in meta_map:
                    meta_map[meta_key] = dup_idx

        return unique_books

    def _filter_and_rank(self, books, preferred_language, preferred_format, filter_mode, query=""):
        """
        Handles multi-language and format locking/filtering:
        - Strict mode: Completely discards non-matching results (with fallback if 0 matches).
        - Prioritize mode: Surfaces matching results and query relevance to the top.
        """
        if isinstance(preferred_language, (list, tuple, set)):
            pref_langs = [str(l).strip().lower() for l in preferred_language if str(l).strip()]
        else:
            pref_langs = [l.strip().lower() for l in (preferred_language or "").split(",") if l.strip()]

        has_lang_filter = bool(pref_langs) and ("any" not in pref_langs)

        def matches_language(book):
            if not has_lang_filter:
                return True
            book_lang = (book.language or "").lower()
            if not book_lang:
                return True
            return any(l in book_lang for l in pref_langs)

        pref_fmt = (preferred_format or "").strip().upper()
        has_fmt = bool(pref_fmt and pref_fmt != "ANY")

        def matches_fmt(book):
            if not has_fmt:
                return True
            return (getattr(book, "extension", "") or "").strip().upper() == pref_fmt

        if filter_mode == "Strict":
            strict_list = [b for b in books if matches_language(b) and matches_fmt(b)]
            return strict_list

        # Prioritize Mode: score items by format match, language match, and query relevance
        query_words = [w.lower() for w in _RE_WORD.findall(query or "") if len(w) > 2]

        def get_score(book):
            score = 0
            if has_fmt and matches_fmt(book):
                score += 2000
            if has_lang_filter and matches_language(book):
                score += 1000
            # Query relevance boost
            title_lower = (book.title or "").lower()
            author_lower = (book.author or "").lower()
            for w in query_words:
                if w in title_lower:
                    score += 5
                if w in author_lower:
                    score += 3
            return score

        # Sort descending by score, maintaining original order for ties
        return sorted(books, key=get_score, reverse=True)

    def resolve_details(self, detail_url, timeout=None):
        """
        Visits the detail / ads page to retrieve the authenticated direct download URL
        and high-res cover image URL.
        """
        if not detail_url:
            return None, None

        if "api.bookracy.com" in detail_url:
            # Bookracy API already returns the direct download link in detail_url
            # The cover is typically resolved separately or stored in the book object
            return detail_url, ""

        t = timeout or self.timeout
        b = self._get_browser()
        
        # Inject dynamic Referer to bypass anti-scraper mechanisms (e.g. on libgen.li)
        parsed = urlparse(detail_url)
        referer = f"{parsed.scheme}://{parsed.netloc}/"
        b.addheaders = [("User-Agent", self.USER_AGENT), ("Referer", referer)]
        
        try:
            with self._open_url(b, detail_url, timeout=t) as resp:
                soup = BeautifulSoup(_read_capped(resp, _MAX_HTML_BYTES), HTML_PARSER)

            # Extract direct get.php link
            get_link = soup.select_one('a[href*="get.php"]')
            if not get_link:
                # Look for links containing common download text/URLs
                for a in soup.find_all("a"):
                    text = a.get_text(strip=True).upper()
                    href = a.get("href", "")
                    if text in ["GET", "CLOUDFLARE", "IPFS.IO", "PINATA", "DOWNLOAD"] and href:
                        get_link = a
                        break
                    if "library.lol/main/" in href or "libgen.me/item/detail/" in href:
                        get_link = a
                        break

            download_url = (
                urljoin(detail_url, get_link["href"]) if get_link and get_link.get("href") else None
            )

            # Removed debug HTML dump

            # Extract cover image (ignore blank.png if possible)
            cover_url = None
            for img in soup.select('img[src*="cover"], td img'):
                src = img.get("src", "")
                if src and "blank.png" not in src:
                    cover_url = urljoin(detail_url, src)
                    break

            return download_url, cover_url
        except Exception:
            return None, None

    def download_file(self, download_url, destination_path, progress_callback=None, abort_check=None, referer=None):
        """
        Streams a remote file to destination_path with chunked writing.
        Calls progress_callback(bytes_read, total_bytes) on each chunk.
        """
        import mechanize
        b = self._get_browser()
        parsed_dl = urlparse(download_url)
        is_bookracy = "api.bookracy.com" in download_url
        headers = {
            "User-Agent": self.USER_AGENT,
            "Connection": "keep-alive",
            "Referer": referer or ("https://bookracy.com/" if is_bookracy else f"{parsed_dl.scheme}://{parsed_dl.netloc}/"),
            "Accept": "application/json, */*" if is_bookracy else "*/*",
            "Accept-Encoding": "identity",
        }
        if is_bookracy:
            headers["Origin"] = "https://bookracy.com"

        req = mechanize.Request(download_url, headers=headers)
        dl_timeout = max(self.timeout * 3, 60) if is_bookracy else self.timeout * 3
        tmp_path = f"{destination_path}.tmp"
        try:
            with self._open_url(b, req, timeout=dl_timeout) as resp:
                total_bytes = 0
                try:
                    total_bytes = int(resp.headers.get("Content-Length", 0))
                except (ValueError, TypeError):
                    total_bytes = 0

                bytes_read = 0
                chunk_size = 512 * 1024  # 512 KB buffer for high-throughput streaming
                start_time = time.time()

                last_cb_time = 0.0

                with open(tmp_path, "wb") as f:
                    while True:
                        if abort_check and abort_check():
                            raise Exception("Stopped by user")
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        bytes_read += len(chunk)
                        if progress_callback:
                            now = time.time()
                            if now - last_cb_time >= 0.1 or bytes_read == total_bytes:
                                elapsed = now - start_time
                                speed_kb = (bytes_read / 1024) / elapsed if elapsed > 0 else 0
                                progress_callback(bytes_read, total_bytes, speed_kb)
                                last_cb_time = now

                if bytes_read == 0 or (total_bytes > 0 and bytes_read != total_bytes):
                    raise Exception(f"Incomplete download: got {bytes_read}/{total_bytes} bytes")

                # Only publish the file after the whole stream verified.
                os.replace(tmp_path, destination_path)

                if progress_callback:
                    elapsed = max(time.time() - start_time, 0.001)
                    progress_callback(bytes_read, total_bytes or bytes_read, bytes_read / 1024 / elapsed)

                elapsed = time.time() - start_time
                if elapsed > 0 and bytes_read > 0:
                    final_speed_kb = (bytes_read / 1024.0) / elapsed
                    self._record_cdn_speed(download_url, final_speed_kb)

                return destination_path
        except Exception:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    def _record_cdn_speed(self, stream_url, speed_kb):
        host = urlparse(stream_url or "").netloc
        if not host or speed_kb <= 0:
            return
        try:
            from calibre_plugins.libgen_store.config import record_cdn_speed
            record_cdn_speed(host, speed_kb)
        except Exception:
            try:
                from config import record_cdn_speed
                record_cdn_speed(host, speed_kb)
            except Exception:
                pass

    def _get_recorded_cdn_speeds(self):
        try:
            from calibre_plugins.libgen_store.config import get_fastest_cdns
            return dict(get_fastest_cdns())
        except Exception:
            try:
                from config import get_fastest_cdns
                return dict(get_fastest_cdns())
            except Exception:
                return {}

    def _source_speed_score(self, source, recorded_speeds=None):
        if recorded_speeds is None:
            recorded_speeds = self._get_recorded_cdn_speeds()
        stream_host = urlparse(source.get("stream_url", "")).netloc.lower()
        learned_speed = float(recorded_speeds.get(stream_host, 0.0) or 0.0)
        probe_speed = float(source.get("probe_speed_kb", 0.0) or 0.0)
        return max(learned_speed, probe_speed)

    def _rank_sources_by_throughput(self, sources):
        recorded_speeds = self._get_recorded_cdn_speeds()
        return sorted(
            sources,
            key=lambda source: self._source_speed_score(source, recorded_speeds),
            reverse=True,
        )

    def get_fallback_detail_urls(self, detail_url):
        """
        Extracts the MD5 and path from a detail URL and constructs equivalent URLs
        across all configured mirrors for robust auto-failover, prioritizing the last successful mirror.
        """

        if not detail_url:
            return []

        urls = []
        parsed = urlparse(detail_url)
        source_host = parsed.netloc.lower()
        md5_match = _RE_MD5.search(detail_url)
        md5 = md5_match.group(1) if md5_match else None

        last_succ = ""
        try:
            from calibre_plugins.libgen_store.config import prefs
            last_succ = prefs.get("last_successful_mirror", "").strip().rstrip("/")
        except Exception:
            pass

        ordered_mirrors = list(self.mirrors)
        if last_succ:
            clean_last = last_succ.rstrip("/")
            ordered_mirrors = [clean_last] + [m for m in ordered_mirrors if m.rstrip("/") != clean_last]

        if md5:
            urls.append(f"https://library.lol/main/{md5}")
            urls.append(f"https://libgen.me/item/detail/{md5}")
            
        for m in ordered_mirrors:
            clean_m = _clean_mirror_url(m)
            if not clean_m:
                continue

            target_host = urlparse(clean_m).netloc.lower()
            is_modern_target = any(
                target_host.endswith(h)
                for h in ("libgen.li", "libgen.me", "libgen.vg", "libgen.gl", "libgen.bz", "libgen.la")
            )
            is_classic_target = any(target_host.endswith(h) for h in ("libgen.is", "libgen.rs", "libgen.st"))
            is_ads_path = parsed.path.startswith(("/ads.php", "/index.php"))
            is_me_detail_path = parsed.path.startswith("/item/detail/")
            is_classic_path = parsed.path.startswith(("/book/index.php", "/book/"))
            can_reuse_path = (
                (is_modern_target and is_ads_path)
                or (target_host.endswith("libgen.me") and is_me_detail_path)
                or (is_classic_target and is_classic_path)
            )
            if parsed.path and can_reuse_path and not parsed.path.startswith("/main/"):
                v1 = f"{clean_m}{parsed.path}"
                if parsed.query:
                    v1 += f"?{parsed.query}"
                if v1 not in urls:
                    urls.append(v1)

            if md5:
                v2 = f"{clean_m}/ads.php?md5={md5}"
                if v2 not in urls:
                    urls.append(v2)
                if clean_m.endswith("libgen.me"):
                    v3 = f"{clean_m}/item/detail/{md5}"
                    if v3 not in urls:
                        urls.append(v3)

        if md5 and f"https://libgen.li/ads.php?md5={md5}" not in urls:
            urls.append(f"https://libgen.li/ads.php?md5={md5}")

        if detail_url not in urls:
            urls.append(detail_url)

        return urls

    def _probe_source(self, url, timeout=10):
        """
        Probes a candidate mirror detail URL, resolves direct link,
        follows redirect to CDN stream URL, checks range support and Content-Length.
        Samples the first 64 KB to validate the stream and estimate CDN throughput.
        Returns dict with mirror info or None.
        """
        try:
            host = urlparse(url).netloc
            download_url, cover_url = self.resolve_details(url, timeout=timeout)
            if not download_url:
                return None

            b = self._get_browser()
            with self._open_url(b, download_url, timeout=timeout) as resp:
                stream_url = resp.geturl()
                headers = resp.info()
    
                try:
                    total_bytes = int(headers.get("Content-Length", 0))
                except (ValueError, TypeError):
                    total_bytes = 0
    
                accepts_ranges = "bytes" in headers.get("Accept-Ranges", "").lower()
    
                sample_start = time.time()
                sample = resp.read(64 * 1024)
                sample_elapsed = max(time.time() - sample_start, 0.001)
                probe_speed_kb = (len(sample) / 1024.0) / sample_elapsed if sample else 0.0

            return {
                "host": host,
                "detail_url": url,
                "direct_url": download_url,
                "stream_url": stream_url,
                "total_bytes": total_bytes,
                "accepts_ranges": accepts_ranges,
                "probe_speed_kb": probe_speed_kb,
                "cover_url": cover_url,
            }
        except Exception:
            return None

    def _download_segment(
        self,
        candidate_stream_urls,
        start_byte,
        end_byte,
        part_path,
        progress_chunk_cb=None,
        abort_check=None,
        user_agent=None,
        referer=None,
    ):
        """
        Downloads a byte range [start_byte, end_byte] to part_path with multi-source failover.
        Uses per-segment User-Agent rotation and anti-throttle headers with correct mirror referer.
        """
        import mechanize
        expected_len = end_byte - start_byte + 1
        last_err = None
        ua = user_agent or self.USER_AGENT

        for stream_url in candidate_stream_urls:
            if abort_check and abort_check():
                raise Exception("Stopped by user")

            bytes_written = 0
            chunk_size = 512 * 1024  # 512 KB buffer for segment streaming
            start_time = time.time()

            try:
                b = self._get_browser()
                # Use provided mirror referer, or fallback to mirror origin
                parsed_stream = urlparse(stream_url)
                ref_header = referer or f"{parsed_stream.scheme}://{parsed_stream.netloc}/"
                req = mechanize.Request(
                    stream_url,
                    headers={
                        "Range": f"bytes={start_byte}-{end_byte}",
                        "Accept-Encoding": "identity",
                        "User-Agent": ua,
                        "Connection": "keep-alive",
                        "Referer": ref_header,
                        "Accept": "*/*",
                    },
                )
                with self._open_url(b, req, timeout=self.timeout * 2) as resp:
                    code = getattr(resp, "code", 200)
                    content_range = resp.headers.get("Content-Range", "")
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+|\*)", content_range.strip())
                    if code != 206 or not match or (
                        int(match.group(1)), int(match.group(2))
                    ) != (start_byte, end_byte):
                        raise Exception(f"Invalid range response: HTTP {code}, {content_range!r}")
    
                    with open(part_path, "wb") as f:
                        while True:
                            if abort_check and abort_check():
                                raise Exception("Stopped by user")
                            chunk = resp.read(chunk_size)
                            if not chunk:
                                break
                            if bytes_written + len(chunk) > expected_len:
                                raise Exception("Range response exceeded requested size")
                            f.write(chunk)
                            bytes_written += len(chunk)
                            if progress_chunk_cb:
                                progress_chunk_cb(len(chunk))

                if expected_len > 0 and bytes_written != expected_len:
                    raise Exception(
                        f"Incomplete segment: got {bytes_written}/{expected_len} bytes"
                    )

                elapsed = max(time.time() - start_time, 0.001)
                self._record_cdn_speed(stream_url, (bytes_written / 1024.0) / elapsed)
                return part_path
            except Exception as e:
                last_err = e
                if progress_chunk_cb and bytes_written:
                    progress_chunk_cb(-bytes_written)
                if os.path.exists(part_path):
                    try:
                        os.remove(part_path)
                    except Exception:
                        pass
                continue

        raise Exception(f"Segment {start_byte}-{end_byte} failed on all sources: {last_err}")

    def _segmented_download(
        self,
        range_sources,
        destination_path,
        total_bytes,
        cover_url,
        log_callback=None,
        progress_callback=None,
        link_callback=None,
        abort_check=None,
    ):
        """
        Executes parallel segmented download across multiple working mirrors,
        pieces the parts together, and verifies integrity.
        """
        # Empirical benchmark results on booksdl.lc (Cloudflare):
        # 8 concurrent segments triggers HTTP 503 / read timeouts from connection flood.
        # 2 to 3 concurrent connections is the sweet spot that delivers stable 40-60 KB/s
        # without triggering CDN rate-limiting defenses.
        if total_bytes < 2 * 1024 * 1024:
            num_segments = 2
        else:
            num_segments = min(3, max(2, len(range_sources)))
        part_size = total_bytes // num_segments
        ranges = []
        for i in range(num_segments):
            start = i * part_size
            end = total_bytes - 1 if i == num_segments - 1 else (i + 1) * part_size - 1
            ranges.append((start, end))

        ranked_sources = self._rank_sources_by_throughput(range_sources)
        source_hosts = list({urlparse(s["stream_url"]).netloc or s["host"] for s in ranked_sources})
        if log_callback:
            log_callback(
                f"⚡ Piece-together active: {num_segments} parallel segments across {', '.join(source_hosts)} (UA rotation on)"
            )

        if link_callback:
            link_callback(ranked_sources[0]["stream_url"], "segmented")

        all_stream_urls = [s["stream_url"] for s in ranked_sources]

        progress_lock = threading.Lock()
        shared_bytes = [0]
        start_time = time.time()
        last_cb = [0.0]

        def on_chunk(chunk_len):
            with progress_lock:
                shared_bytes[0] += chunk_len
                current = shared_bytes[0]
                now = time.time()
                
                if progress_callback:
                    if now - last_cb[0] >= 0.1 or current == total_bytes:
                        elapsed = now - start_time
                        speed_kb = (current / 1024) / elapsed if elapsed > 0 else 0
                        progress_callback(current, total_bytes, speed_kb)
                        last_cb[0] = now

        primary_source = ranked_sources[0]
        mirror_host = primary_source.get("host") or urlparse(primary_source.get("detail_url", "")).netloc
        mirror_referer = f"https://{mirror_host}/" if mirror_host else None

        part_paths = [f"{destination_path}.part{i}" for i in range(num_segments)]

        def worker(idx):
            start, end = ranges[idx]
            rotated_urls = all_stream_urls[idx:] + all_stream_urls[:idx]
            part_path = part_paths[idx]
            # Each segment gets a distinct User-Agent from the pool
            seg_ua = self._UA_POOL[idx % len(self._UA_POOL)]
            return self._download_segment(
                rotated_urls,
                start,
                end,
                part_path,
                progress_chunk_cb=on_chunk,
                abort_check=abort_check,
                user_agent=seg_ua,
                referer=mirror_referer,
            )

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=num_segments) as pool:
                futures = [pool.submit(worker, i) for i in range(num_segments)]
                for fut in concurrent.futures.as_completed(futures):
                    if abort_check and abort_check():
                        raise Exception("Stopped by user")
                    fut.result()

            if abort_check and abort_check():
                raise Exception("Stopped by user")

            if log_callback:
                log_callback(f"Piecing together {num_segments} segments into complete file...")

            dest_dir = os.path.dirname(destination_path)
            if dest_dir and not os.path.exists(dest_dir):
                os.makedirs(dest_dir, exist_ok=True)

            with open(destination_path, "wb") as outfile:
                for part_path in part_paths:
                    with open(part_path, "rb") as infile:
                        shutil.copyfileobj(infile, outfile, length=512 * 1024)
                    try:

                        os.remove(part_path)
                    except Exception:
                        pass

            final_size = os.path.getsize(destination_path)
            if total_bytes > 0 and final_size != total_bytes:
                raise Exception(f"Reassembled file size mismatch: expected {total_bytes}, got {final_size}")

            if log_callback:
                log_callback(f"✓ Reassembled complete file ({final_size:,} bytes) across {num_segments} mirrors.")

            try:
                try:
                    from calibre_plugins.libgen_store.config import record_successful_mirror
                except (ImportError, ModuleNotFoundError):
                    from config import record_successful_mirror
                for s in ranked_sources[:num_segments]:
                    record_successful_mirror(f"https://{s['host']}")
            except Exception:
                pass

            return destination_path, cover_url

        except Exception as e:
            for p in part_paths:
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
            if os.path.exists(destination_path):
                try:
                    os.remove(destination_path)
                except Exception:
                    pass
            raise e

    def _find_alternative_md5_by_title(self, current_md5, title, author=None, ext=None, log_callback=None):
        """
        Lean secondary fallback: when primary MD5 fails across all mirrors,
        queries 1 reliable mirror by Title to discover alternative working MD5 hashes.
        Uses minimal network resources (1 query).
        """
        if not title or len(title.strip()) < 3:
            return None

        # Clean title: take first segment before punctuation/subtitles
        clean_title = re.split(r'[:(;,]', title)[0].strip()
        if len(clean_title) < 3:
            clean_title = title.strip()[:40]

        if log_callback:
            log_callback(f"🔍 Lean fallback: searching mirror for alternative upload of \"{clean_title[:35]}\"...")

        clean_mirrors = [m.strip().rstrip("/") for m in self.mirrors if m.strip()]
        if not clean_mirrors:
            return None

        target_mirror = clean_mirrors[0]
        try:
            b = self._get_browser()
            query_url = f"{target_mirror}/index.php?req={quote_plus(clean_title)}&columns%5B%5D=t&res=10"
            with self._open_url(b, query_url, timeout=8) as resp:
                html = _read_capped(resp, _MAX_HTML_BYTES)
            soup = BeautifulSoup(html, HTML_PARSER)
            candidate_books = self._parse_search_page(soup, target_mirror)

            target_ext = (ext or "").lower()
            for cand in candidate_books:
                if target_ext and (cand.extension or "").lower() != target_ext:
                    continue
                m = _RE_MD5.search(cand.detail_url)
                cand_md5 = m.group(1).lower() if m else None
                if cand_md5 and cand_md5 != (current_md5 or "").lower():
                    if log_callback:
                        log_callback(f"✓ Found alternative upload (MD5: {cand_md5[:8]}...) via title search.")
                    return cand.detail_url
        except Exception as e:
            if log_callback:
                log_callback(f"Alternative title search skipped ({e}).")
        return None

    def _find_bookracy_fallback(self, current_md5, title, author=None, ext=None, log_callback=None):
        return BookracyProvider(timeout=self.timeout).find_fallback(
            current_md5, title, author=author, ext=ext, log_callback=log_callback
        )

    def resolve_and_download(
        self,
        detail_url,
        destination_path,
        book_title=None,
        book_author=None,
        book_ext=None,
        log_callback=None,
        progress_callback=None,
        link_callback=None,
        abort_check=None,
        fast_mode=False,
        allow_bookracy=True,
        force_bookracy=False,
    ):
        """
        Resolves direct download links and streams files.
        Concurrently probes candidate mirrors, downloads via multi-threaded segmented
        piece-together if supported, with automatic failover to single-stream mirror downloads.
        In fast_mode: uses 3s probe timeout and skips directly to failed list without long fallback chains.
        """

        # Check if detail_url is already a direct Bookracy download link
        if detail_url and "api.bookracy.com" in detail_url:
            if log_callback:
                log_callback(f"⚡ Direct Bookracy stream: downloading \"{book_title or 'Book'}\" via Bookracy...")
            if link_callback:
                link_callback(detail_url, "streaming")
            self.download_file(
                detail_url,
                destination_path,
                progress_callback=progress_callback,
                abort_check=abort_check,
                referer="https://bookracy.com/",
            )
            if log_callback:
                log_callback("✓ Download completed successfully via Bookracy.")
            return destination_path, ""

        if force_bookracy:
            if log_callback:
                log_callback(f"⚡ Force Bookracy: resolving \"{book_title or 'Book'}\" directly via Bookracy...")
            cur_md5_match = _RE_MD5.search(detail_url) if detail_url else None
            cur_md5 = cur_md5_match.group(1) if cur_md5_match else None
            br_url, br_cover = self._find_bookracy_fallback(
                cur_md5, book_title, author=book_author, ext=book_ext, log_callback=log_callback
            )
            if br_url:
                if link_callback:
                    link_callback(br_url, "streaming")
                self.download_file(
                    br_url,
                    destination_path,
                    progress_callback=progress_callback,
                    abort_check=abort_check,
                    referer="https://bookracy.com/",
                )
                if log_callback:
                    log_callback("✓ Download completed successfully via Bookracy.")
                return destination_path, br_cover
            raise Exception("Bookracy retry failed: book not found on Bookracy")

        candidate_urls = self.get_fallback_detail_urls(detail_url)
        if not candidate_urls:
            raise Exception("No candidate mirror URLs found")

        probe_timeout = 3.0 if fast_mode else 10.0
        if log_callback:
            mode_tag = " [Fast Mode]" if fast_mode else ""
            log_callback(f"Probing {len(candidate_urls)} candidate mirrors concurrently for MD5 file{mode_tag}...")

        # Step 1: Concurrently probe candidate mirrors
        working_sources = []
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(len(candidate_urls), 5))
        futures = {}
        try:
            futures = {pool.submit(self._probe_source, u, probe_timeout): u for u in candidate_urls}
            for fut in concurrent.futures.as_completed(futures):
                if abort_check and abort_check():
                    raise Exception("Stopped by user")
                try:
                    res = fut.result()
                    if res:
                        working_sources.append(res)
                        if log_callback:
                            log_callback(f"✓ Mirror {res['host']} online (size: {res['total_bytes']:,} bytes, range: {res['accepts_ranges']})")
                        # One working stream is enough — segmented download
                        # now works with a single CDN source via parallel
                        # range requests with rotated User-Agents.
                        if len({s['stream_url'] for s in working_sources}) >= 1:
                            break
                except Exception:
                    pass
        finally:
            for future in futures:
                future.cancel()
            pool.shutdown(wait=False)

        # Fast Mode check: if no responsive mirrors after fast probe, skip immediately
        if fast_mode and not working_sources:
            raise Exception("Skipped (troubled / unresponsive mirrors in fast mode)")

        # Step 2: Check if multi-segment parallel download is viable
        # Lowered threshold: segmented mode benefits even small files because
        # the CDN throttles per-connection bandwidth.
        range_sources = [
            s for s in working_sources
            if s.get("accepts_ranges") and s.get("total_bytes", 0) > 50 * 1024
        ]

        # Only combine equal-sized objects, and avoid duplicate CDN streams.
        if range_sources:
            expected_size = range_sources[0]["total_bytes"]
            unique_sources = {}
            for source in range_sources:
                if source["total_bytes"] == expected_size:
                    unique_sources.setdefault(source["stream_url"], source)
            range_sources = list(unique_sources.values())

            # Expand CDN hostnames: if we have cdn2.booksdl.lc, also try
            # cdn1, cdn3, cdn4 — same file is often mirrored across edges.
            expanded = list(range_sources)
            for src in range_sources:
                parsed_stream = urlparse(src["stream_url"])
                host = parsed_stream.netloc
                # Match cdn<N>.domain pattern
                import re as _re
                cdn_match = _re.match(r'^cdn(\d+)\.(.+)$', host)
                if cdn_match:
                    base_domain = cdn_match.group(2)
                    for n in range(1, 5):
                        alt_host = f"cdn{n}.{base_domain}"
                        if alt_host == host:
                            continue
                        alt_url = parsed_stream._replace(netloc=alt_host).geturl()
                        if alt_url not in {s["stream_url"] for s in expanded}:
                            alt_src = dict(src)
                            alt_src["stream_url"] = alt_url
                            alt_src["host"] = alt_host
                            expanded.append(alt_src)
            range_sources = expanded

        # Single source is sufficient — we split byte ranges across 8 parallel
        # connections to the same CDN, each with a rotated User-Agent.
        if len(range_sources) >= 1:
            try:
                total_bytes = range_sources[0]["total_bytes"]
                cover_url = next((s["cover_url"] for s in range_sources if s.get("cover_url")), None)
                return self._segmented_download(
                    range_sources,
                    destination_path,
                    total_bytes,
                    cover_url,
                    log_callback=log_callback,
                    progress_callback=progress_callback,
                    link_callback=link_callback,
                    abort_check=abort_check,
                )
            except Exception as seg_err:
                if abort_check and abort_check():
                    raise Exception("Stopped by user")
                if fast_mode:
                    raise Exception(f"Skipped (fast mode segmented error: {seg_err})")
                if log_callback:
                    log_callback(f"⚠ Segmented download error ({seg_err}). Falling back to single-stream...")

        # Step 3: Fallback - single stream download from first working source or sequential failover
        if working_sources:
            for src in working_sources:
                if abort_check and abort_check():
                    raise Exception("Stopped by user")
                host = src["host"]
                if link_callback:
                    link_callback(src["stream_url"], "streaming")
                if log_callback:
                    log_callback(f"Streaming directly via {host}...")
                try:
                    self.download_file(
                        src["stream_url"],
                        destination_path,
                        progress_callback=progress_callback,
                        abort_check=abort_check,
                        referer=f"https://{host}/",
                    )
                    if log_callback:
                        log_callback(f"✓ Download completed successfully via {host}.")
                    try:
                        try:
                            from calibre_plugins.libgen_store.config import record_successful_mirror
                        except (ImportError, ModuleNotFoundError):
                            from config import record_successful_mirror
                        record_successful_mirror(f"https://{host}")
                    except Exception:
                        pass
                    return destination_path, src.get("cover_url")
                except Exception as stream_err:
                    if abort_check and abort_check():
                        raise Exception("Stopped by user")
                    if fast_mode:
                        raise Exception(f"Skipped (fast mode stream error on {host}: {stream_err})")
                    if log_callback:
                        log_callback(f"Stream error on {host}: {stream_err}. Retrying next source...")
                    continue

        # In Fast Mode, skip long sequential fallback chain
        if fast_mode:
            raise Exception("Skipped (fast mode: all online candidate mirrors failed)")

        # Step 4: Lean Secondary Fallback (Non-MD5 Title Search) before exhaustive sequential probe
        if not working_sources and book_title:
            cur_md5_match = _RE_MD5.search(detail_url)
            cur_md5 = cur_md5_match.group(1) if cur_md5_match else None
            alt_url = self._find_alternative_md5_by_title(
                cur_md5, book_title, author=book_author, ext=book_ext, log_callback=log_callback
            )
            if alt_url:
                return self.resolve_and_download(
                    alt_url,
                    destination_path,
                    book_title=None,
                    book_author=None,
                    book_ext=None,
                    log_callback=log_callback,
                    progress_callback=progress_callback,
                    link_callback=link_callback,
                    abort_check=abort_check,
                    fast_mode=fast_mode,
                )

        # Step 5: Sequential fallback across all candidate URLs if probe missed anything
        last_error = None
        for url in candidate_urls:
            if abort_check and abort_check():
                raise Exception("Stopped by user")

            host = urlparse(url).netloc
            if link_callback:
                link_callback(url, "resolving")
            if log_callback:
                log_callback(f"Trying mirror link (sequential fallback): {url}")

            download_url, cover_url = self.resolve_details(url, timeout=10)
            if abort_check and abort_check():
                raise Exception("Stopped by user")

            if not download_url:
                continue

            if link_callback:
                link_callback(download_url, "streaming")

            try:
                self.download_file(
                    download_url,
                    destination_path,
                    progress_callback=progress_callback,
                    abort_check=abort_check,
                    referer=f"https://{host}/",
                )
                if log_callback:
                    log_callback(f"✓ Download completed successfully via {host}.")
                try:
                    try:
                        from calibre_plugins.libgen_store.config import record_successful_mirror
                    except (ImportError, ModuleNotFoundError):
                        from config import record_successful_mirror
                    record_successful_mirror(f"https://{host}")
                except Exception:
                    pass
                return destination_path, cover_url
            except Exception as e:
                if abort_check and abort_check():
                    raise Exception("Stopped by user")
        # Step 6: Failover to Bookracy (if enabled)
        if allow_bookracy:
            cur_md5_match = _RE_MD5.search(detail_url) if detail_url else None
            cur_md5 = cur_md5_match.group(1) if cur_md5_match else None
            if log_callback:
                log_callback("⚡ All LibGen mirrors failed. Attempting failover retry via Bookracy...")
            br_url, br_cover = self._find_bookracy_fallback(
                cur_md5, book_title, author=book_author, ext=book_ext, log_callback=log_callback
            )
            if br_url:
                if link_callback:
                    link_callback(br_url, "streaming")
                try:
                    self.download_file(
                        br_url,
                        destination_path,
                        progress_callback=progress_callback,
                        abort_check=abort_check,
                        referer="https://bookracy.com/",
                    )
                    if log_callback:
                        log_callback("✓ Download completed successfully via Bookracy failover!")
                    return destination_path, br_cover
                except Exception as e:
                    if log_callback:
                        log_callback(f"✗ Bookracy failover error: {e}")
                    last_error = e

        raise Exception(f"All mirrors failed: {last_error or 'Could not resolve download links'}")

    def ping_mirror(self, mirror_url, timeout=8):

        """
        Tests a mirror URL and measures both latency and bandwidth by downloading a small payload.
        Returns:
            (is_ok: bool, latency_ms: int, bandwidth_kb_s: float, speed_str: str, status_msg: str)
        """
        import time
        t0 = time.time()
        b = self._get_browser()
        try:
            url = mirror_url.strip().rstrip("/")
            # 1. Initial connection / TTFB latency
            with self._open_url(b, url, timeout=timeout) as resp:
                t_connected = time.time()
                latency = int((t_connected - t0) * 1000)
    
                code = getattr(resp, "code", 200)
                if code and code >= 400:
                    return False, latency, 0.0, "0 KB/s", f"HTTP {code}"
    
                # 2. Download transfer rate (bandwidth test on small payload)
                t_dl_start = time.time()
                data = _read_capped(resp, _MAX_HTML_BYTES)
                dl_time = max(time.time() - t_dl_start, 0.005)
                bytes_read = len(data)

            # If root response was empty or too small, test against a static asset
            if bytes_read < 1024:
                for test_asset in ["/favicon.ico", "/index.php", "/img/blank.png"]:
                    try:
                        asset_url = urljoin(url + "/", test_asset.lstrip("/"))
                        t_sub = time.time()
                        with self._open_url(b, asset_url, timeout=timeout) as sub_resp:
                            sub_data = _read_capped(sub_resp, _MAX_HTML_BYTES)
                            sub_time = max(time.time() - t_sub, 0.005)
                        if len(sub_data) > bytes_read:
                            bytes_read = len(sub_data)
                            dl_time = sub_time
                            break
                    except Exception:
                        continue

            if bytes_read > 0 and dl_time > 0:
                speed_kb_s = (bytes_read / 1024.0) / dl_time
                if speed_kb_s >= 1024.0:
                    speed_str = f"{speed_kb_s / 1024.0:.1f} MB/s"
                else:
                    speed_str = f"{speed_kb_s:.0f} KB/s"
            else:
                speed_kb_s = 0.0
                speed_str = "< 10 KB/s"

            return True, latency, speed_kb_s, speed_str, "Online"
        except Exception as e:
            latency = int((time.time() - t0) * 1000)
            err = str(e)
            status_msg = "Timed out" if "timed out" in err.lower() else f"Error: {err[:30]}"
            return False, latency, 0.0, "0 KB/s", status_msg


class BookracyProvider:
    """
    Dedicated provider for Bookracy (api.bookracy.com).
    Handles structured JSON search and direct streaming downloads.
    """
    MIRROR_URL = "https://api.bookracy.com"

    def __init__(self, timeout=20):
        self.timeout = timeout
        self.scraper = LibgenScraper(mirrors=[self.MIRROR_URL], timeout=timeout)

    @staticmethod
    def parse_books_json(data):
        books = []
        for res in (data.get("results") or []):
            book = LibgenBook()
            book.md5 = (res.get("md5") or "").lower()
            book.title = res.get("title") or ""
            book.author = res.get("author") or ""
            book.publisher = res.get("publisher") or ""
            book.year = res.get("year") or ""
            book.language = res.get("book_lang") or ""
            book.pages = str(res.get("pages") or "") or str(res.get("book_length") or "")
            book.size = res.get("book_size") or ""
            book.extension = (res.get("book_filetype") or "").upper()
            book.detail_url = res.get("link") or ""
            book.cover_url = res.get("book_image") or res.get("external_cover_url") or ""
            if book.title and book.md5:
                books.append(book)
        return books

    def find_fallback(self, current_md5, title, author=None, ext=None, log_callback=None):
        """
        Queries Bookracy API for an alternative download link matching the book.
        First tries exact MD5 match, then falls back to Title + Author query.
        """
        import json
        headers = {
            "User-Agent": self.scraper.USER_AGENT,
            "Accept": "application/json",
            "Origin": "https://bookracy.com",
            "Referer": "https://bookracy.com/",
        }

        # 1. Try direct MD5 lookup on Bookracy
        if current_md5:
            try:
                if log_callback:
                    log_callback(f"⚡ Probing Bookracy fallback for MD5: {current_md5[:8]}...")
                b = self.scraper._get_browser()
                b.addheaders = list(headers.items())
                query_url = f"{self.MIRROR_URL}/api/books?query={quote_plus(current_md5)}&limit=3&page=1&lang=all"
                with self.scraper._open_url(b, query_url, timeout=8) as resp:
                    data = json.loads(_read_capped(resp, _MAX_JSON_BYTES))
                    books = self.parse_books_json(data)
                    for bk in books:
                        if bk.md5 == current_md5.lower() and bk.detail_url:
                            if log_callback:
                                log_callback(f"✓ Found exact MD5 match on Bookracy: {bk.title}")
                            return bk.detail_url, bk.cover_url
            except Exception as e:
                if log_callback:
                    log_callback(f"Bookracy MD5 lookup error: {e}")

        # 2. Try Title (+ Author) search on Bookracy
        if title and len(title.strip()) >= 3:
            clean_title = re.split(r'[:(;,]', title)[0].strip()
            search_terms = clean_title
            if author and len(author.strip()) >= 2:
                clean_author = re.split(r'[,;&]', author)[0].strip()
                search_terms = f"{clean_title} {clean_author}".strip()

            try:
                if log_callback:
                    log_callback(f"⚡ Searching Bookracy fallback for \"{search_terms[:35]}\"...")
                b = self.scraper._get_browser()
                b.addheaders = list(headers.items())
                query_url = f"{self.MIRROR_URL}/api/books?query={quote_plus(search_terms)}&limit=5&page=1&lang=all"
                with self.scraper._open_url(b, query_url, timeout=10) as resp:
                    data = json.loads(_read_capped(resp, _MAX_JSON_BYTES))
                    books = self.parse_books_json(data)

                    target_ext = (ext or "").lower()
                    for bk in books:
                        if target_ext and (bk.extension or "").lower() != target_ext:
                            continue
                        if bk.detail_url:
                            if log_callback:
                                log_callback(f"✓ Found title match on Bookracy: \"{bk.title}\" [{bk.extension}]")
                            return bk.detail_url, bk.cover_url

                    if books and books[0].detail_url:
                        bk = books[0]
                        if log_callback:
                            log_callback(f"✓ Found alternative format on Bookracy: \"{bk.title}\" [{bk.extension}]")
                        return bk.detail_url, bk.cover_url
            except Exception as e:
                if log_callback:
                    log_callback(f"Bookracy title search skipped ({e}).")

        return None, None

    def search(
        self,
        query,
        search_field="",
        field="",
        category="",
        selected_mirror=None,
        max_results=5,
        preferred_language="Any",
        preferred_format="Any",
        filter_mode="Prioritize",
        unique_results=True,
        progress_callback=None,
        abort_check=None,
        partial_results_callback=None,
        auto_field_fallback=True,
        **kwargs,
    ):
        import json
        if not query or not query.strip():
            return []

        search_url = f"{self.MIRROR_URL}/api/books?query={quote_plus(query.strip())}&limit={max_results * 4}&page=1&lang=all"
        b = self.scraper._get_browser()
        b.addheaders = [
            ("User-Agent", self.scraper.USER_AGENT),
            ("Accept", "application/json"),
            ("Origin", "https://bookracy.com"),
            ("Referer", "https://bookracy.com/"),
        ]

        if progress_callback:
            try:
                progress_callback(1, 1, self.MIRROR_URL, 0, max_results)
            except Exception:
                try:
                    progress_callback(1, 1, self.MIRROR_URL)
                except Exception:
                    pass

        try:
            with self.scraper._open_url(b, search_url, timeout=self.timeout) as resp:
                data = json.loads(_read_capped(resp, _MAX_JSON_BYTES).decode("utf-8"))
                raw_books = self.parse_books_json(data)
        except Exception as e:
            if progress_callback:
                try:
                    progress_callback(1, 1, self.MIRROR_URL, 0, max_results)
                except Exception:
                    pass
            return []

        filtered = self.scraper._filter_and_rank(raw_books, preferred_language, preferred_format, filter_mode, query)
        if unique_results:
            filtered = self.scraper._deduplicate_books(filtered, preferred_format)
        results = filtered[:max_results]
        if partial_results_callback and results:
            partial_results_callback(results, self.MIRROR_URL)
        return results

    def resolve_details(self, detail_url, timeout=None):
        return detail_url, ""

    def resolve_and_download(
        self,
        detail_url,
        destination_path,
        book_title=None,
        book_author=None,
        book_ext=None,
        log_callback=None,
        progress_callback=None,
        link_callback=None,
        abort_check=None,
        fast_mode=False,
        force_bookracy=False,
        allow_bookracy=True,
    ):
        target_url = detail_url
        cover_url = ""

        if not target_url or "api.bookracy.com" not in target_url:
            cur_md5_match = _RE_MD5.search(detail_url) if detail_url else None
            cur_md5 = cur_md5_match.group(1) if cur_md5_match else None
            target_url, cover_url = self.find_fallback(
                cur_md5, book_title, author=book_author, ext=book_ext, log_callback=log_callback
            )

        if not target_url:
            raise Exception("Bookracy stream link unavailable for this title")

        if link_callback:
            link_callback(target_url, "streaming")
        if log_callback:
            log_callback(f"⚡ Streaming from Bookracy: {book_title or 'Book'}...")

        try:
            self.scraper.download_file(
                target_url,
                destination_path,
                progress_callback=progress_callback,
                abort_check=abort_check,
                referer="https://bookracy.com/",
            )
            if log_callback:
                log_callback("✓ Download completed successfully via Bookracy.")
            return destination_path, cover_url
        except Exception as err:
            if log_callback:
                log_callback(f"✗ Bookracy download error: {err}")
            raise Exception(f"Bookracy stream failed ({err})")

    def ping_mirror(self, mirror_url=None, timeout=8):
        return self.scraper.ping_mirror(self.MIRROR_URL, timeout=timeout)


class DualEngineProvider:
    """
    Aggregates LibGen mirrors with automatic Bookracy fallback.
    """
    def __init__(self, mirrors=None, timeout=20):
        self.timeout = timeout
        self.libgen = LibgenScraper(mirrors=mirrors, timeout=timeout)
        self.bookracy = BookracyProvider(timeout=timeout)

    def search(self, query, **kwargs):
        results = self.libgen.search(query, **kwargs)
        if not results:
            try:
                from calibre_plugins.libgen_store.config import prefs
            except ImportError:
                from config import prefs
            if bool(prefs.get("bookracy_enabled", True)):
                log_cb = kwargs.get("log_callback")
                if log_cb:
                    try:
                        log_cb("LibGen returned 0 results. Fallback searching Bookracy...")
                    except Exception:
                        pass
                results = self.bookracy.search(query, **kwargs)
        return results

    def resolve_and_download(self, detail_url, destination_path, **kwargs):
        try:
            # Prevent duplicate keyword arguments when workers already pass
            # allow_bookracy, while keeping the wrapper's fallback in control.
            libgen_kwargs = dict(kwargs)
            libgen_kwargs["allow_bookracy"] = False
            return self.libgen.resolve_and_download(detail_url, destination_path, **libgen_kwargs)
        except Exception as e:
            if not kwargs.get("allow_bookracy", True):
                raise e
            try:
                from calibre_plugins.libgen_store.config import prefs
            except ImportError:
                from config import prefs
            if not bool(prefs.get("bookracy_enabled", True)):
                raise e
            cb = kwargs.get("log_callback")
            if cb:
                cb(f"LibGen download failed ({e}). Retrying via Bookracy...")
            md5_m = _RE_MD5.search(detail_url) if detail_url else None
            current_md5 = md5_m.group(1) if md5_m else None
            br_url, br_cover = self.bookracy.find_fallback(
                current_md5, kwargs.get("book_title"), kwargs.get("book_author"), kwargs.get("book_ext"), cb
            )
            if br_url:
                return self.bookracy.resolve_and_download(br_url, destination_path, **kwargs)
            raise e

    def ping_mirror(self, mirror_url=None, timeout=8):
        return self.libgen.ping_mirror(mirror_url or "https://libgen.li", timeout=timeout)


def get_scraper(backend=None, mirrors=None, timeout=20):
    """
    Factory function returning the active scraper provider based on backend setting:
    'libgen', 'bookracy', or 'dual'.
    """
    if not backend:
        try:
            from calibre_plugins.libgen_store.config import get_active_backend
            backend = get_active_backend()
        except Exception:
            try:
                from config import get_active_backend
                backend = get_active_backend()
            except Exception:
                backend = "libgen"

    try:
        from calibre_plugins.libgen_store.config import prefs
        bookracy_enabled = bool(prefs.get("bookracy_enabled", True))
    except Exception:
        try:
            from config import prefs
            bookracy_enabled = bool(prefs.get("bookracy_enabled", True))
        except Exception:
            bookracy_enabled = True

    if backend == "bookracy" and bookracy_enabled:
        return BookracyProvider(timeout=timeout)
    elif backend == "dual":
        return DualEngineProvider(mirrors=mirrors, timeout=timeout)
    else:
        return LibgenScraper(mirrors=mirrors, timeout=timeout)
