Add ``plone.base.download`` and ``plone.base.urls``, for urls that the Plone Site itself downloads, like RSS feeds or ical files.
``download`` only connects to public IP addresses, uses a timeout, limits the size of the response, and follows at most 3 redirects, checking each new url.
Taken over from ``plone.app.standardtiles``, ``plone.app.portlets`` and ``plone.app.event``.
@mauritsvanrees
