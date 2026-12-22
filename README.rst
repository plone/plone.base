plone.base
==========

This package is the base package of the `CMS Plone <https://plone.org>`_.
It contains only interface contracts and basic features and utilities.
It was created to be able to maintain a clean dependency graph (`PLIP 3395 <https://github.com/plone/Products.CMFPlone/issues/3395>`_).

In details this package contains:

``interfaces`` (package)
    All ``zope.interface`` based contracts for the Plone core packages.
    In Plone 5 and below this was at ``Products.CMFPlone.interfaces``.

``i18nl10n`` (module)
    Plone specific internationalization and localization helpers.
    In Plone 5 and below this was at ``Products.CMFPlone.i18nl10n``.

``batch`` (module)
    Plone specific Batch based on ``plone.batching``.
    In Plone 5 and below this was at ``Products.CMFPlone.PloneBatch``.

``defaultpage`` (module)
    Plone specific handling of default pages with ``CMFDynamicViewFTI``.
    In Plone 5 and below this was at ``Products.CMFPlone.defaultpage``.

``permissions`` (module)
    CMFCore permissions declared public.
    In Plone 5 and below this was at ``Products.CMFPlone.permissions``.

``utils`` (module)
    A subset of commonly used and low-dependency utilities.
    In Plone 5 and below those been at ``Products.CMFPlone.utils`` (but not all were moved).

``navigationroot`` (module)
    Plone specific handling of navigation roots.
    Before those been at ``plone.app.layout.navigation.root``.

``download`` (module)
    Safe server-side downloads with ``download(url, limit)``.
    Use this whenever the Plone Site itself fetches a url that an editor or visitor can choose, for example an RSS feed, an ical file or an embed.
    It protects against server-side request forgery (SSRF): it only connects to public IP addresses, also after a redirect.
    It also uses a timeout and a size limit, and checks every redirect.
    A plain ``requests.get`` does none of this.
    You don't need it for urls that only the site administrator or the code chooses, for example cache purging or calls to internal services.

``urls`` (module)
    Validators and helpers for urls, which you can also use as ``constraint`` of a ``zope.schema`` field.
    ``link_url_validator`` accepts urls that are safe for a visitor to click on: no ``javascript:`` or ``file:`` urls.
    ``download_url_validator`` is stricter, for urls that the site itself downloads: no port numbers, IP addresses or host names without a dot.
    ``safe_link`` returns a link only if it is safe to click on, for example a link from an external RSS feed that a template puts in an ``href``.
    ``redact_url`` hides the password in a url, for log and error messages.

``__init__``
    ``PloneMessageFactory`` with ``plone`` i18n-domain and ``PloneLocalesMessageFactory`` with ``plonelocales`` domain.
    In Plone 5 and below this was at ``Products.CMFPlone.__init__``.

Source Code
===========

Contributors please read the document `Process for Plone core's development <https://docs.plone.org/develop/coredev/docs/index.html>`_

Sources are at the `Plone code repository hosted at Github <https://github.com/plone/plone.base>`_.

File issues at the `Products.CMFPlone issue tracker hosted at Github <https://github.com/plone/Products.CMFPlone/issues>`_.
