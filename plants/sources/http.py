"""Small HTTP client shared by the importers: one session, polite rate limit, retries."""
import os
import time
from urllib.parse import urlparse

import requests

# APIs like a User-Agent that says who is calling. Set PLANT_IMPORT_USER_AGENT to add a contact URL.
USER_AGENT = os.environ.get("PLANT_IMPORT_USER_AGENT", "BloomApp/0.1 (plant data import)")
TIMEOUT = 30
RETRY_STATUSES = {429, 500, 502, 503, 504}


class SourceError(RuntimeError):
    """An external source failed or returned something unexpected."""


class Client:
    """
    min_interval: seconds between requests to the same host (iNaturalist asks for ~1 per second).
    """

    def __init__(self, min_interval=1.0, retries=3, backoff=2.0, session=None, sleep=time.sleep):
        self.min_interval = min_interval
        self.retries = retries
        self.backoff = backoff
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", USER_AGENT)
        self._sleep = sleep
        self._last = {}   # host -> time of last request

    def _wait_turn(self, url):
        host = urlparse(url).netloc
        last = self._last.get(host)
        if last is not None:
            wait = self.min_interval - (time.monotonic() - last)
            if wait > 0:
                self._sleep(wait)
        self._last[host] = time.monotonic()

    def get(self, url, params=None, stream=False):
        for attempt in range(self.retries + 1):
            self._wait_turn(url)
            try:
                resp = self.session.get(url, params=params, timeout=TIMEOUT, stream=stream)
            except requests.RequestException as exc:
                if attempt == self.retries:
                    raise SourceError(f"GET {url} failed: {exc}") from exc
            else:
                if resp.status_code not in RETRY_STATUSES:
                    if resp.status_code >= 400:
                        raise SourceError(f"GET {resp.url} returned HTTP {resp.status_code}")
                    return resp
                if attempt == self.retries:
                    raise SourceError(f"GET {resp.url} returned HTTP {resp.status_code} after {self.retries} retries")
                retry_after = resp.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    self._sleep(int(retry_after))
                    continue
            self._sleep(self.backoff * (2 ** attempt))
        raise SourceError(f"GET {url} failed")   # unreachable, keeps linters happy

    def get_json(self, url, params=None):
        resp = self.get(url, params=params)
        try:
            return resp.json()
        except ValueError as exc:
            raise SourceError(f"GET {resp.url} did not return JSON") from exc

    def get_bytes(self, url, max_bytes):
        """Download a file, refusing anything larger than max_bytes."""
        resp = self.get(url, stream=True)
        chunks, size = [], 0
        for chunk in resp.iter_content(64 * 1024):
            size += len(chunk)
            if size > max_bytes:
                resp.close()
                raise SourceError(f"{url} is larger than {max_bytes} bytes")
            chunks.append(chunk)
        return b"".join(chunks)

    def download(self, url, dest):
        """Stream a (possibly large) file to disk."""
        resp = self.get(url, stream=True)
        with open(dest, "wb") as out:
            for chunk in resp.iter_content(1024 * 1024):
                out.write(chunk)
        return dest
