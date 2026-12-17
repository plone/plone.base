"""Validators for urls.

``link_url_validator`` is for urls that a visitor may click on.
``download_url_validator`` is stricter: it is for urls that the Plone Site
itself makes a request to, for example to download an RSS feed or an ical
file.

Both can be used as ``constraint`` of a ``zope.schema`` field: they return
True or raise ``zope.interface.Invalid``.
"""

from html import unescape
from logging import getLogger
from plone.base import PloneMessageFactory as _
from urllib.parse import urlsplit
from urllib.parse import urlunsplit
from zope.interface import Invalid

import ipaddress
import re
import unicodedata

logger = getLogger(__name__)

# A host name ending in a number is an IPv4 address for browsers and many
# url parsers, for example "127.1" or "0x7f.0.0.1".  This follows the
# "ends in a number" check of https://url.spec.whatwg.org/#ends-in-a-number
_NUMBER_LABEL = re.compile(r"^(\d+|0x[0-9a-f]*)$")


def _has_bad_characters(value):
    """Does the value contain whitespace, control characters or backslashes?

    In a proper url these are percent-encoded.  Browsers ignore some of them,
    for example a control character at the start or a tab anywhere, and
    treat a backslash as a slash.  Python may parse such a url differently,
    so we do not trust it.  Unicode format characters, like a right-to-left
    override, can make a link look different from where it goes.
    """
    for char in value:
        if char == "\\" or char.isspace():
            return True
        if unicodedata.category(char).startswith("C"):
            # Control, format, surrogate, private use, unassigned.
            return True
    return False


def _ends_in_a_number(host):
    labels = host.split(".")
    if labels[-1] == "" and len(labels) > 1:
        # trailing dot
        labels.pop()
    return bool(_NUMBER_LABEL.match(labels[-1]))


def link_url_validator(value):
    """Validate that this is a 'normal', external url.

    It should be safe for a visitor to click on.  Of course it could lead to
    a malicious site: we have no way of checking that.
    But at least this must be no javascript url, file url, etc.

    See also ``download_url_validator``, which is stricter.

    This function either returns True, or raises Invalid.

    We only return True if the value is good to be used unchanged.
    For example if the value might be fine but there is a space in front:
    we raise Invalid.
    """
    if not value:
        # nothing to validate
        return True
    if value != value.strip():
        raise Invalid(_("URL not accepted"))
    if len(value.splitlines()) > 1:
        raise Invalid(_("URL not accepted"))
    if _has_bad_characters(value):
        raise Invalid(_("URL not accepted"))

    # lowercase for easier checking
    url = value.lower()
    try:
        parsed = urlsplit(url)
    except ValueError:
        # For example an invalid IPv6 address: "https://[abc/"
        raise Invalid(_("URL not accepted"))
    scheme = parsed.scheme
    domain = parsed.netloc
    if not scheme:
        # We don't support relative urls, and we don't need to support
        # //example.org
        raise Invalid(_("URL not accepted"))
    if scheme not in ("https", "http"):
        raise Invalid(_("URL not accepted"))

    if not domain:
        # Example: https:example.org
        # When we redirect to this, some browsers fail,
        # others happily go to example.org.
        raise Invalid(_("URL not accepted"))

    # Someone may be doing tricks with escaped html code.
    unescaped_url = unescape(url)
    if unescaped_url != url:
        # Check the unescaped url, then continue checking the current url.
        link_url_validator(unescaped_url)

    return True


def download_url_validator(value):
    """Validator for urls that the Plone Site itself may make a request to.

    We do not want file:// urls.  This opens up security issues.
    There are actually more possible problems, so we take over some logic
    from Products.isurlinportal.

    A user name and password in the url are fine: requests uses them for basic
    authentication.

    This only checks the url itself.  The host name may still resolve to an
    internal IP address.  ``plone.base.download.download`` checks that when
    it connects.

    This function either returns True, or raises Invalid.
    """
    if not value:
        # nothing to validate
        return True
    # lowercase for easier checking
    url = value.lower()

    # The link url validator already does some basic checks.
    link_url_validator(url)

    # We want to go further than that.  Check the parts of the url, so we
    # ignore a user name and password.
    parsed = urlsplit(url)

    # We don't want to be used as a port checker.
    try:
        port = parsed.port
    except ValueError:
        # invalid port
        raise Invalid(_("URL not accepted"))
    if port is not None:
        raise Invalid(_("URL not accepted"))

    # We don't want to allow an external visitor to indirectly request
    # content from localhost, or similar, like backend.
    host = parsed.hostname or ""
    if "." not in host:
        raise Invalid(_("URL not accepted"))
    if "host.docker.internal" in host:
        raise Invalid(_("URL not accepted"))

    # Only proper domain names, not IP addresses.
    # We don't want to allow access to private IP addresses.  We could
    # explicitly check the defined ranges, but really it should be fine
    # to only allow proper domain names.
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise Invalid(_("URL not accepted"))
    if _ends_in_a_number(host):
        # For example 127.1 or 0x7f.0.0.1, or 10.0.0.0.1, which is invalid.
        raise Invalid(_("URL not accepted"))

    # Someone may be doing tricks with escaped html code.
    unescaped_url = unescape(url)
    if unescaped_url != url:
        # Check the unescaped url, then continue checking the current url.
        download_url_validator(unescaped_url)

    return True


def is_valid_download_url(url):
    """Return True if ``download_url_validator`` accepts the url."""
    try:
        return download_url_validator(url)
    except Invalid:
        return False


def safe_link(link, default="#"):
    """Return the link if it is safe for a visitor to click on.

    Otherwise return the default.  Use this for example for links that you
    get from an external RSS feed, which may contain javascript links.
    """
    try:
        link_url_validator(link)
    except Invalid:
        logger.warning("Refusing to use link %r", redact_url(link))
        return default
    return link


def redact_url(url):
    """Return the url with the password replaced by ``***``.

    Use this when you show a url in a log or error message.  A url may
    contain a user name and password for basic authentication:
    ``https://user:secret@example.org/feed`` becomes
    ``https://user:***@example.org/feed``.
    """
    try:
        parts = urlsplit(url)
        password = parts.password
    except (TypeError, ValueError):
        return "<invalid url>"
    if password is None:
        return url
    userinfo, _at, hostport = parts.netloc.rpartition("@")
    user = userinfo.partition(":")[0]
    return urlunsplit(parts._replace(netloc=f"{user}:***@{hostport}"))
