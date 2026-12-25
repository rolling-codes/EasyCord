"""Abstract and concrete AI provider implementations."""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Any, Optional, Protocol, runtime_checkable


@runtime_checkable
class AIProviderProtocol(Protocol):
    """Structural type for AI providers."""
    
    async def query(self, prompt: str, **kwargs) -> str:
        """Send prompt to AI, return response text."""

class AIProvider(ABC):
    """Abstract base for AI API providers."""

    def __init__(self, api_key: Optional[str], model: str) -> None:
        self._api_key = api_key
        self._model = model
        self._client = None

    @abstractmethod
    def _init_client(self) -> None:
        """Initialize SDK client. Subclass must implement."""

    @abstractmethod
    async def query(self, prompt: str) -> str:
        """Send prompt to AI, return response text."""

    async def _run_query(self, request: Callable[[], Awaitable[Any]]) -> Any:
        """Initialize the SDK lazily and await its cancellation-aware request."""
        self._init_client()
        return await request()


class _APIKeyProvider(AIProvider):
    """Shared key resolution for providers requiring an API key."""

    ENV_KEY: str

    def __init__(self, api_key: str | None, model: str) -> None:
        resolved_key = api_key or os.getenv(self.ENV_KEY)
        if not resolved_key:
            raise ValueError(f"{self.ENV_KEY} env var or api_key param required")
        super().__init__(resolved_key, model)


class _ChatCompletionProvider(_APIKeyProvider):
    """Shared OpenAI-style chat completion request and response contract."""

    async def query(self, prompt: str) -> str:
        completion = await self._run_query(
            lambda: self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": "user", "content": prompt}],
            ),
        )
        return completion.choices[0].message.content


class AnthropicProvider(_APIKeyProvider):
    """Claude API via Anthropic SDK."""

    DEFAULT_MODEL = "claude-sonnet-4-6"
    ENV_KEY = "ANTHROPIC_API_KEY"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(api_key, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                from anthropic import AsyncAnthropic
            except ImportError:
                raise ImportError(
                    "anthropic package required. Install with: pip install anthropic"
                )
            self._client = AsyncAnthropic(api_key=self._api_key)

    async def query(self, prompt: str) -> str:
        message = await self._run_query(
            lambda: self._client.messages.create(
                model=self._model,
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            ),
        )
        return message.content[0].text


class OpenAIProvider(_ChatCompletionProvider):
    """ChatGPT API via OpenAI SDK."""

    DEFAULT_MODEL = "gpt-4o"
    ENV_KEY = "OPENAI_API_KEY"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(api_key, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                from openai import AsyncOpenAI
            except ImportError:
                raise ImportError(
                    "openai package required. Install with: pip install openai"
                )
            self._client = AsyncOpenAI(api_key=self._api_key)


class GeminiProvider(_APIKeyProvider):
    """Google Gemini API via google-generativeai SDK."""

    DEFAULT_MODEL = "gemini-1.5-flash"
    ENV_KEY = "GOOGLE_API_KEY"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(api_key, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                import google.generativeai as genai  # pyright: ignore[reportMissingImports]
            except ImportError:
                raise ImportError(
                    "google-generativeai package required. "
                    "Install with: pip install google-generativeai"
                )
            genai.configure(api_key=self._api_key)
            self._client = genai.GenerativeModel(self._model)

    async def query(self, prompt: str) -> str:
        response = await self._run_query(
            lambda: self._client.generate_content_async(prompt),
        )
        return response.text


class OllamaProvider(AIProvider):
    """Local Ollama models via ollama SDK."""

    DEFAULT_MODEL = "llama2"
    ENV_KEY = None

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(None, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                import ollama
            except ImportError:
                raise ImportError(
                    "ollama package required. Install with: pip install ollama"
                )
            self._client = ollama.AsyncClient()

    async def query(self, prompt: str) -> str:
        response = await self._run_query(
            lambda: self._client.chat(
                model=self._model,
                messages=[{"role": "user", "content": prompt}],
            ),
        )
        return response["message"]["content"]


class MistralProvider(_APIKeyProvider):
    """Mistral API via mistralai SDK."""

    DEFAULT_MODEL = "mistral-large-latest"
    ENV_KEY = "MISTRAL_API_KEY"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(api_key, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                from mistralai.async_client import MistralAsyncClient  # pyright: ignore[reportMissingImports]
            except ImportError:
                raise ImportError(
                    "mistralai package required. Install with: pip install mistralai"
                )
            self._client = MistralAsyncClient(api_key=self._api_key)

    async def query(self, prompt: str) -> str:
        message = await self._run_query(
            lambda: self._client.chat(
                model=self._model,
                messages=[{"role": "user", "content": prompt}],
            ),
        )
        return message.choices[0].message.content


class GroqProvider(_ChatCompletionProvider):
    """Groq API via groq SDK."""

    DEFAULT_MODEL = "mixtral-8x7b-32768"
    ENV_KEY = "GROQ_API_KEY"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(api_key, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                from groq import AsyncGroq  # pyright: ignore[reportMissingImports]
            except ImportError:
                raise ImportError(
                    "groq package required. Install with: pip install groq"
                )
            self._client = AsyncGroq(api_key=self._api_key)


class HuggingFaceProvider(_APIKeyProvider):
    """Hugging Face Inference API."""

    DEFAULT_MODEL = "meta-llama/Llama-2-70b-chat-hf"
    ENV_KEY = "HF_API_KEY"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(api_key, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                from huggingface_hub import AsyncInferenceClient
            except ImportError:
                raise ImportError(
                    "huggingface-hub package required. "
                    "Install with: pip install huggingface-hub"
                )
            self._client = AsyncInferenceClient(
                model=self._model,
                token=self._api_key,
            )

    async def query(self, prompt: str) -> str:
        response = await self._run_query(
            lambda: self._client.text_generation(prompt, max_new_tokens=1024),
        )
        return response


class TogetherAIProvider(_APIKeyProvider):
    """Together.ai open-source model hosting."""

    DEFAULT_MODEL = "meta-llama/Llama-2-70b-chat-hf"
    ENV_KEY = "TOGETHER_API_KEY"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(api_key, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                import together  # pyright: ignore[reportMissingImports]
            except ImportError:
                raise ImportError(
                    "together package required. Install with: pip install together"
                )
            together.api_key = self._api_key
            self._client = together

    async def query(self, prompt: str) -> str:
        response = await self._run_query(
            lambda: self._client.AsyncComplete.create(
                model=self._model,
                prompt=prompt,
                max_tokens=1024,
                stop=[],
                temperature=0.7,
                top_p=0.7,
                top_k=50,
            ),
        )
        return response.choices[0].text


class LiteLLMProvider(_APIKeyProvider):
    """LiteLLM proxy for 100+ models."""

    DEFAULT_MODEL = "gpt-3.5-turbo"
    ENV_KEY = "LITELLM_API_KEY"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        super().__init__(api_key, model)

    def _init_client(self) -> None:
        if self._client is None:
            try:
                from litellm import acompletion  # pyright: ignore[reportMissingImports]
            except ImportError:
                raise ImportError(
                    "litellm package required. Install with: pip install litellm"
                )
            self._client = acompletion

    async def query(self, prompt: str) -> str:
        from easycord.orchestrator import _provider_deadline

        async def request():
            # LiteLLM can still dispatch synchronous backends inside acompletion.
            # Pass the remaining budget to the SDK and disable its internal retries.
            deadline = _provider_deadline.get()
            options = {}
            if deadline is not None:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError("Provider request deadline expired")
                options = {"timeout": remaining, "num_retries": 0}
            return await self._client(
                model=self._model,
                api_key=self._api_key,
                messages=[{"role": "user", "content": prompt}],
                **options,
            )

        response = await self._run_query(request)
        return response["choices"][0]["message"]["content"]
