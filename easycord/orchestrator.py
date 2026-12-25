"""AI orchestration layer — routing, tool loops, context management."""
from __future__ import annotations

import asyncio
import inspect
import logging
from abc import ABC, abstractmethod
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Any, Optional

from easycord.tools import ToolRegistry

logger = logging.getLogger("easycord.orchestrator")
_provider_deadline: ContextVar[float | None] = ContextVar("provider_deadline", default=None)

if TYPE_CHECKING:
    from easycord.context import Context
    from easycord.conversation_memory import ConversationMemory
    from easycord.plugins._ai_providers import AIProviderProtocol


@dataclass
class RunContext:
    """Context for orchestrator.run()."""

    messages: list[dict[str, Any]]
    ctx: Context | None  # Discord context for permission checks
    max_steps: int = 5
    timeout_ms: int = 30000  # Timeout for each provider query
    system_prompt: str | None = None  # AI system context
    conversation_memory: ConversationMemory | None = None  # For multi-turn


@dataclass
class FinalResponse:
    """Result from orchestrator."""

    text: str
    provider: Optional["AIProviderProtocol"] = None
    steps: int = 0


class ProviderStrategy(ABC):
    """Abstract provider selection strategy."""

    @abstractmethod
    def select(
        self, run_ctx: RunContext, attempt: int
    ) -> "AIProviderProtocol":
        """Select provider for this attempt. Raise on no more options."""


class FallbackStrategy(ProviderStrategy):
    """Try providers in chain; move to next on failure."""

    def __init__(self, providers: list["AIProviderProtocol"]):
        self.providers = providers

    def select(self, run_ctx: RunContext, attempt: int) -> "AIProviderProtocol":
        if attempt >= len(self.providers):
            raise IndexError("No more providers to try")
        return self.providers[attempt]


class Orchestrator:
    """Coordinate provider selection, tool execution, and looping."""

    def __init__(
        self,
        strategy: ProviderStrategy,
        tools: ToolRegistry,
    ):
        self.strategy = strategy
        self.tools = tools

    async def run(self, run_ctx: RunContext) -> FinalResponse:
        """Execute orchestration loop."""
        max_steps = run_ctx.max_steps
        attempt = 0
        steps = 0
        messages = list(run_ctx.messages)

        # Prepend system prompt if provided
        if run_ctx.system_prompt:
            messages.insert(
                0,
                {
                    "role": "system",
                    "content": run_ctx.system_prompt,
                },
            )

        # Cache provider schema and formatted messages (avoid repeated generation)
        tools_schema = self.tools.to_provider_schema(run_ctx.ctx) if run_ctx.ctx else []

        total_providers = (
            len(self.strategy.providers)
            if isinstance(self.strategy, FallbackStrategy)
            else "?"
        )

        while steps < max_steps:
            try:
                provider = self.strategy.select(run_ctx, attempt)
            except IndexError:
                logger.error(
                    "All AI providers exhausted after %d attempt(s)",
                    attempt,
                )
                return FinalResponse(
                    text="All providers exhausted",
                    provider=None,
                    steps=steps,
                )

            logger.debug(
                "AI request: trying provider %s (attempt %d/%s)",
                type(provider).__name__,
                attempt + 1,
                total_providers,
            )

            try:
                # Query provider
                prompt = self._format_messages(messages)
                timeout = run_ctx.timeout_ms / 1000.0
                token = _provider_deadline.set(monotonic() + timeout)
                try:
                    output = await asyncio.wait_for(
                        self._query_provider(provider, prompt, tools_schema or None),
                        timeout=timeout,
                    )
                finally:
                    _provider_deadline.reset(token)

                # Check for tool call
                is_plain_text = isinstance(output, str)
                tool_call = None if is_plain_text else getattr(output, "tool_call", None)
                if tool_call:
                    # Every tool request uses the loop budget, including rejected
                    # calls, so a provider cannot retry unavailable tools forever.
                    steps += 1
                    if run_ctx.ctx is None:
                        messages.append(
                            {
                                "role": "assistant",
                                "content": f"Tool '{tool_call.name}' not available: no Discord context",
                            }
                        )
                        continue

                    # execute() performs permission and rate-limit checks itself.
                    # A separate preflight would charge the same call twice.
                    result = await self.tools.execute(run_ctx.ctx, tool_call)

                    messages.append(
                        {
                            "role": "tool",
                            "name": tool_call.name,
                            "content": result.output if result.success else result.error,
                        }
                    )
                    continue

                # Plain strings (including empty ones) and structured text share
                # finalization; tool requests above retain priority over text.
                text = output if is_plain_text else getattr(output, "text", None)
                if is_plain_text or (isinstance(text, str) and text):
                    logger.debug(
                        "AI request handled by provider %s",
                        type(provider).__name__,
                    )
                    # Save to conversation memory if provided
                    if run_ctx.conversation_memory and run_ctx.ctx:
                        run_ctx.conversation_memory.add_assistant_message(
                            run_ctx.ctx.user.id,
                            text,
                            run_ctx.ctx.guild.id if run_ctx.ctx.guild else None,
                        )
                    return FinalResponse(
                        text=text,
                        provider=provider,
                        steps=steps,
                    )

                # Neither tool nor text — try fallback
                attempt += 1
                continue

            except Exception as e:
                logger.warning(
                    "AI provider %s failed (%s: %s), falling back to next",
                    type(provider).__name__,
                    type(e).__name__,
                    e,
                )
                attempt += 1
                continue

        return FinalResponse(
            text="Max steps reached",
            provider=None,
            steps=steps,
        )

    async def _query_provider(
        self,
        provider: "AIProviderProtocol",
        prompt: str,
        tools_schema: list[dict[str, Any]] | None,
    ):
        """Call providers with tools only when their query signature supports it."""
        # Cache signature support in provider instance to avoid repeated inspection
        if not hasattr(provider, "_cached_supports_tools"):
            query = provider.query
            signature = inspect.signature(query)
            supports_tools = any(
                p.kind is inspect.Parameter.VAR_KEYWORD or name == "tools"
                for name, p in signature.parameters.items()
            )
            try:
                setattr(provider, "_cached_supports_tools", supports_tools)
            except AttributeError:
                # Structural providers may use slots or be frozen objects.
                pass
        else:
            supports_tools = getattr(provider, "_cached_supports_tools", False)

        if supports_tools:
            return await provider.query(prompt=prompt, tools=tools_schema)
        return await provider.query(prompt)

    @staticmethod
    def _format_messages(messages: list[dict[str, str]]) -> str:
        """Convert chat-style messages into the plain prompt used by legacy providers."""
        lines = []
        for message in messages:
            role = message.get("role", "user")
            content = message.get("content", "")
            if role == "tool" and message.get("name"):
                role = f"tool:{message['name']}"
            lines.append(f"{role}: {content}")
        return "\n".join(lines)
