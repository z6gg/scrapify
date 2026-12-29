"""
spotify's player requests sent straight from python, no browser. spotifyscraper learns what they
look like from the real player once, this only signs in with the saved login and sends them.
anything spotify refuses here goes back to the browser
"""

import hashlib
import hmac
import json
import struct
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

import browsersessioncommon as bsc
from directhttp import DirectError, Sender, net_errors

_player = "https://open.spotify.com"
_playlist_url = "https://spclient.wg.spotify.com/playlist/v2"  # where the player makes and names playlists
_client_token_url = "https://clienttoken.spotify.com/v1/clienttoken"
_client_id = "d8a5ed958d274c2e8ee717e6a4b0971d"  # the web player's own
# the one time code the player sends when it asks for a token, worked out the way Meld does it
# (github.com/FrancescoGrazioso/Meld, GPLv3). spotify can change both, then syncs use the browser
_code_secret, _code_version = ',7/*F("rLJ2oxaKL^f+E1xvP@N', 61
_code_key = "".join(str(ord(ch) ^ (i % 33 + 9)) for i, ch in enumerate(_code_secret)).encode()


class StaleError(DirectError):
    """spotify doesn't know this request anymore, it has to be learned again"""


def one_time_code(now):
    digest = hmac.new(_code_key, struct.pack(">Q", int(now) // 30), hashlib.sha1).digest()
    at = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[at:at + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"


def login_cookies(storage_state_file):
    """the saved login's cookies for open.spotify.com, {} when it isn't signed in"""
    try:
        cookies = json.loads(Path(storage_state_file).read_text(encoding="utf-8")).get("cookies", [])
    except (OSError, ValueError, AttributeError):
        return {}
    if not bsc.session_state_logged_in("Spotify", cookies):
        return {}
    return {c["name"]: c["value"] for c in cookies
            if (c.get("domain") or "").lstrip(".") in ("spotify.com", "open.spotify.com")}


class DirectApi(Sender):
    def __init__(self, cookies, url, headers, parallel=3, pause=0.0, timeout=20, log=None):
        super().__init__("Spotify", parallel, pause, timeout, log)
        self.cookies, self.url, self.headers = cookies, url, headers
        self._token = self._client_token = None
        self._token_ends = self._clock_off = 0
        self._lock = threading.Lock()

    def get_text(self, url):
        try:
            status, _h, text = self.send("GET", url, {"user-agent": self.headers.get("user-agent", "")})
        except net_errors as e:
            raise DirectError(f"couldn't reach Spotify: {e}") from e
        if status != 200:
            raise DirectError(f"{urllib.parse.urlsplit(url).path} returned HTTP {status}")
        return text

    # --------------------------------------------------------------- sign in

    def _ask_token(self):
        now = time.time()
        q = urllib.parse.urlencode({"reason": "init", "productType": "web-player", "totp": one_time_code(now),
                                    "totpServer": one_time_code(now + self._clock_off), "totpVer": _code_version})
        return self.send("GET", f"{_player}/api/token?{q}", {
            "accept": "*/*", "referer": f"{_player}/", "user-agent": self.headers.get("user-agent", ""),
            "cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())})

    def _fetch_token(self):
        status, headers, text = self._ask_token()
        if status == 400:  # what a wrong pc clock gets, so try once on spotify's own time
            s, _h, t = self.send("GET", f"{_player}/api/server-time", {"referer": f"{_player}/",
                                                                        "user-agent": self.headers.get("user-agent", "")})
            if s == 200:
                self._clock_off = float(json.loads(t)["serverTime"]) - time.time()
                status, headers, text = self._ask_token()
        if status == 429:
            raise self.limited()
        if status != 200:
            raise DirectError(f"the token request returned HTTP {status}")
        got = json.loads(text)
        if got.get("isAnonymous", True) or not got.get("accessToken"):
            raise DirectError("Spotify didn't accept the saved login")
        self._token = got["accessToken"]
        self._token_ends = (got.get("accessTokenExpirationTimestampMs") or 0) / 1000 - self._clock_off

    def _fetch_client_token(self):
        data = {"client_data": {
            "client_version": self.headers.get("spotify-app-version", ""), "client_id": _client_id,
            "js_sdk_data": {"device_brand": "unknown", "device_model": "unknown", "os": "windows", "os_version": "NT 10.0",
                            "device_id": self.cookies.get("sp_t") or str(uuid.uuid4()), "device_type": "computer"}}}
        status, _h, text = self.send("POST", _client_token_url, {
            "accept": "application/json", "content-type": "application/json", "origin": _player,
            "referer": f"{_player}/", "user-agent": self.headers.get("user-agent", "")}, json.dumps(data))
        if status == 429:
            raise self.limited()
        token = (json.loads(text).get("granted_token") or {}).get("token") if status == 200 else None
        if not token:
            raise DirectError(f"the client token request returned HTTP {status}")
        self._client_token = token

    def _auth(self, refused=None):
        """headers with a working token. refused is one spotify just turned down"""
        with self._lock:
            try:
                if not self._token or self._token == refused or time.time() > self._token_ends - 60:
                    self._fetch_token()
                if not self._client_token or refused:
                    self._fetch_client_token()
            except net_errors as e:
                raise DirectError(f"couldn't reach Spotify: {e}") from e
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                raise DirectError(f"Spotify's sign in answer changed: {e}") from e
            return {**self.headers, "content-type": "application/json;charset=UTF-8",
                    "authorization": f"Bearer {self._token}", "client-token": self._client_token}, self._token

    # -------------------------------------------------------------- requests

    def _call(self, body, once=False, url=None):
        headers, token = self._auth()
        data = json.dumps(body)
        out = self.send("POST", url or self.url, headers, data, once)
        if out[0] == 401:
            headers, _t = self._auth(refused=token)
            out = self.send("POST", url or self.url, headers, data, once)
        return out

    @staticmethod
    def _is_stale(status, text):
        return status == 412 or "PersistedQueryNotFound" in text[:2000]

    def post(self, body, change=False, url=None, op=None):
        """the answer as a dict. change=True for anything that edits: when it isn't sure whether spotify
        got it, that's a RuntimeError instead, so nothing sends it a second time"""
        op = op or body.get("operationName")
        try:
            status, headers, text = self._call(body, change, url)
            if status == 429:
                self.slow_down([headers.get("retry-after")])
                status, headers, text = self._call(body, change, url)
        except net_errors as e:
            raise (RuntimeError if change else DirectError)(f"{op} got no answer: {e}") from e
        if status == 429:
            raise self.limited()
        if self._is_stale(status, text):
            raise StaleError(f"{op} isn't known to Spotify anymore")
        if status != 200:
            raise (RuntimeError if change and status >= 500 else DirectError)(f"{op} returned HTTP {status}")
        if url and not text.strip():
            return {}  # the playlist service may only say ok
        try:
            got = json.loads(text)
        except ValueError as e:
            raise (RuntimeError if change else DirectError)(f"{op} gave an unreadable answer") from e
        if got.get("errors"):
            raise RuntimeError(f"{op} failed: {got['errors'][0].get('message')}")
        return got

    # ------------------------------------------------------------- playlists

    @staticmethod
    def _named(name):
        return {"kind": "UPDATE_LIST_ATTRIBUTES", "updateListAttributes": {"newAttributes": {"values": {"name": name}}}}

    def _edit_list(self, path, change, op):
        self.post({"deltas": [{"ops": [change], "info": {"source": {"client": "WEBPLAYER"}}}]}, True,
                  f"{_playlist_url}/{path}/changes", op)

    def _edit_library(self, user, change, op):
        self._edit_list(f"user/{urllib.parse.quote(user, safe='')}/rootlist", change, op)

    def rename_playlist(self, playlist_id, name):
        self._edit_list(f"playlist/{playlist_id}", self._named(name), "renaming")

    def create_playlist(self, name):
        """the new playlist's id. it's in nobody's library until add_to_library"""
        got = self.post({"ops": [self._named(name)]}, True, f"{_playlist_url}/playlist", "creating")
        uri = str(got.get("uri") or "")
        if not uri.startswith("spotify:playlist:"):
            raise RuntimeError("Spotify didn't say which playlist it made")
        return uri.rsplit(":", 1)[-1]

    def add_to_library(self, user, playlist_id):
        self._edit_library(user, {"kind": "ADD", "add": {"addFirst": True, "items": [
            {"uri": f"spotify:playlist:{playlist_id}", "attributes": {"timestamp": str(int(time.time() * 1000))}}]}},
            "adding the playlist to your library")

    def delete_playlist(self, user, playlist_id):
        # out of the library, which is all the player's own Delete does
        self._edit_library(user, {"kind": "REM", "rem": {"itemsAsKey": True, "items": [
            {"uri": f"spotify:playlist:{playlist_id}"}]}}, "deleting")

    def post_many(self, bodies):
        """[(status, text)] for reads. DirectError when not one of them worked"""
        self._auth()  # sign in once here rather than from every worker
        out = self.many(self._call, bodies)
        if out and all(r[0] != 200 or self._is_stale(r[0], r[2]) for r in out):
            kind = StaleError if self._is_stale(out[0][0], out[0][2]) else DirectError
            raise kind(f"{bodies[0].get('operationName')} returned HTTP {out[0][0]}")
        return [(r[0], r[2]) for r in out]
