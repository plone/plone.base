"""Download a url without letting it reach internal addresses.

Use this for urls that the Plone Site itself downloads, for example an RSS
feed or an ical file, especially when an editor or visitor can choose the url.
We protect against:

- server-side request forgery (SSRF): we only accept http(s) urls that pass a
  url validator, and only connect to public IP addresses.  Checking the url is
  not enough: the DNS of any domain can point to an internal address.  So we
  check the IP addresses at the moment we connect.
- reading local files: only http and https are supported.
- hanging requests: there is a connect and read timeout.
- huge responses: we stop reading when the response is larger than a limit.
- redirects to any of the above: we follow a few redirects, and check each
  new url in the same way.

The main function is ``download``.

When a proxy is configured, for example with the HTTPS_PROXY environment
variable, we only connect to the proxy, and filtering is the job of the proxy.
"""

from contextlib import contextmanager
from logging import getLogger
from plone.base.urls import download_url_validator
from plone.base.urls import redact_url
from requests.adapters import HTTPAdapter
from requests.structures import CaseInsensitiveDict
from urllib3.connection import HTTPConnection
from urllib3.connection import HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError
from urllib3.exceptions import NameResolutionError
from urllib3.exceptions import NewConnectionError
from urllib3.util.connection import allowed_gai_family
from urllib3.util.connection import create_connection
from urllib.parse import urljoin
from urllib.parse import urlsplit
from zope.interface import Invalid

import ipaddress
import requests
import socket
import sys

# Connect and read timeout in seconds.
# Slightly more than 3 seconds is recommended, see
# https://docs.python-requests.org/en/latest/user/advanced/#timeouts
DEFAULT_TIMEOUT = 3.5

# Follow at most this number of redirects.
DEFAULT_MAX_REDIRECTS = 3

# Read the response in pieces of this size.  This is not the size limit.
_READ_CHUNK_SIZE = 65536

# Do not send these headers to a different host after a redirect.
_SENSITIVE_HEADERS = ("Authorization", "Proxy-Authorization", "Cookie")

logger = getLogger(__name__)


class DownloadError(ValueError):
    """We refuse to download a url, or to read its full response."""


def _is_allowed_address(address):
    """Is this IP address one that we may connect to?

    Only allow global addresses, so no loopback, private, link-local (which
    includes the cloud metadata service on 169.254.169.254), shared, reserved
    or multicast addresses.
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        # For example an IPv6 address with a scope id, like "fe80::1%eth0".
        # Such addresses are link-local anyway.
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        # "::ffff:127.0.0.1" is 127.0.0.1.  Older Pythons do not check this.
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


class _ForbiddenAddressError(NewConnectionError):
    """The host resolves to an address that we do not want to connect to.

    requests raises this as ``requests.exceptions.ConnectionError``.
    """


class _GlobalOnlyConnectionMixin:
    """Mixin for urllib3 connections that only connect to global addresses.

    We check the addresses that the host name resolves to, at the moment we
    connect, and then connect to exactly the address that we checked.  So this
    costs no extra DNS lookup, and the name cannot resolve to a different
    address in between.

    TLS is not affected: the certificate is still checked against the host
    name from the url.
    """

    def _new_conn(self):
        host = self._dns_host
        if host.startswith("["):
            host = host.strip("[]")
        try:
            infos = socket.getaddrinfo(
                host, self.port, allowed_gai_family(), socket.SOCK_STREAM
            )
        except socket.gaierror as e:
            raise NameResolutionError(self.host, self, e) from e
        addresses = [info[4][0] for info in infos]
        if not addresses:
            raise NewConnectionError(self, f"Could not resolve {self.host}")
        forbidden = [
            address for address in addresses if not _is_allowed_address(address)
        ]
        if forbidden:
            # Refuse the host if any of its addresses is forbidden.
            raise _ForbiddenAddressError(
                self,
                f"Refusing to connect to {self.host}: it resolves to "
                f"non-public address(es) {', '.join(forbidden)}",
            )
        err = None
        for address in addresses:
            try:
                # This is an IP address, so this does no new DNS lookup.
                sock = create_connection(
                    (address, self.port),
                    self.timeout,
                    source_address=self.source_address,
                    socket_options=self.socket_options,
                )
            except TimeoutError as e:
                err = ConnectTimeoutError(
                    self,
                    f"Connection to {self.host} timed out. "
                    f"(connect timeout={self.timeout})",
                )
                err.__cause__ = e
            except OSError as e:
                err = NewConnectionError(
                    self, f"Failed to establish a new connection: {e}"
                )
                err.__cause__ = e
            else:
                sys.audit("http.client.connect", self, self.host, self.port)
                return sock
        raise err


class _GlobalOnlyHTTPConnection(_GlobalOnlyConnectionMixin, HTTPConnection):
    pass


class _GlobalOnlyHTTPSConnection(_GlobalOnlyConnectionMixin, HTTPSConnection):
    pass


class _GlobalOnlyHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _GlobalOnlyHTTPConnection


class _GlobalOnlyHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _GlobalOnlyHTTPSConnection


class _GlobalOnlyAdapter(HTTPAdapter):
    """Transport adapter for requests that only connects to global addresses.

    When a proxy is configured, for example with the HTTPS_PROXY environment
    variable, requests uses a different pool manager, and we do not check
    anything: the connection then goes to the proxy, which may well be on a
    private address.  Filtering is the job of the proxy then.
    """

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            "http": _GlobalOnlyHTTPConnectionPool,
            "https": _GlobalOnlyHTTPSConnectionPool,
        }


@contextmanager
def _global_only_session():
    """Return a requests session that only connects to global addresses.

    It does not retry.  Note that it is still up to you to pass a timeout,
    to not follow redirects (requests follows them by default, without
    checking the new url) and to limit the size of what you read.
    ``download`` does all that.
    """
    with requests.Session() as session:
        adapter = _GlobalOnlyAdapter(max_retries=0)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        yield session


def _check_url(url, url_validator):
    if url_validator is None:
        return
    try:
        valid = url_validator(url)
    except Invalid:
        valid = False
    if not valid:
        raise DownloadError(f"Refusing to download url {redact_url(url)}")


def download(
    url,
    limit,
    headers=None,
    timeout=DEFAULT_TIMEOUT,
    max_redirects=DEFAULT_MAX_REDIRECTS,
    url_validator=download_url_validator,
):
    """Download a url, with a size limit and timeout.

    - ``limit`` is the maximum number of bytes that we read.
    - ``headers`` are extra request headers, for example ``If-None-Match``.
    - A user name and password in the url are used for basic authentication.
      They are kept for a redirect to the same host, not to another host.
      We hide the password in our error and log messages.
    - ``timeout`` is the connect and read timeout in seconds, or a tuple of
      both.  See the requests documentation.
    - ``max_redirects`` is the maximum number of redirects that we follow.
      Pass 0 to not follow redirects at all.  We check each new url with the
      url validator and the address check, so a redirect cannot reach
      anything that the original url could not reach.
    - ``url_validator`` is called with the url, and with each url that we get
      redirected to.  It must return True, otherwise we refuse the url.
      It may also raise ``zope.interface.Invalid``, so you can use the
      validator of your schema field.  By default this is
      ``plone.base.urls.download_url_validator``, which refuses for example
      port numbers and IP addresses.  Pass None to switch off this check, for
      example in tests.  Then a redirect may go to any public host and port,
      so consider passing ``max_redirects=0`` as well.  You may want to call
      the validator yourself first, to give a better error message.

    We only connect to global IP addresses, also when the url validator is
    switched off.

    This function may raise exceptions from the requests library, for
    example ``requests.exceptions.RequestException`` for a connection error
    or a 404, or raise ``DownloadError``, which is a ``ValueError``.
    The caller should catch and handle this, if wanted.

    The function returns the contents as bytes, and the full response.
    Then the caller can still do something based on the response, for example
    check if the status code is 304 (Not Modified).  The contents are then
    empty.
    """
    if limit <= 0:
        raise ValueError("You must pass a limit for the number of bytes.")
    _check_url(url, url_validator)
    headers = CaseInsensitiveDict(headers or {})
    # Follow redirects ourselves, so we can check each new url with the
    # url validator, and limit their number.
    with _global_only_session() as session:
        for _redirects in range(max_redirects + 1):
            response = session.get(
                url,
                stream=True,
                allow_redirects=False,
                timeout=timeout,
                headers=headers,
            )
            if not response.is_redirect:
                return _read_response(response, limit)
            location = urljoin(response.url, response.headers["Location"])
            response.close()
            if not max_redirects:
                raise DownloadError(
                    f"Url {redact_url(url)} redirects to {redact_url(location)}.  "
                    "We do not follow redirects.  Consider using the new url."
                )
            _check_url(location, url_validator)
            logger.info(
                "Url %s redirects to %s.  Consider using the new url.",
                redact_url(url),
                redact_url(location),
            )
            old, new = urlsplit(url), urlsplit(location)
            if (old.scheme, old.netloc) != (new.scheme, new.netloc):
                for name in _SENSITIVE_HEADERS:
                    headers.pop(name, None)
            url = location
        raise DownloadError(f"Too many redirects for url {redact_url(url)}")


def _read_response(response, limit):
    """Read the content of a streaming response, with a size limit."""
    try:
        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            # The message contains the url, including any password.
            # Raise from None: the original exception would show it as well.
            message = str(e).replace(response.url, redact_url(response.url))
            raise requests.exceptions.HTTPError(message, response=response) from None
        if response.status_code == 304:
            # not modified
            return b"", response

        # Check the content length header, if it exists.
        length = response.headers.get("Content-Length")
        if length and length.isdigit() and int(length) > limit:
            raise DownloadError("Content-Length header too large")

        # Read the content in pieces, and stop as soon as we get more than the
        # limit: we don't want to load a multi Gigabyte file.  A piece may be
        # smaller than the requested size, for example one piece per chunk with
        # chunked transfer encoding, so we must count the total.
        content = bytearray()
        for chunk in response.iter_content(_READ_CHUNK_SIZE):
            content += chunk
            if len(content) > limit:
                raise DownloadError("Downloaded too much content.")
    except BaseException:
        response.close()
        raise
    return bytes(content), response
