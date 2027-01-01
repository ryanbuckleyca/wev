"""Let a person complete a site's bot check when a posting is behind one.

With ``--vpn`` in a terminal, a page that answers a plain request with a check
(Cloudflare's "Just a moment…") is opened in a visible browser, and the scraper
waits while the person completes it. Nothing here tries to pass a check itself.
"""

from __future__ import annotations

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from utils.env import is_truthy_env
from utils.log import scraper_log

# Many checks clear by themselves in a normal browser within a few seconds.
_CLEARS_ITSELF_SECONDS = 8
_LOAD_TIMEOUT_MS = 60_000
# A site must not be able to send this browser to the person's own computer or
# network. Checked by the browser itself, so it covers redirects too.
_PRIVATE_HOSTS = (
    "localhost", "*.localhost", "localhost.", "*.localhost.", "127.*", "0.*", "10.*", "192.168.*", "169.254.*",
    *(f"172.{n}.*" for n in range(16, 32)),
    "[*",  # any IPv6 address written out
)
BLOCK_PRIVATE_HOSTS = "--host-resolver-rules=" + ", ".join(f"MAP {h} ~NOTFOUND" for h in _PRIVATE_HOSTS)


def challenge_in(title: str, html: str, url: str) -> str | None:
    """Describe the bot check a page is showing, or None."""
    title, content = title.lower(), html.lower()
    # We check title explicitly to avoid false positives when CF scripts are present but the page loaded successfully
    if "cloudflare" in title or "attention required" in title or "just a moment" in title:
        return "Cloudflare challenge page detected"
    # SiteGround's check redirects to this address (seen on csi).
    if "/.well-known/sgcaptcha/" in url:
        return "Bot challenge page detected"

    challenge_indicators = [
        "checking your browser",
        "please wait while we check",
        "verify you are human",
        'class="cf-challenge"',
        "/.well-known/sgcaptcha/",
    ]
    # If the title isn't a dead giveaway, check for strict challenge text in the body
    for indicator in challenge_indicators:
        # We don't just check the content, we want to make sure it's an actual challenge page
        # Usually challenge pages have very short text content
        if indicator in content and len(html) < 50000:
            return f"Bot challenge detected: '{indicator}'"
    return None


class HumanCheckBrowser:
    """One visible browser, opened at the first check and kept for the run, so a
    site the person has cleared does not ask again for its next posting.

    It has its own thread: Playwright allows one instance per thread, and a
    board's scraper is already using this one.
    """

    def __init__(self) -> None:
        self._thread: ThreadPoolExecutor | None = None
        self._playwright = None
        self._browser = None
        self._page = None
        self._skipped_sites: set[str] = set()

    @staticmethod
    def person_is_here() -> bool:
        return is_truthy_env("SCRAPER_VPN_MODE") and sys.stdin.isatty()

    def read(self, url: str) -> tuple[str, str] | None:
        """(final address, HTML) of *url* once its check is cleared, or None."""
        site = (urlsplit(url).hostname or "").lower()
        if site in self._skipped_sites or not self.person_is_here():
            return None
        try:
            if self._thread is None:
                self._thread = ThreadPoolExecutor(max_workers=1)
            challenge = self._thread.submit(self._open, url).result()
            if challenge:
                self._thread.submit(self._page.bring_to_front).result()
                scraper_log(f"🧑 {challenge}. Complete the check for {site} in the browser window.")
                answer = input("Press Enter when the page has loaded, or type s to skip this site: ")
                if answer.strip().lower() == "s":
                    self._skipped_sites.add(site)
                    return None
                challenge = self._thread.submit(self._challenge_after_loading).result()
            if challenge:
                scraper_log(f"The check for {site} is still showing, so this page was not read: {url}")
                return None
            return self._thread.submit(lambda: (self._page.url, self._page.content())).result()
        except EOFError:
            return None
        except Exception as e:
            scraper_log(f"Could not open {url} for its human check: {e}")
            return None

    def close(self) -> None:
        if self._thread is None:
            return
        self._thread.submit(self._close).result()
        self._thread.shutdown()
        self._thread = None

    # ---- on the browser's own thread ----

    def _open(self, url: str) -> str | None:
        if self._page is None or self._page.is_closed():
            self._launch()
        self._page.goto(url, wait_until="domcontentloaded", timeout=_LOAD_TIMEOUT_MS)
        return self._challenge_after_loading()

    def _launch(self) -> None:
        from playwright.sync_api import sync_playwright

        self._close()  # the person may have closed the window
        self._playwright = sync_playwright().start()
        # A person completes the check here, so change nothing about the browser:
        # no other identity, headers, language or time zone.
        self._browser = self._launch_visible()
        self._page = self._browser.new_context().new_page()

    def _launch_visible(self):
        chromium = self._playwright.chromium
        args = [BLOCK_PRIVATE_HOSTS]
        own_browser = (os.environ.get("SCRAPER_BROWSER_PATH") or "").strip()
        if own_browser:
            return chromium.launch(headless=False, executable_path=own_browser, args=args)
        try:
            return chromium.launch(headless=False, channel="chrome", args=args)
        except Exception as e:
            scraper_log(f"Chrome launch failed ({e}), falling back to Chromium")
            return chromium.launch(headless=False, args=args)

    def _challenge_after_loading(self) -> str | None:
        """The check still showing after a few seconds, or None once the page is there."""
        deadline = time.monotonic() + _CLEARS_ITSELF_SECONDS
        while True:
            try:
                self._page.wait_for_load_state("domcontentloaded", timeout=5_000)
                challenge = challenge_in(self._page.title(), self._page.content(), self._page.url)
            except Exception:  # the page is moving on from the check
                challenge = "Page still loading"
            if not challenge or time.monotonic() > deadline:
                return challenge
            self._page.wait_for_timeout(500)

    def _close(self) -> None:
        for resource, method in ((self._browser, "close"), (self._playwright, "stop")):
            try:
                if resource:
                    getattr(resource, method)()
            except Exception:
                pass
        self._browser = self._playwright = self._page = None
