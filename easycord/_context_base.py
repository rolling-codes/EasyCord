"""Core Context object wrapping discord.Interaction with a simple response API."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable

import discord
from discord import app_commands

from .conversation_memory import ConversationTurn
from .i18n import LocalizationManager


class BaseContext:
    """Core wrapper around ``discord.Interaction``.

    Provides read-only properties and the fundamental response helpers
    (``respond``, ``defer``, ``send_embed``, ``dm``, ``send_to``,
    ``send_file``, ``edit_response``).

    All higher-level mixins (UI, moderation, channels) inherit from this class.
    """

    def __init__(self, interaction: discord.Interaction) -> None:
        self.interaction = interaction
        self._responded = False
        self._force_ephemeral = False
        self._response_lock = asyncio.Lock()

    # ── Read-only properties ──────────────────────────────────

    @property
    def user(self) -> discord.User | discord.Member:
        """The user who ran the command."""
        return self.interaction.user

    @property
    def author(self):
        """Raises AttributeError with migration hint.

        discord.py users expect ctx.author, but EasyCord uses ctx.user instead.
        """
        raise AttributeError(
            "ctx.author does not exist in EasyCord. Use ctx.user (User/Member object) "
            "or ctx.member (guild Member only, None in DMs)."
        )

    @property
    def guild(self) -> discord.Guild | None:
        """The server the command was run in, or ``None`` if it was in a DM."""
        return self.interaction.guild

    @property
    def channel(self) -> discord.abc.Messageable | None:
        """The channel the command was run in."""
        return self.interaction.channel  # type: ignore[return-value]

    @property
    def command_name(self) -> str | None:
        """The name of the slash command that was invoked."""
        cmd = self.interaction.command
        return cmd.name if cmd is not None else None

    @property
    def locale(self):
        """The locale selected by the invoking user, if Discord provides one."""
        return getattr(self.interaction, "locale", None)

    @property
    def guild_locale(self):
        """The preferred locale for the current guild, if Discord provides one."""
        return getattr(self.interaction, "guild_locale", None)

    @property
    def data(self) -> dict | None:
        """The raw interaction data from Discord."""
        return self.interaction.data  # type: ignore[return-value]

    @property
    def voice_channel(self) -> discord.VoiceChannel | discord.StageChannel | None:
        """The voice channel the command invoker is currently in, or ``None``.

        Only works inside a guild; returns ``None`` in DMs or if the member's
        voice state is not cached.
        """
        member = self.interaction.user
        if isinstance(member, discord.Member) and member.voice:
            return member.voice.channel  # type: ignore[return-value]
        return None

    def t(
        self,
        key: str,
        *,
        default: str | None = None,
        locale=None,
        guild_locale=None,
        **kwargs,
    ) -> str:
        """Translate a key using the bot's localization manager if available."""
        client = getattr(self.interaction, "client", None)
        localization = getattr(client, "localization", None) or getattr(client, "i18n", None)
        if not isinstance(localization, LocalizationManager):
            template = default if default is not None else key
            return template.format(**kwargs)
        return localization.format(
            key,
            locale=locale if locale is not None else self.locale,
            guild_locale=guild_locale if guild_locale is not None else self.guild_locale,
            default=default,
            **kwargs,
        )

    # ── Responding ────────────────────────────────────────────

    @property
    def app_context(self) -> app_commands.AppCommandContext | None:
        """The Discord application context — guild, bot DM, or private channel.

        Returns ``interaction.context`` (a ``discord.app_commands.AppCommandContext`` value)
        when available, otherwise ``None``.

        Useful with ``@install_type`` to detect whether the command was invoked
        from a user-installed or guild-installed context.
        """
        return getattr(self.interaction, "context", None)

    @property
    def entitlements(self) -> list[discord.Entitlement]:
        """Active Discord premium entitlements for the invoking user.

        Returns ``interaction.entitlements`` (list of ``discord.Entitlement``) when
        available, otherwise an empty list.  Non-empty means the user has an active
        premium subscription gated by Discord's monetization features.
        """
        return getattr(self.interaction, "entitlements", []) or []

    async def respond(
        self,
        content: str | None = None,
        *,
        ephemeral: bool = False,
        embed: discord.Embed | None = None,
        silent: bool = False,
        suppress_embeds: bool = False,
        **kwargs,
    ) -> None:
        """Send a reply to the command.

        The first call sends an initial response; any further calls send
        follow-up messages automatically. If the command was registered with
        ``ephemeral=True``, all responses are forced ephemeral automatically.

        Parameters
        ----------
        silent:
            When ``True`` the message is sent silently — recipients get no
            notification sound or ping (equivalent to Discord's ``@silent``
            feature).
        suppress_embeds:
            When ``True`` any link-preview embeds are suppressed.
        """
        ephemeral = ephemeral or self._force_ephemeral
        if silent:
            kwargs["silent"] = True
        if suppress_embeds:
            kwargs["suppress_embeds"] = True
        msg_kwargs: dict = dict(ephemeral=ephemeral, **kwargs)
        if content is not None:
            msg_kwargs["content"] = content
        if embed is not None:
            msg_kwargs["embed"] = embed
        async with self._response_lock:
            if not self._response_is_done() and await self._acknowledge(
                self.interaction.response.send_message(**msg_kwargs)
            ):
                return
        await self.interaction.followup.send(**msg_kwargs)

    async def send(
        self,
        content: str | None = None,
        *,
        ephemeral: bool = False,
        embed: discord.Embed | None = None,
        silent: bool = False,
        suppress_embeds: bool = False,
        **kwargs,
    ) -> None:
        """Compatibility alias for :meth:`respond`.

        Bundled plugins and discord.py users often reach for ``ctx.send(...)``.
        EasyCord keeps the interaction-aware response behavior by forwarding to
        ``respond()``, including follow-up handling after the first response.
        """
        await self.respond(
            content,
            ephemeral=ephemeral,
            embed=embed,
            silent=silent,
            suppress_embeds=suppress_embeds,
            **kwargs,
        )

    def _response_is_done(self) -> bool:
        """Honor acknowledgments made through either Context or Discord directly."""
        is_done = getattr(self.interaction.response, "is_done", None)
        return self._responded or (is_done is not None and is_done() is True)

    async def _acknowledge(self, callback: Awaitable[object]) -> bool:
        """Return whether the initial callback succeeded, recording remote acknowledgments."""
        try:
            await callback
        except discord.InteractionResponded:
            pass
        except discord.HTTPException as exc:
            if exc.code != 40060:  # Interaction has already been acknowledged.
                raise
        else:
            self._responded = True
            return True
        self._responded = True
        return False

    async def defer(self, *, ephemeral: bool = False) -> None:
        """Acknowledge the interaction without sending a visible reply yet.

        Use this at the start of commands that take more than 3 seconds, then
        call ``respond()`` when you're ready. Has no effect if already responded.
        """
        async with self._response_lock:
            if self._response_is_done():
                return
            await self._acknowledge(
                self.interaction.response.defer(ephemeral=ephemeral or self._force_ephemeral)
            )

    async def ai(self, prompt: str, *, provider=None, model: str | None = None) -> str:
        """Query the configured AI provider and return response text.

        Pass ``provider=...`` for one-off calls, or configure ``Bot(ai_provider=...)``
        so commands can call ``await ctx.ai("...")`` directly.
        """
        provider = provider or getattr(self.interaction.client, "ai_provider", None)
        if provider is None:
            raise RuntimeError("No AI provider configured. Pass provider=... or set Bot(ai_provider=...).")

        memory = getattr(self.interaction.client, "conversation_memory", None)
        guild_id = self.guild.id if self.guild else None
        user_id = getattr(self.user, "id", None)
        if memory is not None and user_id is not None:
            memory.add_user_message(user_id, prompt, guild_id)

        old_model = getattr(provider, "_model", None)
        should_restore = model is not None and hasattr(provider, "_model")
        if not should_restore:
            response = await provider.query(prompt)
            if memory is not None and user_id is not None:
                memory.add_assistant_message(user_id, response, guild_id)
            return response

        lock = getattr(provider, "_easycord_model_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            provider._easycord_model_lock = lock
        async with lock:
            provider._model = model
            try:
                response = await provider.query(prompt)
                if memory is not None and user_id is not None:
                    memory.add_assistant_message(user_id, response, guild_id)
                return response
            finally:
                provider._model = old_model

    async def conversation_history(self, limit: int | None = None) -> list[ConversationTurn]:
        """Return recent conversation turns for the current user.

        If conversation memory is disabled or no user is available, an empty
        list is returned.
        """
        memory = getattr(self.interaction.client, "conversation_memory", None)
        user_id = getattr(self.user, "id", None)
        if memory is None or user_id is None:
            return []
        guild_id = self.guild.id if self.guild else None
        conversation = memory.get_or_create(user_id, guild_id)
        turns = list(conversation.turns)
        if limit is not None:
            if limit <= 0:
                return []
            turns = turns[-limit:]
        return turns

    async def send_embed(
        self,
        title: str,
        description: str | None = None,
        *,
        fields: list[tuple] | None = None,
        footer: str | None = None,
        thumbnail: str | None = None,
        image: str | None = None,
        author: str | dict | None = None,
        timestamp=None,
        color: discord.Color = discord.Color.blue(),
        ephemeral: bool = False,
        **kwargs,
    ) -> None:
        """Build and send a Discord embed in one call.

        ``fields`` is a list of ``(name, value)`` or ``(name, value, inline)``
        tuples. ``inline`` defaults to ``True`` when omitted.

        ``thumbnail`` and ``image`` accept a URL string.

        ``author`` accepts a name string or a dict with ``name``, ``icon_url``,
        and ``url`` keys.

        ``timestamp=True`` uses the current UTC time; pass a ``datetime`` for a
        specific timestamp.
        """
        ts = None
        if timestamp is True:
            ts = discord.utils.utcnow()
        elif timestamp:
            ts = timestamp

        embed = discord.Embed(
            title=title, description=description, color=color,
            timestamp=ts,
        )
        for field in (fields or []):
            name, value, *rest = field
            embed.add_field(name=name, value=value, inline=rest[0] if rest else True)
        if footer:
            embed.set_footer(text=footer)
        if thumbnail:
            embed.set_thumbnail(url=thumbnail)
        if image:
            embed.set_image(url=image)
        if author is not None:
            if isinstance(author, str):
                embed.set_author(name=author)
            else:
                embed.set_author(**author)
        await self.respond(embed=embed, ephemeral=ephemeral, **kwargs)

    async def dm(
        self,
        content: str | None = None,
        *,
        embed: discord.Embed | None = None,
        **kwargs,
    ) -> None:
        """Send a direct message to the user who invoked the command."""
        try:
            dm_kwargs: dict = dict(**kwargs)
            if content is not None:
                dm_kwargs["content"] = content
            if embed is not None:
                dm_kwargs["embed"] = embed
            await self.user.send(**dm_kwargs)
        except discord.Forbidden:
            raise RuntimeError(
                f"Cannot send a DM to {self.user} — they have DMs disabled or have blocked the bot."
            ) from None

    async def send_to(
        self,
        channel_id: int,
        content: str | None = None,
        **kwargs,
    ) -> None:
        """Send a message to any channel by ID.

        Looks up the channel from the client cache first; falls back to an API fetch.
        """
        try:
            channel = (
                self.interaction.client.get_channel(channel_id)
                or await self.interaction.client.fetch_channel(channel_id)
            )
        except discord.NotFound:
            raise RuntimeError(f"Channel {channel_id} does not exist.") from None
        except discord.Forbidden:
            raise RuntimeError(
                f"Bot does not have permission to access channel {channel_id}."
            ) from None
        await channel.send(content, **kwargs)  # type: ignore[union-attr]

    async def send_file(
        self,
        path: str,
        *,
        filename: str | None = None,
        content: str | None = None,
        ephemeral: bool = False,
    ) -> None:
        """Send a file attachment as the command response."""
        file = discord.File(path, filename=filename)
        await self.respond(content, file=file, ephemeral=ephemeral)

    async def edit_response(
        self,
        content: str | None = discord.utils.MISSING,
        *,
        embed: discord.Embed | None = discord.utils.MISSING,
        **kwargs,
    ) -> None:
        """Edit the bot's original response to this interaction.

        Useful for "Loading…" patterns — defer, do work, then edit in the result.
        Omitted fields are preserved; pass ``None`` explicitly to clear a field.
        """
        if content is not discord.utils.MISSING:
            kwargs["content"] = content
        if embed is not discord.utils.MISSING:
            kwargs["embed"] = embed
        await self.interaction.edit_original_response(**kwargs)

    # ── Member lookup ─────────────────────────────────────────

    @property
    def guild_id(self) -> int | None:
        """The ID of the guild the command was run in, or ``None`` in DMs.

        Shortcut for ``ctx.guild.id`` that is safe to call without a guild check.
        """
        return self.guild.id if self.guild else None

    @property
    def is_admin(self) -> bool:
        """``True`` if the invoking member has the administrator permission.

        Always ``False`` in DMs or when the member is not cached.
        """
        m = self.member
        return m is not None and m.guild_permissions.administrator

    @property
    def member(self) -> discord.Member | None:
        """The invoking user as a ``discord.Member``, or ``None`` in DMs.

        Unlike ``ctx.user`` (typed ``User | Member``), this property always
        returns a ``Member`` when the command is used inside a server, giving
        access to guild-specific info such as ``.roles``, ``.nick``, and
        ``.guild_permissions`` without an extra cast or lookup.
        """
        u = self.interaction.user
        return u if isinstance(u, discord.Member) else None

    def get_member(self, user_id: int) -> discord.Member | None:
        """Look up a guild member from the local cache without an API call.

        Returns ``None`` if the member is not cached or the command was run in a DM.
        """
        return self.guild.get_member(user_id) if self.guild else None

    async def fetch_member(self, user_id: int) -> discord.Member:
        """Fetch a guild member by user ID.

        Tries the guild cache first; falls back to an API call.
        Raises ``RuntimeError`` if called outside a guild.
        Raises ``discord.NotFound`` if the user is not in the guild.
        """
        if self.guild is None:
            raise RuntimeError("fetch_member requires a guild context")
        return await self.guild.fetch_member(user_id)

    @property
    def bot_permissions(self) -> discord.Permissions:
        """The bot's own permissions in the current channel.

        Returns ``channel.permissions_for(guild.me)`` — useful for checking
        whether the bot can attach files, embed links, manage messages, etc.
        Raises ``RuntimeError`` outside a guild.
        """
        if self.guild is None:
            raise RuntimeError("bot_permissions requires a guild context")
        return self.channel.permissions_for(self.guild.me)  # type: ignore[union-attr]

    async def forward(
        self,
        message: discord.Message,
        *,
        channel: discord.abc.Messageable | None = None,
    ) -> None:
        """Forward a message to this command's channel (or another channel).

        Uses discord.py's native ``Message.forward()`` when available
        (discord.py 2.5+).  Falls back to re-sending the content and embeds
        on older versions so the method always works.

        Parameters
        ----------
        message:
            The message to forward.
        channel:
            Destination channel.  Defaults to the command's own channel.
        """
        target = channel or self.channel
        if target is None:
            raise RuntimeError("No channel available to forward to.")
        if hasattr(message, "forward"):
            await message.forward(target)  # type: ignore[arg-type]
        else:
            # Fallback: copy text content and up to 10 embeds
            kwargs: dict = {}
            if message.content:
                kwargs["content"] = message.content
            if message.embeds:
                kwargs["embeds"] = message.embeds[:10]
            if message.attachments:
                files = [
                    await a.to_file() for a in message.attachments
                ]
                kwargs["files"] = files
            if not kwargs:
                return
            await target.send(**kwargs)  # type: ignore[union-attr]
