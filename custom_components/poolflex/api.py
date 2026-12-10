"""The getpoolflex.com endpoints the integration calls: enroll, report and withdraw."""

from __future__ import annotations

import asyncio
import logging

import aiohttp

from .const import API_BASE, PROGRAM

_LOGGER = logging.getLogger(__name__)
TIMEOUT = aiohttp.ClientTimeout(total=20)


class PoolFlexError(Exception):
    """A request to PoolFlex failed; `status` is the HTTP status, or None if it never arrived."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class TokenRejected(PoolFlexError):
    """The unit's token is missing, invalid or revoked (HTTP 401)."""


async def _post(session: aiohttp.ClientSession, path: str, body: dict, token: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with session.post(f"{API_BASE}{path}", json=body, headers=headers, timeout=TIMEOUT) as r:
            try:
                data = await r.json(content_type=None)
            except (aiohttp.ContentTypeError, ValueError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            if r.status == 401:
                raise TokenRejected(data.get("error") or "Token rejected", 401)
            if r.status >= 300:
                raise PoolFlexError(data.get("error") or f"HTTP {r.status}", r.status)
            return data
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        raise PoolFlexError(f"Can't reach PoolFlex: {e.__class__.__name__}") from e


async def enroll(session: aiohttp.ClientSession, code: str, label: str, client: dict) -> tuple[str, str]:
    """Exchanges an emailed code for (unit_id, token). The token is shown only this once."""
    data = await _post(session, "/api/enroll", {"program": PROGRAM, "code": code, "label": label, "client": client})
    unit_id, token = data.get("unitId"), data.get("token")
    if not isinstance(unit_id, str) or not isinstance(token, str):
        raise PoolFlexError("PoolFlex sent an unexpected response")
    return unit_id, token


async def report(session: aiohttp.ClientSession, token: str, body: dict) -> None:
    await _post(session, "/api/oculus/ingest", body, token)


async def withdraw(session: aiohttp.ClientSession, token: str, delete_now: bool) -> dict:
    """Full opt-out: reports stop at once; data is deleted in 30 days, or now."""
    return await _post(session, "/api/enroll/withdraw", {"deleteNow": delete_now}, token)
