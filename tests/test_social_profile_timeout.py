"""A provider lookup that never answers is abandoned after XPOZ_LOOKUP_TIMEOUT
seconds instead of holding the caller forever (aisecurity, 31 Oct to 3 Nov
2026: one hung Twitter lookup stopped the market tick for three days)."""

import asyncio
import time

import pytest

from app.services import social_profile_service as sps


def test_hung_lookup_is_abandoned(monkeypatch):
    monkeypatch.setenv("XPOZ_LOOKUP_TIMEOUT", "0.3")
    svc = sps.SocialProfileService()
    svc.api_key = "test"

    def never_answers(platform, handle, max_posts):
        time.sleep(3)
        return {"handle": handle}

    monkeypatch.setattr(svc, "_fetch_sync", never_answers)
    started = time.monotonic()
    with pytest.raises(sps.ProfileLookupUnavailable):
        asyncio.run(svc.build_profile(None, "twitter", "someone"))
    assert time.monotonic() - started < 2


def test_prompt_lookup_is_unaffected(monkeypatch):
    monkeypatch.setenv("XPOZ_LOOKUP_TIMEOUT", "5")
    seen = []

    async def ok(fn, *args, what):
        seen.append(what)
        return await asyncio.to_thread(fn, *args)

    monkeypatch.setattr(sps, "_capped", ok)
    svc = sps.SocialProfileService()
    svc.api_key = "test"
    monkeypatch.setattr(svc, "_fetch_sync", lambda p, h, m: None)
    assert asyncio.run(svc.build_profile(None, "twitter", "someone")) is None
    assert seen == ["get_user(twitter/someone)"]
