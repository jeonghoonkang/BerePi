"""Bounded import of public HTTP(S) business card images."""
import http.client
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit, urldefrag

MAX_IMAGES = 10
MAX_BYTES = 20 * 1024 * 1024


def card_url(text):
    match = re.fullmatch(r'기억해\s+(?:분류\s+)?명함\s+["“\']?(https?://[^\s"”\']+)["”\']?', text, re.I)
    return match[1] if match else ''


class Pictures(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.urls = {}

    def handle_starttag(self, tag, attrs):
        if tag != 'img':
            return
        values = dict(attrs)
        src = values.get('data-src') or values.get('data-original') or values.get('src')
        if src:
            url = urldefrag(urljoin(self.base, src))[0]
            if urlsplit(url).scheme in ('http', 'https'):
                self.urls[url] = None


def fetch(url, limit):
    for _ in range(4):
        parts = urlsplit(url)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None
                or parts.port not in (None, 80, 443) or '%' in parts.hostname):
            raise ValueError('인증 정보 없는 공개 HTTP(S) 주소만 지원합니다.')
        host = parts.hostname.encode('idna').decode()
        cls = http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection
        conn = cls(host, parts.port, timeout=12)
        # Pin the validated address while retaining the URL host for TLS and Host.
        addresses = socket.getaddrinfo(host, conn.port, type=socket.SOCK_STREAM)
        for *_, addr in addresses:
            ip = ipaddress.ip_address(addr[0])
            if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, 'ipv4_mapped', None):
                raise ValueError('내부망 또는 특수 주소는 가져올 수 없습니다.')
        target = addresses[0][-1][:2]
        conn._create_connection = lambda _, timeout, source: socket.create_connection(target, timeout, source)
        try:
            path = quote(parts.path or '/', safe="/%:@!$&'()*+,;=-._~")
            if parts.query:
                path += '?' + quote(parts.query, safe="/?%:@!$&'()*+,;=-._~")
            conn.request('GET', path, headers={'Accept-Encoding': 'identity'})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308) and response.getheader('Location'):
                url = urljoin(url, response.getheader('Location'))
                continue
            if response.status != 200:
                raise ValueError(f'HTTP {response.status}')
            html = response.headers.get_content_type() in ('text/html', 'application/xhtml+xml')
            cap = min(limit, 2 * 1024 * 1024) if html else limit
            data = response.read(cap + 1)
            if not html and len(data) > cap:
                raise ValueError('이미지당 20 MiB 초과. 크기를 줄여 다시 보내세요.')
            if not data or len(data) > cap:
                raise ValueError('빈 파일이거나 다운로드 한도를 초과했습니다.')
            return url, data, html
        finally:
            conn.close()
    raise ValueError('주소 이동이 너무 많습니다.')


def discover(url):
    final, data, html = fetch(url, MAX_BYTES)
    if not html:
        return [url], data
    parser = Pictures(final)
    parser.feed(data.decode('utf-8', errors='replace'))
    if not parser.urls:
        raise ValueError('페이지에 사진이 없습니다. 이미지 주소 또는 사진을 직접 보내세요.')
    return list(parser.urls), None


def pictures(urls, direct=None):
    if direct is not None:
        yield urls[0], direct, ''
        return
    for src in urls[:MAX_IMAGES]:
        try:
            _, image, html = fetch(src, MAX_BYTES)
            if html:
                raise ValueError('사진 대신 웹페이지가 반환되었습니다.')
        except (OSError, ValueError, http.client.HTTPException) as exc:
            yield src, None, str(exc)
        else:
            yield src, image, ''
