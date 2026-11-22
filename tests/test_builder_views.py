from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from tests.helpers import make_member
from tests.test_views import make_interaction
from views.builder import (
    EmbedBuilderView,
    EmbedContentModal,
    EmbedFieldModal,
    EmbedMediaModal,
    parse_color,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, 0x5865F2),
        ("", 0x5865F2),
        ("red", 0xE02B2B),
        ("  GREEN ", 0x42F56C),
        ("#ff0000", 0xFF0000),
        ("0x00ff00", 0x00FF00),
        ("not-a-color", 0x5865F2),
    ],
)
def test_parse_color(raw, expected):
    assert parse_color(raw) == expected


def set_value(item, value: str) -> None:
    item._value = value


@pytest.fixture
def owner():
    return make_member(10)


@pytest.fixture
def view(owner):
    return EmbedBuilderView(invoker_id=owner.id)


async def test_content_modal_applies_changes(view, owner):
    modal = EmbedContentModal(view.current_embed, view)
    set_value(modal.embed_title, "  Hello ")
    set_value(modal.embed_desc, "")
    set_value(modal.embed_color, "red")
    interaction = make_interaction(owner)

    await modal.on_submit(interaction)

    assert view.current_embed.title == "Hello"
    assert view.current_embed.description is None
    assert view.current_embed.color.value == 0xE02B2B
    interaction.response.edit_message.assert_awaited_once()


@pytest.mark.parametrize("inline_text,expected", [("yes", True), ("no", False), ("1", True)])
async def test_field_modal_adds_field(view, owner, inline_text, expected):
    modal = EmbedFieldModal(view)
    set_value(modal.field_name, "Name")
    set_value(modal.field_value, "Value")
    set_value(modal.inline_opt, inline_text)

    await modal.on_submit(make_interaction(owner))

    field = view.current_embed.fields[-1]
    assert (field.name, field.value, field.inline) == ("Name", "Value", expected)


async def test_media_modal_sets_and_clears_footer(view, owner):
    modal = EmbedMediaModal(view.current_embed, view)
    set_value(modal.thumb_url, "https://example.com/t.png")
    set_value(modal.image_url, "")
    set_value(modal.footer_text, "note")
    await modal.on_submit(make_interaction(owner))
    assert view.current_embed.thumbnail.url == "https://example.com/t.png"
    assert view.current_embed.footer.text == "note"

    set_value(modal.footer_text, "")
    await modal.on_submit(make_interaction(owner))
    assert view.current_embed.footer.text is None


async def test_only_invoker_can_use_builder(view):
    intruder = make_interaction(make_member(99))
    assert await view.interaction_check(intruder) is False
    intruder.response.send_message.assert_awaited_once()


async def test_buttons_open_modals(view, owner):
    for button, modal_type in [
        (view.edit_content, EmbedContentModal),
        (view.add_field, EmbedFieldModal),
        (view.edit_media, EmbedMediaModal),
    ]:
        interaction = make_interaction(owner)
        await button.callback(interaction)
        assert isinstance(interaction.response.send_modal.await_args.args[0], modal_type)


async def test_add_field_refuses_past_limit(view, owner):
    for i in range(25):
        view.current_embed.add_field(name=str(i), value="v")
    interaction = make_interaction(owner)
    await view.add_field.callback(interaction)
    interaction.response.send_modal.assert_not_awaited()
    interaction.response.send_message.assert_awaited_once()


async def test_clear_fields(view, owner):
    view.current_embed.add_field(name="a", value="b")
    await view.clear_fields.callback(make_interaction(owner))
    assert view.current_embed.fields == []


async def test_send_here_reports_forbidden(view, owner):
    interaction = make_interaction(owner)
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no"))
    interaction.channel = channel

    await view.send_here_button.callback(interaction)

    assert not view.is_finished()
    interaction.response.send_message.assert_awaited_once()


async def test_send_here_rejects_unknown_channel(view, owner):
    interaction = make_interaction(owner)
    interaction.channel = None
    await view.send_here_button.callback(interaction)
    assert "Cannot determine" in interaction.response.send_message.await_args.args[0]


async def test_edit_mode_saves_to_target_message(owner):
    target = MagicMock(spec=discord.Message)
    target.id = 7
    target.jump_url = "https://discord.com/x"
    target.edit = AsyncMock()
    view = EmbedBuilderView(invoker_id=owner.id, target_message=target)
    assert view.send_here_button.label == "Save Changes"

    await view.send_here_button.callback(make_interaction(owner))

    target.edit.assert_awaited_once_with(embed=view.current_embed)
    assert view.is_finished()


@pytest.mark.parametrize(
    "error",
    [
        discord.Forbidden(MagicMock(status=403), "no"),
        discord.HTTPException(MagicMock(status=500), "boom"),
    ],
)
async def test_edit_mode_reports_failures(owner, error):
    target = MagicMock(spec=discord.Message)
    target.edit = AsyncMock(side_effect=error)
    view = EmbedBuilderView(invoker_id=owner.id, target_message=target)
    interaction = make_interaction(owner)

    await view.send_here_button.callback(interaction)

    assert not view.is_finished()
    interaction.response.send_message.assert_awaited_once()


async def test_channel_select_rejects_unknown_channel(view, owner):
    interaction = make_interaction(owner)
    interaction.guild = MagicMock()
    interaction.guild.get_channel.return_value = None
    view.select_channel._values = [MagicMock(id=1)]
    await view.select_channel.callback(interaction)
    assert "Invalid channel" in interaction.response.send_message.await_args.args[0]
