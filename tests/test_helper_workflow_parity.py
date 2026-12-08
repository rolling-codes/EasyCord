"""Contracts shared by the role-batch and middleware-application helpers."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from easycord import Composer, SecurityManager
from easycord.helpers import ContextHelpers


@pytest.mark.parametrize("operation,remove", [
    (ContextHelpers.bulk_role_add, False),
    (ContextHelpers.bulk_role_remove, True),
    (ContextHelpers.bulk_role_update, False),
])
async def test_role_batches_preserve_order_failures_and_duplicate_results(operation, remove):
    role = object()
    events = []
    attempts = {}

    async def fetch(user_id):
        events.append(("fetch", user_id))
        attempts[user_id] = attempts.get(user_id, 0) + 1
        if user_id == 2:
            raise RuntimeError("member unavailable")

        async def change(received_role):
            assert received_role is role
            events.append(("remove" if remove else "add", user_id))
            if user_id == 3 or (user_id == 1 and attempts[user_id] == 2):
                raise RuntimeError("role change denied")

        return SimpleNamespace(add_roles=change, remove_roles=change)

    guild = SimpleNamespace(get_role=Mock(return_value=role), fetch_member=fetch)
    result = await operation(SimpleNamespace(guild=guild), [1, 2, 3, 4, 1], 99)
    assert result == {1: False, 2: False, 3: False, 4: True}
    action = "remove" if remove else "add"
    assert events == [
        ("fetch", 1), (action, 1), ("fetch", 2), ("fetch", 3),
        (action, 3), ("fetch", 4), (action, 4), ("fetch", 1), (action, 1),
    ]
    guild.get_role.assert_called_once_with(99)


async def test_unified_role_remove_uses_only_remove_operation():
    role = object()
    member = SimpleNamespace(add_roles=AsyncMock(), remove_roles=AsyncMock())
    guild = SimpleNamespace(get_role=Mock(return_value=role), fetch_member=AsyncMock(return_value=member))
    assert await ContextHelpers.bulk_role_update(SimpleNamespace(guild=guild), [7], 99, remove=True) == {7: True}
    member.remove_roles.assert_awaited_once_with(role)
    member.add_roles.assert_not_called()


@pytest.mark.parametrize("operation", [
    ContextHelpers.bulk_role_add, ContextHelpers.bulk_role_remove, ContextHelpers.bulk_role_update,
])
@pytest.mark.parametrize("missing_guild", [True, False])
async def test_role_batches_missing_guild_or_role_do_no_member_work(operation, missing_guild):
    guild = None if missing_guild else SimpleNamespace(get_role=Mock(return_value=None), fetch_member=AsyncMock())
    assert await operation(SimpleNamespace(guild=guild), [1, 2, 1], 99) == {1: False, 2: False}
    if guild is not None:
        guild.fetch_member.assert_not_called()


@pytest.mark.parametrize("operation", [
    ContextHelpers.bulk_role_add, ContextHelpers.bulk_role_remove, ContextHelpers.bulk_role_update,
])
async def test_role_batches_keep_lookup_failures_and_cancellation_visible(operation):
    guild = SimpleNamespace(get_role=Mock(side_effect=ValueError("bad lookup")))
    with pytest.raises(ValueError, match="bad lookup"):
        await operation(SimpleNamespace(guild=guild), [], 99)
    guild.get_role = Mock(return_value=object())
    guild.fetch_member = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await operation(SimpleNamespace(guild=guild), [1], 99)


@pytest.mark.parametrize("method", ["apply", "apply_to_composer"])
def test_security_application_installs_one_fresh_chain_in_order_and_returns_target(method):
    manager = SecurityManager()
    first, second = [object() for _ in range(3)], [object() for _ in range(3)]
    manager.build = Mock(side_effect=[first, second])
    target = Composer()
    target.use = Mock(return_value=object())
    apply = getattr(manager, method)
    assert apply(target) is target
    assert apply(target) is target
    assert [call.args[0] for call in target.use.call_args_list] == first + second
    assert manager.build.call_count == 2


@pytest.mark.parametrize("method", ["apply", "apply_to_composer"])
def test_security_application_keeps_partial_install_and_failure(method):
    manager = SecurityManager()
    chain = [object() for _ in range(3)]
    manager.build = Mock(return_value=chain)
    target = SimpleNamespace(use=Mock(side_effect=[None, RuntimeError("install failed")]))
    with pytest.raises(RuntimeError, match="install failed"):
        getattr(manager, method)(target)
    assert [call.args[0] for call in target.use.call_args_list] == chain[:2]
    manager.build.assert_called_once_with()


@pytest.mark.parametrize("status,color", [
    ("success", 0x2ECC71), ("error", 0xE74C3C), ("info", 0x3498DB), ("warning", 0xE67E22),
])
async def test_status_responders_send_the_preset_embed_and_return_response(status, color):
    message = object()
    ctx = SimpleNamespace(respond=AsyncMock(return_value=message))
    assert await getattr(ContextHelpers, f"respond_{status}")(ctx, "Title", "Description") is message
    ctx.respond.assert_awaited_once()
    embed = ctx.respond.call_args.kwargs["embed"]
    assert embed.title == "Title"
    assert embed.description == "Description"
    assert embed.color.value == color


async def test_empty_paginated_response_uses_error_embed():
    message = object()
    ctx = SimpleNamespace(respond=AsyncMock(return_value=message))
    assert await ContextHelpers.send_paginated(ctx, []) is message
    ctx.respond.assert_awaited_once()
    embed = ctx.respond.call_args.kwargs["embed"]
    assert (embed.title, embed.description, embed.color.value) == ("Empty", "No items to display", 0xE74C3C)
