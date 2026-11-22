from __future__ import annotations

import discord.ext.test as dpytest

from tests.e2e.conftest import say


async def test_coinflip(e2e_bot):
    await say("!coinflip")
    assert "Coinflip" in dpytest.get_embed().title
