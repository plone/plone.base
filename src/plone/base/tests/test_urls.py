from plone.base.urls import download_url_validator
from plone.base.urls import is_valid_download_url
from plone.base.urls import link_url_validator
from plone.base.urls import redact_url
from plone.base.urls import safe_link
from zope.interface import Invalid

import unittest

# Urls that both validators refuse.
BAD_LINKS = (
    "file:///etc/passwd",
    "file:///tmp/test.ical",
    "File:///tmp/test.ical",
    "FILE:///tmp/test.ical",
    "jaVascript:alert(3)",
    "javascript%3Aalert(3)",
    "data:text/html%3bbase64,PHNjcmlwdD5hbGVydCgnWFNTJyk8L3NjcmlwdD4K",
    "mailto:someone@example.org",
    "ftp://example.org/feed",
    "ftp//ftp.example.com",
    "//example.com",
    "////example.com",
    "\\\\example.com",
    "/absolute/path",
    "relative/path",
    "https:example.org",
    '<script>alert("hi");</script>',
    "<rss><channel><title>Hi</title></channel></rss>",
    "https://example.\ncom",
    "https://example.org\nhttps://example.com",
    " https://example.com",
    "https://example.com ",
    "https://example.com/&#106;avascript:alert(1)&#x0a;",
    # Whitespace, control characters and backslashes.
    "\x01https://example.org",
    "https://example.org\x00",
    "https://example.org/a\tb",
    "https://example.org/a&#9;b",
    "https://exa mple.org/",
    "https://example.org/a\u00a0b",
    "https://example.org/\u202e",
    "https://evil.example\\@good.example/",
    "https:\\\\example.org",
    "https://[abc/",
)

# Urls that are fine as link, but that we do not want to download.
NO_DOWNLOAD_URLS = (
    "http://localhost",
    "http://localhost/feed",
    "http://backend",
    "http://host.docker.internal",
    "http://example.com:8080",
    "http://10.0.0.0.1",
    "http://172.16.0.255",
    "http://192.168.0.1",
    "http://127.0.0.1/feed",
    "http://169.254.169.254/latest/meta-data/",
    # Ports, also invalid ones.
    "http://example.com:443/",
    "http://example.com:abc/",
    "http://example.com:99999/",
    # Credentials must not hide an internal host.
    "http://user@127.0.0.1/",
    "http://user:secret@localhost/",
    "http://user:secret@10.0.0.1/",
    # Other ways to write an IP address.
    "http://127.1/",
    "http://0x7f.0.0.1/",
    "http://0x7f000001/",
    "http://2130706433/",
    "http://127.0.0.1./",
    "http://[::1]/",
    "http://[::ffff:127.0.0.1]/",
)

GOOD_URLS = (
    "",
    None,
    "http://example.com",
    "https://example.com",
    "https://plone.org/RSS",
    "http://example.org/feed.xml",
    "https://example.org./feed",
    "https://bücher.example/feed",
    "https://example.org/a%20b",
    # Credentials for basic authentication are fine.
    "https://user@example.org/feed",
    "https://user:secret@example.org/feed",
    # Watch out for false positives.
    "http://2026.ploneconf.org",
    "http://1.example.org",
    "http://0x7f.example.org",
)


class TestLinkUrlValidator(unittest.TestCase):
    def test_good(self):
        for url in GOOD_URLS + NO_DOWNLOAD_URLS:
            self.assertTrue(link_url_validator(url), url)

    def test_bad(self):
        for url in BAD_LINKS:
            with self.assertRaises(Invalid, msg=url):
                link_url_validator(url)


class TestDownloadUrlValidator(unittest.TestCase):
    def test_good(self):
        for url in GOOD_URLS:
            self.assertTrue(download_url_validator(url), url)
            self.assertTrue(is_valid_download_url(url), url)

    def test_bad(self):
        for url in BAD_LINKS + NO_DOWNLOAD_URLS:
            with self.assertRaises(Invalid, msg=url):
                download_url_validator(url)
            self.assertFalse(is_valid_download_url(url), url)

    def test_schema_constraint(self):
        from zope.schema import URI

        field = URI(constraint=download_url_validator)
        field.validate("https://plone.org/RSS")
        with self.assertRaises(Invalid):
            field.validate("http://localhost/feed")


class TestSafeLink(unittest.TestCase):
    def test_safe_link(self):
        self.assertEqual(safe_link("https://example.org/a"), "https://example.org/a")
        self.assertEqual(safe_link("http://localhost/a"), "http://localhost/a")
        self.assertEqual(safe_link("javascript:alert(1)"), "#")
        self.assertEqual(safe_link("javascript:alert(1)", default=""), "")


class TestRedactUrl(unittest.TestCase):
    def test_redact_url(self):
        redact = redact_url
        self.assertEqual(redact("https://example.org/a"), "https://example.org/a")
        self.assertEqual(
            redact("https://user@example.org/a"), "https://user@example.org/a"
        )
        self.assertEqual(
            redact("https://user:secret@example.org:8080/a?b=c"),
            "https://user:***@example.org:8080/a?b=c",
        )
        self.assertEqual(
            redact("https://user:p@ss@example.org/"), "https://user:***@example.org/"
        )
        self.assertEqual(redact("https://[abc/"), "<invalid url>")
