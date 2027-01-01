"""A posting behind a bot check is opened for a person to complete it.

Made-up pages only: no real site or check is contacted.
"""

import http.server
import threading
from unittest.mock import MagicMock, patch

import pytest

import utils.human_check as hc
import utils.org_values as ov
from utils.human_check import HumanCheckBrowser

CHECK = "<title>Just a moment...</title><body>Enable JavaScript and cookies to continue</body>"
POSTING = "<title>Job</title><article>The full posting</article>"


@pytest.fixture
def site():
    """A local site: /job shows a check until ``cleared``; /clears-itself passes alone."""
    state = {"cleared": False, "hits": []}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state["hits"].append(self.path)
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", state["redirect"])
                self.end_headers()
                return
            html = POSTING if state["cleared"] else CHECK
            if self.path == "/clears-itself":
                html = CHECK + f"<script>setTimeout(() => document.documentElement.innerHTML = `{POSTING}`, 300)</script>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html.encode())

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()


@pytest.fixture
def human(monkeypatch):
    monkeypatch.setenv("SCRAPER_VPN_MODE", "1")
    monkeypatch.setattr("sys.stdin", MagicMock(isatty=lambda: True))
    monkeypatch.setattr(hc, "_CLEARS_ITSELF_SECONDS", 1)
    browser = HumanCheckBrowser()
    # Tests must not open a window.
    browser._launch_visible = lambda: browser._playwright.chromium.launch(headless=True)
    yield browser
    browser.close()


def _complete(site):
    def answer(_prompt):
        site["cleared"] = True
        browser_reload()
        return ""

    def browser_reload():
        browser = site["browser"]
        browser._thread.submit(browser._page.reload).result()

    return answer


def test_waits_for_the_person_then_reads_the_page(site, human):
    site["browser"] = human
    with patch("builtins.input", side_effect=_complete(site)) as asked:
        first = human.read(f"{site['url']}/job")
        # The site stays cleared in the same window, so its next posting doesn't ask.
        second = human.read(f"{site['url']}/job-2")
    asked.assert_called_once()
    assert first[0] == f"{site['url']}/job" and "The full posting" in first[1]
    assert second[0] == f"{site['url']}/job-2" and "The full posting" in second[1]


def test_does_not_ask_when_the_check_clears_by_itself(site, human):
    with patch("builtins.input") as asked:
        page = human.read(f"{site['url']}/clears-itself")
    asked.assert_not_called()
    assert "The full posting" in page[1]


def test_check_still_showing_after_enter_is_not_read_as_the_posting(site, human):
    with patch("builtins.input", return_value=""):
        assert human.read(f"{site['url']}/job") is None


def test_skipping_a_site_stops_asking_for_it(site, human):
    with patch("builtins.input", return_value="s") as asked:
        assert human.read(f"{site['url']}/job") is None
        assert human.read(f"{site['url']}/job-2") is None
    asked.assert_called_once()


def test_reopens_a_window_the_person_closed(site, human):
    site["cleared"] = True
    assert human.read(f"{site['url']}/job")
    human._thread.submit(human._browser.close).result()
    assert "The full posting" in human.read(f"{site['url']}/job-2")[1]


@pytest.mark.parametrize("vpn, tty", [("0", True), ("1", False)])
def test_opens_nothing_when_no_one_can_complete_it(site, human, monkeypatch, vpn, tty):
    monkeypatch.setenv("SCRAPER_VPN_MODE", vpn)
    monkeypatch.setattr("sys.stdin", MagicMock(isatty=lambda: tty))
    assert human.read(f"{site['url']}/job") is None
    assert site["hits"] == [] and human._thread is None


@pytest.mark.parametrize("target", ["127.0.0.1", "localhost", "localhost.", "2130706433", "[::ffff:127.0.0.1]"])
def test_a_site_cannot_send_the_window_to_this_computer(site, human, monkeypatch, target):
    """The request itself is refused, not only its answer."""
    port = site["url"].rsplit(":", 1)[1]
    site["redirect"] = f"http://{target}:{port}/private"
    monkeypatch.setattr(hc, "BLOCK_PRIVATE_HOSTS", hc.BLOCK_PRIVATE_HOSTS.replace("=", "=MAP board.test 127.0.0.1, ", 1))
    human._launch_visible = lambda: human._playwright.chromium.launch(headless=True, args=[hc.BLOCK_PRIVATE_HOSTS])
    assert human.read(f"http://board.test:{port}/redirect") is None
    assert site["hits"] == ["/redirect"]


# --- handing a check over from the plain page reader ---

URL = "https://board.example/jobs/coordinator/"


@pytest.fixture
def respond(monkeypatch):
    import httpx

    def set_response(status, headers, body):
        real = httpx.Client
        handler = httpx.MockTransport(lambda _r: httpx.Response(status, headers=headers, content=body))
        monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=handler, **kw))

    monkeypatch.setenv("ORG_VALUES_ALLOW_FETCH_IN_TESTS", "1")
    monkeypatch.setattr(ov, "_safe_public_url", lambda url: "127.0.0.1" not in url)
    monkeypatch.setattr(ov, "behind_human_check", set())
    return set_response


def test_page_behind_a_check_is_read_with_the_person(respond):
    respond(403, {"cf-mitigated": "challenge", "content-type": "text/html"}, CHECK.encode())
    reader = MagicMock(return_value=(URL, POSTING))
    with ov.person_reads_checks(reader):
        page = ov.http_page_fetcher(URL)
    reader.assert_called_once_with(URL)
    assert "The full posting" in page.text and page.url == URL
    assert URL not in ov.behind_human_check


def test_uncompleted_check_is_remembered(respond):
    respond(403, {"cf-mitigated": "challenge", "content-type": "text/html"}, CHECK.encode())
    assert ov.http_page_fetcher(URL) is None  # no one to ask
    assert URL in ov.behind_human_check


def test_ordinary_refusal_is_not_taken_for_a_check(respond):
    respond(403, {"content-type": "text/html"}, b"Forbidden")
    reader = MagicMock()
    with ov.person_reads_checks(reader):
        assert ov.http_page_fetcher(URL) is None
    reader.assert_not_called()
    assert URL not in ov.behind_human_check


def test_page_that_ends_on_a_private_address_is_not_used(respond):
    respond(403, {"cf-mitigated": "challenge", "content-type": "text/html"}, CHECK.encode())
    with ov.person_reads_checks(lambda _u: ("http://127.0.0.1/admin", POSTING)):
        assert ov.http_page_fetcher(URL) is None
