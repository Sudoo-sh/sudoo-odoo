# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""The only place that talks to a Sudoo.sh panel.

Every request is signed as the panel's API expects (docs/PANEL_API.md, "Signing a request"):
an API token, a timestamp, a one-time nonce and an HMAC-SHA256 signature over the method,
the path and the body. Answers are {"data": ..., "meta": ...}; errors are problem details
({"title", "detail"}), turned into PanelError with the panel's own message.

A busy panel (503 with Retry-After, panel 3.7 and later) is asked again after the time it names, at most
BUSY_RETRIES times, for requests that are safe to send twice: GET, and changes that carry an idempotency key.
"""

import hashlib
import hmac
import json
import re
import secrets
import time
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode, urlsplit

import requests

API_PREFIX = "/api/v1"
TIMEOUT_SECONDS = 20
MAX_ANSWER_BYTES = 2 * 1024 * 1024  # the largest answer (500 instances) is far smaller
INSTANCE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")  # the panel's own rule for instance names
ACTING_FOR_RE = re.compile(r"[^A-Za-z0-9._@+-]")  # what the panel accepts in X-Sudoo-Acting-For
IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
BUSY_RETRIES = 2  # a busy panel is asked again at most this many times
BUSY_WAIT_MAX_SECONDS = 10  # the longest wait before asking again, whatever Retry-After says
SAFE_METHODS = ("GET", "HEAD")


def instance_path(name):
    """/instances/<name>, refusing anything that is not an instance name (it becomes part of the address)."""
    if not INSTANCE_NAME_RE.match(name or ""):
        raise PanelError("This is not a valid instance name.", kind="bad_name")
    return f"/instances/{quote(name)}"


class PanelError(Exception):
    """The panel refused a request or could not be reached. `kind` names the problem and `values` fill its message;
    sudoo.server._panel_message turns them into the user's language. str() is the English message."""

    def __init__(self, message, status=None, kind=None, **values):
        """Keep the HTTP status (None when no answer came back), the problem's kind and its message values."""
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.values = values


class PanelBusy(Exception):
    """Internal: the panel answered 503 with Retry-After (too many requests at once). Never leaves PanelClient."""

    def __init__(self, host, retry_after):
        """Keep the panel's host and the seconds it asked to wait."""
        super().__init__(host)
        self.host = host
        self.retry_after = retry_after


class PanelClient:
    """A signed connection to one panel: PanelClient(url, token, secret).get("/instances")."""

    def __init__(self, url, token, secret, acting_for=None, busy_wait_max=BUSY_WAIT_MAX_SECONDS):
        """Remember the panel and its credentials. `acting_for` is the Odoo login the calls are made for; it is
        cut down to the characters the panel accepts (at most 120), or None to leave the header out.
        `busy_wait_max` caps the wait before a busy panel is asked again (seconds; 0 never asks again).
        """
        self.url = (url or "").rstrip("/")
        self.token = token or ""
        self.secret = secret or ""
        # the Odoo user behind the call: signed, shown in the panel's audit log and counted in its per-person limits
        self.acting_for = ACTING_FOR_RE.sub("", acting_for or "")[:120] or None
        self.busy_wait_max = max(0, busy_wait_max or 0)

    # ------------------------------------------------------------------ requests

    def get(self, path, params=None):
        """GET path with query `params`; returns the answer's data (see request)."""
        return self.request("GET", path, params=params)

    def post(self, path, body=None):
        """POST a JSON body (an empty object when None); returns the answer's data."""
        return self.request("POST", path, body=body or {})

    def patch(self, path, body):
        """PATCH a JSON body; returns the answer's data."""
        return self.request("PATCH", path, body=body)

    def delete(self, path, body=None):
        """DELETE, with an optional JSON body; returns the answer's data."""
        return self.request("DELETE", path, body=body)

    def request(self, method, path, params=None, body=None, idempotency_key=None, with_meta=False):
        """Send a signed request to API_PREFIX + path; returns the answer's "data" (None for 204), or
        (data, meta) with `with_meta`.

        `idempotency_key` (16 to 64 of A-Za-z0-9_-) marks a change that is safe to send twice: the panel answers
        the same creation or action sent again with the job it already started (PANEL_API.md, "Sent twice").
        It is sent as Idempotency-Key, and only such changes are sent again when the panel is busy.
        Raises PanelError; kind "busy" when the panel stayed busy.
        """
        if not (self.url and self.token and self.secret):
            raise PanelError("The panel's address, API token and signing secret are all needed.", kind="incomplete")
        if idempotency_key is not None and not IDEMPOTENCY_KEY_RE.match(idempotency_key):
            raise ValueError("idempotency_key: 16 to 64 letters, digits, - and _")
        retry = method.upper() in SAFE_METHODS or idempotency_key is not None
        for attempt in range(BUSY_RETRIES + 1):
            try:
                answer = self._send(method, path, params, body, idempotency_key)
            except PanelBusy as busy:
                if not retry or attempt == BUSY_RETRIES or not self.busy_wait_max:
                    raise PanelError(
                        "The panel is busy. Try again in a few seconds.", 503, kind="busy", host=busy.host
                    ) from None
                time.sleep(min(busy.retry_after, self.busy_wait_max))
                continue
            data, meta = answer
            return (data, meta) if with_meta else data
        raise AssertionError("not reached")  # pragma: no cover

    def _send(self, method, path, params, body, idempotency_key):
        """Send the request once; returns (data, meta). Raises PanelBusy for 503 with Retry-After, else
        PanelError for anything but a success.
        """
        full_path = API_PREFIX + path + (("?" + urlencode(params)) if params else "")
        raw = json.dumps(body, separators=(",", ":")).encode() if body is not None else b""
        headers = self._signed_headers(method, full_path, raw)
        if body is not None:
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        host = urlsplit(self.url).netloc
        try:
            # never follow a redirect: the signed request is meant for this panel only
            answer = requests.request(
                method,
                self.url + full_path,
                data=raw or None,
                headers=headers,
                timeout=TIMEOUT_SECONDS,
                allow_redirects=False,
                stream=True,
            )
            content = answer.raw.read(MAX_ANSWER_BYTES + 1, decode_content=True) if answer.raw else b""
        except requests.RequestException as error:
            raise PanelError(
                f"The panel at {host} could not be reached ({error.__class__.__name__}).",
                kind="unreachable",
                host=host,
                reason=error.__class__.__name__,
            ) from error
        if len(content) > MAX_ANSWER_BYTES:
            raise PanelError(f"The panel at {host} sent an answer that is too large.", kind="too_large", host=host)
        if 300 <= answer.status_code < 400:
            raise PanelError(
                f"The panel at {host} answered with a redirect. Check the panel address.", kind="redirect", host=host
            )
        if answer.status_code == 204:
            return None, {}
        if answer.status_code == 503 and self._header(answer, "Retry-After") is not None:
            # too many requests at once (panel 3.7): nothing was done, so it may be sent again
            raise PanelBusy(host, self._retry_after(self._header(answer, "Retry-After")))
        payload = self._json(content)
        if answer.status_code >= 400:
            detail = payload.get("detail") or payload.get("title") or answer.reason
            raise PanelError(f"The panel refused this: {detail}", answer.status_code, kind="refused", detail=detail)
        meta = payload.get("meta")
        return payload.get("data"), meta if isinstance(meta, dict) else {}

    @staticmethod
    def _header(answer, name):
        """One header of the answer, or None (answers without headers count as none)."""
        headers = getattr(answer, "headers", None) or {}
        return headers.get(name)

    @staticmethod
    def _retry_after(value):
        """Retry-After in seconds (a number or an HTTP date), never negative; 1 when it cannot be read."""
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            pass
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, IndexError, OverflowError):
            return 1.0

    # ------------------------------------------------------------------ signing

    def _signed_headers(self, method, full_path, raw):
        """The headers that authenticate one request.

        Signs timestamp, nonce, method, path with query, SHA-256 of the body and, when set, the acting-for
        login, one per line, with HMAC-SHA256 and the signing secret. The timestamp and the one-time nonce
        let the panel refuse a captured request sent again (docs/PANEL_API.md, "Signing a request").
        """
        timestamp = str(int(time.time()))
        nonce = secrets.token_urlsafe(24)
        lines = [timestamp, nonce, method.upper(), full_path, hashlib.sha256(raw).hexdigest()]
        if self.acting_for:
            lines.append(self.acting_for)  # signed too, so nobody can change who the call is made for
        text = "\n".join(lines)
        signature = hmac.new(self.secret.encode(), text.encode(), hashlib.sha256).hexdigest()
        headers = {
            "Authorization": f"Bearer {self.token}",
            "X-Sudoo-Timestamp": timestamp,
            "X-Sudoo-Nonce": nonce,
            "X-Sudoo-Signature": f"sha256={signature}",
            "Accept": "application/json",
        }
        if self.acting_for:
            headers["X-Sudoo-Acting-For"] = self.acting_for
        return headers

    @staticmethod
    def _json(content):
        """The answer as a dict; {} when it is empty, not JSON or not an object."""
        try:
            payload = json.loads(content or b"{}")
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}
