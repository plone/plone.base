from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from http.server import HTTPServer
from plone.base import download as download_module
from plone.base.download import download
from plone.base.download import DownloadError
from unittest import mock

import base64
import requests
import socket
import threading
import unittest

DATA = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0">
  <channel>
    <title>Some feed</title>
    <link>https://example.org</link>
    <item>
      <title>Some item</title>
      <link>https://example.org/item</link>
    </item>
  </channel>
</rss>
"""


class Handler(BaseHTTPRequestHandler):
    """Serve DATA, or what the routes of the server say.

    A route is a function that gets the handler.
    """

    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.server.hosts.append(self.headers["Host"])
        self.server.paths.append(self.path)
        self.server.request_headers.append(self.headers)
        route = self.server.routes.get(self.path)
        if route is not None:
            route(self)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/rss+xml")
        self.send_header("Content-Length", str(len(DATA)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(DATA)

    def send_chunked(self, data, chunk_size):
        self.send_response(200)
        self.send_header("Content-Type", "application/rss+xml")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        for start in range(0, len(data), chunk_size):
            chunk = data[start : start + chunk_size]
            try:
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            except OSError:
                # The client stopped reading.
                return
            self.server.sent += len(chunk)
        self.wfile.write(b"0\r\n\r\n")

    def send_redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def send_status(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def log_message(self, *args):
        pass


@contextmanager
def local_server():
    """Run an http server on 127.0.0.1, on a free port."""
    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.hosts = []
    server.paths = []
    server.request_headers = []
    server.routes = {}
    server.sent = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def fake_dns(mapping):
    """Let some host names resolve to the given IP addresses."""
    real_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host, port, *args, **kwargs):
        if host in mapping:
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
                for address in mapping[host]
            ]
        return real_getaddrinfo(host, port, *args, **kwargs)

    with mock.patch.object(socket, "getaddrinfo", getaddrinfo):
        yield


@contextmanager
def allow_all_addresses():
    with mock.patch.object(download_module, "_is_allowed_address", return_value=True):
        yield


class TestAddressCheck(unittest.TestCase):
    def test_is_allowed_address(self):
        check = download_module._is_allowed_address
        for address in (
            "8.8.8.8",
            "151.101.1.69",
            "2a04:4e42::645",
        ):
            self.assertTrue(check(address), address)
        for address in (
            "127.0.0.1",
            "127.1.2.3",
            "0.0.0.0",
            "10.0.0.1",
            "172.16.0.1",
            "192.168.1.1",
            "169.254.169.254",
            "100.64.0.1",
            "224.0.0.1",
            "255.255.255.255",
            "::1",
            "::",
            "fe80::1",
            "fe80::1%eth0",
            "fc00::1",
            "fd00:ec2::254",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "not an address",
        ):
            self.assertFalse(check(address), address)

    def test_refuse_host_with_internal_address(self):
        """A host name may resolve to an internal address: refuse it."""
        with local_server() as server:
            port = server.server_address[1]
            url = f"http://some.example.org:{port}/path"
            with fake_dns({"some.example.org": ["127.0.0.1"]}):
                with self.assertRaises(requests.exceptions.ConnectionError) as cm:
                    download(url, 1000, url_validator=None)
            self.assertIn("non-public", str(cm.exception))
            self.assertEqual(server.hosts, [])

    def test_refuse_host_with_internal_address_default_validator(self):
        """The default validator accepts the url, the address check not."""
        with local_server() as server:
            with fake_dns({"some.example.org": ["127.0.0.1"]}):
                with self.assertRaises(requests.exceptions.ConnectionError):
                    download("http://some.example.org/path", 1000)
            self.assertEqual(server.hosts, [])

    def test_refuse_host_with_one_internal_address(self):
        with local_server() as server:
            port = server.server_address[1]
            url = f"http://some.example.org:{port}/path"
            with fake_dns({"some.example.org": ["8.8.8.8", "127.0.0.1"]}):
                with self.assertRaises(requests.exceptions.ConnectionError):
                    download(url, 1000, url_validator=None)
            self.assertEqual(server.hosts, [])

    def test_connect_to_checked_address(self):
        """We connect to the address that we checked, with the original host."""
        with local_server() as server:
            port = server.server_address[1]
            url = f"http://some.example.org:{port}/path"
            with fake_dns({"some.example.org": ["127.0.0.1"]}):
                with allow_all_addresses():
                    contents, response = download(url, 1000, url_validator=None)
            self.assertEqual(contents, DATA)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(server.hosts, [f"some.example.org:{port}"])

    def test_global_only_session(self):
        with local_server() as server:
            port = server.server_address[1]
            with download_module._global_only_session() as session:
                with self.assertRaises(requests.exceptions.ConnectionError):
                    session.get(f"http://127.0.0.1:{port}/path", timeout=1)
            self.assertEqual(server.hosts, [])


class TestUrlValidator(unittest.TestCase):
    def test_default_validator(self):
        """By default we refuse urls that the download url validator refuses."""
        for url in (
            "file:///etc/passwd",
            "http://localhost/path",
            "http://127.0.0.1/path",
            "http://example.org:8080/path",
        ):
            with self.assertRaises(DownloadError, msg=url):
                download(url, 1000)

    def test_custom_validator(self):
        with self.assertRaises(DownloadError):
            download("https://example.org", 1000, url_validator=lambda url: False)

    def test_password_hidden_in_error(self):
        with self.assertRaises(DownloadError) as cm:
            download("http://user:secret@localhost/feed", 1000)
        self.assertNotIn("secret", str(cm.exception))
        self.assertIn("http://user:***@localhost/feed", str(cm.exception))


class TestDownload(unittest.TestCase):
    """Test downloading from a local server.

    The address check refuses 127.0.0.1, so we switch it off.
    The url validator refuses ports, so we switch that off too.
    """

    def setUp(self):
        patcher = allow_all_addresses()
        patcher.__enter__()
        self.addCleanup(patcher.__exit__, None, None, None)

    def download(self, url, limit=1000, **kwargs):
        kwargs.setdefault("url_validator", None)
        return download(url, limit, **kwargs)

    def test_download(self):
        with local_server() as server:
            port = server.server_address[1]
            contents, response = self.download(f"http://127.0.0.1:{port}/path")
        self.assertEqual(contents, DATA)
        self.assertEqual(response.status_code, 200)

    def test_headers(self):
        with local_server() as server:
            port = server.server_address[1]
            self.download(
                f"http://127.0.0.1:{port}/path", headers={"If-None-Match": "abc"}
            )
        self.assertEqual(server.request_headers[0]["If-None-Match"], "abc")

    def test_basic_authentication(self):
        """A user name and password in the url are used for basic auth."""
        with local_server() as server:
            port = server.server_address[1]
            self.download(f"http://user:secret@127.0.0.1:{port}/path")
        expected = "Basic " + base64.b64encode(b"user:secret").decode()
        self.assertEqual(server.request_headers[0]["Authorization"], expected)

    def test_password_hidden_in_http_error(self):
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/path"] = lambda handler: handler.send_status(401)
            with self.assertRaises(requests.exceptions.HTTPError) as cm:
                self.download(f"http://user:secret@127.0.0.1:{port}/path")
        self.assertIn("401", str(cm.exception))
        self.assertIn(f"http://user:***@127.0.0.1:{port}/path", str(cm.exception))
        self.assertNotIn("secret", str(cm.exception))
        # The original exception would show the password in a traceback.
        self.assertIsNone(cm.exception.__context__ and cm.exception.__cause__)
        self.assertTrue(cm.exception.__suppress_context__)
        self.assertEqual(cm.exception.response.status_code, 401)

    def test_basic_authentication_redirect(self):
        """Keep the credentials on the same host, not on another host."""
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/same"] = lambda handler: handler.send_redirect("/other")
            server.routes["/other"] = lambda handler: handler.send_redirect(
                f"http://other.example.org:{port}/path"
            )
            with fake_dns({"other.example.org": ["127.0.0.1"]}):
                self.download(f"http://user:secret@127.0.0.1:{port}/same")
        self.assertEqual(server.paths, ["/same", "/other", "/path"])
        auth = [bool(headers["Authorization"]) for headers in server.request_headers]
        self.assertEqual(auth, [True, True, False])

    def test_no_limit(self):
        with self.assertRaises(ValueError):
            self.download("http://127.0.0.1/path", 0)

    def test_content_length_too_large(self):
        with local_server() as server:
            port = server.server_address[1]
            with self.assertRaises(DownloadError):
                self.download(f"http://127.0.0.1:{port}/path", 10)

    def test_not_found(self):
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/path"] = lambda handler: handler.send_status(404)
            with self.assertRaises(requests.exceptions.HTTPError):
                self.download(f"http://127.0.0.1:{port}/path")

    def test_not_modified(self):
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/path"] = lambda handler: handler.send_status(304)
            contents, response = self.download(f"http://127.0.0.1:{port}/path")
        self.assertEqual(contents, b"")
        self.assertEqual(response.status_code, 304)

    def test_chunked(self):
        """Read all chunks, not only the last one."""
        data = DATA * 30
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/path"] = lambda handler: handler.send_chunked(data, 1024)
            contents, response = self.download(
                f"http://127.0.0.1:{port}/path", len(data)
            )
        self.assertEqual(contents, data)
        self.assertEqual(response.status_code, 200)

    def test_chunked_too_large(self):
        """The size limit holds for chunked responses."""
        chunk_size = 1024
        data = b"x" * chunk_size * 1000
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/path"] = lambda handler: handler.send_chunked(
                data, chunk_size
            )
            with self.assertRaises(DownloadError):
                self.download(f"http://127.0.0.1:{port}/path", 10 * chunk_size)
        # We may read a bit more than the limit, and the server may send a
        # bit more than we read, but certainly not everything.
        self.assertLess(server.sent, len(data) / 2)

    def test_redirect_not_followed(self):
        """With max_redirects=0 we do not follow redirects."""
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/old"] = lambda handler: handler.send_redirect("/path")
            with self.assertRaises(DownloadError):
                self.download(f"http://127.0.0.1:{port}/old", max_redirects=0)
        self.assertEqual(server.paths, ["/old"])

    def test_redirect_default(self):
        """By default we follow a few redirects."""
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/old"] = lambda handler: handler.send_redirect("/path")
            contents, response = self.download(f"http://127.0.0.1:{port}/old")
        self.assertEqual(contents, DATA)
        self.assertEqual(server.paths, ["/old", "/path"])

    def test_redirect(self):
        """Follow a redirect to a url that the validator accepts."""
        validator = mock.Mock(return_value=True)
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/old"] = lambda handler: handler.send_redirect("/path")
            contents, response = self.download(
                f"http://127.0.0.1:{port}/old",
                max_redirects=3,
                url_validator=validator,
            )
        self.assertEqual(contents, DATA)
        self.assertEqual(server.paths, ["/old", "/path"])
        # The relative location is checked as a full url.
        self.assertEqual(
            validator.call_args_list,
            [
                mock.call(f"http://127.0.0.1:{port}/old"),
                mock.call(f"http://127.0.0.1:{port}/path"),
            ],
        )

    def test_redirect_to_refused_url(self):
        def validator(url):
            return "localhost" not in url

        with local_server() as server:
            port = server.server_address[1]
            server.routes["/path"] = lambda handler: handler.send_redirect(
                "http://localhost/path"
            )
            with self.assertRaises(DownloadError):
                self.download(
                    f"http://127.0.0.1:{port}/path",
                    max_redirects=3,
                    url_validator=validator,
                )
        self.assertEqual(server.paths, ["/path"])

    def test_too_many_redirects(self):
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/path"] = lambda handler: handler.send_redirect("/path")
            with self.assertRaises(DownloadError):
                self.download(f"http://127.0.0.1:{port}/path")
        self.assertEqual(len(server.paths), download_module.DEFAULT_MAX_REDIRECTS + 1)

    def test_redirect_to_internal_address(self):
        """The address check also applies after a redirect."""
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/path"] = lambda handler: handler.send_redirect(
                f"http://internal.example.org:{port}/internal"
            )
            with fake_dns(
                {
                    "feed.example.org": ["127.0.0.1"],
                    "internal.example.org": ["127.0.0.1"],
                }
            ):
                # Allow the first connection, refuse the second.
                with mock.patch.object(
                    download_module, "_is_allowed_address", side_effect=[True, False]
                ):
                    with self.assertRaises(requests.exceptions.ConnectionError):
                        self.download(
                            f"http://feed.example.org:{port}/path", max_redirects=3
                        )
        self.assertEqual(server.paths, ["/path"])

    def test_redirect_to_other_host_drops_credentials(self):
        with local_server() as server:
            port = server.server_address[1]
            server.routes["/same"] = lambda handler: handler.send_redirect("/other")
            server.routes["/other"] = lambda handler: handler.send_redirect(
                f"http://other.example.org:{port}/path"
            )
            with fake_dns({"other.example.org": ["127.0.0.1"]}):
                self.download(
                    f"http://127.0.0.1:{port}/same",
                    max_redirects=3,
                    headers={"Authorization": "secret", "If-None-Match": "abc"},
                )
        self.assertEqual(server.paths, ["/same", "/other", "/path"])
        auth = [headers["Authorization"] for headers in server.request_headers]
        self.assertEqual(auth, ["secret", "secret", None])
        etags = [headers["If-None-Match"] for headers in server.request_headers]
        self.assertEqual(etags, ["abc", "abc", "abc"])
