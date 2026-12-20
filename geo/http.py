"""One HTTP helper: retries what is temporary, fails fast on what is not."""
import re
import time

import httpx

USER_AGENT = "geo-visibility-engine/1.0"
MAX_WAIT = 65


class ApiError(Exception):
    """The service refused and retrying now will not help (bad key, bad request, ...)."""


class QuotaExhausted(ApiError):
    """Out of free quota. The run stops here and the next trigger carries on."""


def _redact(text):
    return re.sub(r"(key=|Bearer )[\w\-.]+", r"\1***", text)


def _wait_seconds(response, attempt):
    header = response.headers.get("retry-after", "") if response is not None else ""
    if header.replace(".", "", 1).isdigit():
        return float(header) + 1
    if response is not None:
        hint = re.search(r'"retryDelay":\s*"([\d.]+)s"', response.text)  # Gemini puts it in the body
        if hint:
            return float(hint[1]) + 1
    return 2 ** attempt * 2


def request(method, url, *, tries=5, timeout=90, **kwargs):
    """Return parsed JSON, or raise ApiError / QuotaExhausted."""
    headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
    for attempt in range(tries):
        response = None
        try:
            response = httpx.request(method, url, headers=headers, timeout=timeout,
                                     follow_redirects=True, **kwargs)
            if response.status_code < 400:
                return response.json()
        except (httpx.TransportError, ValueError) as e:
            problem = f"{type(e).__name__}: {e}"
        else:
            problem = f"HTTP {response.status_code}: {response.text[:300]}"
            if "quotaExceeded" in response.text or "PerDay" in response.text:
                raise QuotaExhausted(_redact(problem))
            if response.status_code not in (408, 429, 500, 502, 503, 504):
                raise ApiError(_redact(problem))
        wait = _wait_seconds(response, attempt)
        limited = response is not None and response.status_code == 429
        if wait > MAX_WAIT or (limited and attempt == tries - 1):
            raise QuotaExhausted(_redact(problem))
        if attempt < tries - 1:
            time.sleep(wait)
    raise ApiError(_redact(f"gave up after {tries} tries: {problem}"))
