"""requests sent straight from python with connections kept open, for the parts that need no browser"""

import gzip
import http.client
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import browsersessioncommon as bsc

net_errors = (OSError, http.client.HTTPException)


class DirectError(Exception):
    """the site refused, or a read failed. nothing was changed, so the browser can take over"""


def _connect(host, timeout):
    proxy = urllib.request.getproxies().get("https")
    if proxy and not urllib.request.proxy_bypass(host):
        p = urllib.parse.urlsplit(proxy if "://" in proxy else f"http://{proxy}")
        con = http.client.HTTPSConnection(p.hostname, p.port or 8080, timeout=timeout)
        con.set_tunnel(host)
        return con
    return http.client.HTTPSConnection(host, timeout=timeout)


class Sender:
    def __init__(self, service, parallel=3, pause=0.0, timeout=20, log=None):
        self.service, self.parallel, self.pause, self.timeout, self.log = service, parallel, pause, timeout, log
        self._local = threading.local()  # every worker keeps its own open connections
        self._pool = ThreadPoolExecutor(max_workers=parallel)

    def close(self):
        self._pool.shutdown(wait=True)

    def send(self, method, url, headers, data=None, once=False):
        """(status, headers, text). a kept connection may have died meanwhile, so that gets a second
        try on a new one. once=True never sends twice"""
        u = urllib.parse.urlsplit(url)
        path = u.path + (f"?{u.query}" if u.query else "")
        kept = self._local.__dict__.setdefault("cons", {})
        con = kept.pop(u.netloc, None)
        if once and con:
            con.close()
            con = None
        reused = con is not None
        while True:
            con = con or _connect(u.netloc, self.timeout)
            try:
                con.request(method, path, body=data, headers={**headers, "accept-encoding": "gzip"})
                resp = con.getresponse()
                raw = resp.read()
                break
            except net_errors:
                con.close()
                if not reused:
                    raise
                con, reused = None, False
        kept[u.netloc] = con
        if (resp.headers.get("content-encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return resp.status, resp.headers, raw.decode("utf-8", "replace")

    def limited(self):
        return bsc.RateLimitedError(bsc.rate_limited_message(self.service))

    def slow_down(self, asked):
        wait = bsc.retry_after_seconds(asked)
        if self.log:
            self.log.warning("%s asked Scrapify to slow down, waiting %d seconds before carrying on.", self.service, wait)
        time.sleep(wait)

    def many(self, ask, items):
        """[ask(item)] for reads, a few at a time at the chosen request speed. ask returns what send
        does. a lost connection comes back as status 0"""
        def attempt(item):
            try:
                return ask(item)
            except net_errors as e:
                return 0, {}, str(e)

        out = []
        for i in range(0, len(items), self.parallel):
            if i and self.pause:
                time.sleep(self.pause)
            out += self._pool.map(attempt, items[i:i + self.parallel])
        limited = [i for i, r in enumerate(out) if r[0] == 429]
        if limited:
            self.slow_down([out[i][1].get("retry-after") for i in limited])
        # the limited ones and passing hiccups again, one at a time
        again = limited + [i for i, r in enumerate(out) if r[0] == 0 or r[0] >= 500]
        if limited or len(again) < len(out):
            for n, i in enumerate(again):
                if n:
                    time.sleep(max(self.pause, 1.0))
                out[i] = attempt(items[i])
                if out[i][0] == 429:
                    raise self.limited()
        return out
