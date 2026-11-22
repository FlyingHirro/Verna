"""Validates public HTTP(S) destinations and follows only safe redirects."""

import ipaddress
import socket
from types import MethodType
from urllib.parse import urljoin, urlsplit

import requests

_REDIRECT_CODES = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = 8


def loopback_origin(url):
    """Return the HTTP(S) origin for localhost or a literal loopback address."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if (parsed.scheme not in {'http', 'https'} or not host
                or parsed.username is not None or parsed.password is not None):
            return None
        if host != 'localhost':
            address = ipaddress.ip_address(host)
            if not address.is_loopback or '%' in host:
                return None
            host = str(address)
        port = parsed.port
        return parsed.scheme, host, port if port is not None else (443 if parsed.scheme == 'https' else 80)
    except ValueError:
        return None


def validate_public_url(url):
    """Return an explanation when URL targets a local/non-public address."""
    try:
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return "A URL precisa usar HTTP(S) e conter um host válido."
        if parsed.username is not None or parsed.password is not None:
            return "URLs com usuário ou senha embutidos não são permitidas."
        hostname = parsed.hostname.rstrip(".").lower()
        if hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local"):
            return "Acesso a nomes locais não é permitido."

        try:
            addresses = {ipaddress.ip_address(hostname)}
        except ValueError:
            infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            addresses = {ipaddress.ip_address(info[4][0].split("%", 1)[0]) for info in infos}
        if not addresses or any(not address.is_global for address in addresses):
            return "Acesso a endereços IP privados, locais ou reservados não é permitido."
        return None
    except (OSError, ValueError, UnicodeError):
        return "Não foi possível validar o host da URL."


def safe_get(url, *, max_redirects=_MAX_REDIRECTS, **kwargs):
    """GET an HTTP resource, validating every hop before making the request."""
    supplied_session = kwargs.pop("session", None)
    own_session = supplied_session is None
    session = supplied_session or requests.Session()
    redirects = 0
    try:
        while True:
            from tools import execution_control as execution
            execution.check()
            if execution.current():
                timeout = kwargs.get('timeout', 30)
                if isinstance(timeout, tuple):
                    kwargs['timeout'] = tuple(execution.current().remaining(t or 30) for t in timeout)
                else:
                    kwargs['timeout'] = execution.current().remaining(timeout or 30)
            error = validate_public_url(url)
            if error:
                raise requests.exceptions.InvalidURL(f"{error} URL: {url}")
            response = session.get(url, allow_redirects=False, **kwargs)
            if response.status_code not in _REDIRECT_CODES or not response.headers.get("Location"):
                if own_session:
                    close_response = response.close

                    def close_and_session(_response):
                        try:
                            close_response()
                        finally:
                            session.close()

                    response.close = MethodType(close_and_session, response)
                return response
            if redirects >= max_redirects:
                response.close()
                raise requests.exceptions.TooManyRedirects(f"Mais de {max_redirects} redirecionamentos.")
            next_url = urljoin(url, response.headers["Location"])
            response.close()
            url = next_url
            redirects += 1
    except Exception:
        if own_session:
            session.close()
        raise
