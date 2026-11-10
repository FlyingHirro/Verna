"""Bounded browser telemetry. Never retain headers, bodies or URL credentials."""
from collections import deque
from urllib.parse import urlsplit, urlunsplit


def diagnostic_url(value):
    """Query strings often carry tokens; diagnostics only need origin and path."""
    try:
        parts = urlsplit(value)
        if parts.scheme not in {'http', 'https'}:
            return (parts.scheme or 'unknown') + ':<redacted>'
        host = parts.hostname or ''
        if ':' in host:
            host = '[' + host + ']'
        if parts.port:
            host += ':' + str(parts.port)
        return urlunsplit((parts.scheme, host, parts.path, '', ''))[:1500]
    except (TypeError, ValueError):
        return '<invalid URL>'


class PageDiagnostics:
    def __init__(self, page):
        self.requests = deque(maxlen=50)
        self.failures = deque(maxlen=10)
        self.page_errors = deque(maxlen=10)
        self.inflight = set()
        self.main_document = None
        page.on('request', self._request)
        page.on('requestfinished', self._finished)
        page.on('requestfailed', self._failed)
        page.on('response', self._response)
        page.on('pageerror', lambda error: self.page_errors.append(str(error)[:1000]))

    def _request(self, request):
        # Keep object identities only while requests are active. Resource-heavy
        # sites cannot grow the retained set without a bound.
        if len(self.inflight) < 512:
            self.inflight.add(request)

    def _finished(self, request):
        self.inflight.discard(request)

    def _failed(self, request):
        self._finished(request)
        record = {'url': diagnostic_url(request.url), 'method': request.method,
                  'resource_type': request.resource_type, 'failure': str(request.failure)[:300]}
        self.requests.append(record)
        self.failures.append(record)

    def _response(self, response):
        request = response.request
        record = {'url': diagnostic_url(response.url), 'status': response.status,
                  'method': request.method, 'resource_type': request.resource_type}
        self.requests.append(record)
        if response.status >= 400:
            self.failures.append(record)
        try:
            if request.is_navigation_request() and request.frame.parent_frame is None:
                self.main_document = record
        except Exception:
            pass  # A frame can detach before an event reaches the worker.

    def snapshot(self, detailed=False):
        output = {'inflight_requests': len(self.inflight), 'tracking_limit': 512,
                  'main_document': self.main_document, 'recent_failures': list(self.failures)[-5:],
                  'page_errors': list(self.page_errors)[-3:],
                  'notice': 'Bounded recent metadata; headers, bodies and URL query strings are excluded.'}
        if detailed:
            output['recent_requests'] = list(self.requests)
        return output
