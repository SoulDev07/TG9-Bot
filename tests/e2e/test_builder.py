from __future__ import annotations

import discord
import discord.ext.test as dpytest
import pytest

from core.exceptions import UserFacingError
from tests.e2e.conftest import last_embed, last_message, say


async def test_edit_group_overview(e2e_bot, admin):
    await say("!edit", admin)
    assert last_embed().title == "Invalid Subcommand"


async def test_edit_message_changes_bot_message(e2e_bot, admin, guild):
    sent = await guild.text_channels[0].send("original")
    await say(f"!edit message {sent.id} content: updated text", admin)
    assert last_embed().title == "Message Edited"
    assert (await guild.text_channels[0].fetch_message(sent.id)).content == "updated text"


async def test_edit_message_refuses_foreign_and_missing_messages(e2e_bot, admin, guild):
    foreign = await dpytest.message("not mine", member=guild.members[2])
    with pytest.raises(UserFacingError, match="only edit messages sent by me"):
        await say(f"!edit message {foreign.id} content: hijack", admin)

    with pytest.raises(UserFacingError, match="was not found"):
        await say("!edit message 424242 content: whatever", admin)


async def test_edit_embed_opens_builder_for_bot_embed(e2e_bot, admin, guild):
    sent = await guild.text_channels[0].send(embed=discord.Embed(title="Rules"))
    await say(f"!edit embed {sent.id}", admin)
    message = last_message()
    assert "Editing Embed" in message.content
    assert message.embeds[0].title == "Rules"


async def test_edit_embed_rejects_messages_without_embeds(e2e_bot, admin, guild):
    sent = await guild.text_channels[0].send("plain")
    with pytest.raises(UserFacingError, match="does not contain any embeds"):
        await say(f"!edit embed {sent.id}", admin)


async def test_edit_embed_refuses_foreign_messages(e2e_bot, admin, guild):
    foreign = await dpytest.message("not mine", member=guild.members[2])
    with pytest.raises(UserFacingError, match="only edit messages sent by me"):
        await say(f"!edit embed {foreign.id}", admin)
