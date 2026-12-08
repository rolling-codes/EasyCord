"""Offline SDK contracts for the bundled provider adapters."""
import builtins
import inspect
import sys
import threading
from types import ModuleType, SimpleNamespace

import pytest

from easycord.plugins import _ai_providers as providers

CASES = [
    (providers.AnthropicProvider, "anthropic", "Anthropic", "claude-sonnet-4-6"),
    (providers.OpenAIProvider, "openai", "OpenAI", "gpt-4o"),
    (providers.GeminiProvider, "google.generativeai", "GenerativeModel", "gemini-1.5-flash"),
    (providers.OllamaProvider, "ollama", None, "llama2"),
    (providers.MistralProvider, "mistralai.client", "MistralClient", "mistral-large-latest"),
    (providers.GroqProvider, "groq", "Groq", "mixtral-8x7b-32768"),
    (providers.HuggingFaceProvider, "huggingface_hub", "InferenceClient", "meta-llama/Llama-2-70b-chat-hf"),
    (providers.TogetherAIProvider, "together", None, "meta-llama/Llama-2-70b-chat-hf"),
    (providers.LiteLLMProvider, "litellm", "completion", "gpt-3.5-turbo"),
]


@pytest.mark.parametrize("provider_type,module_name,constructor,default_model", CASES)
def test_public_provider_signatures_and_inheritance(
    provider_type, module_name, constructor, default_model,
):
    signature = inspect.signature(provider_type)
    assert list(signature.parameters) == ["api_key", "model"]
    assert signature.parameters["api_key"].default is None
    assert signature.parameters["model"].default == default_model
    assert all(parameter.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
               for parameter in signature.parameters.values())
    assert list(inspect.signature(provider_type.query).parameters) == ["self", "prompt"]
    assert inspect.iscoroutinefunction(provider_type.query)
    assert issubclass(provider_type, providers.AIProvider)


def install_sdk(monkeypatch, provider_type, module_name, constructor):
    module = ModuleType(module_name)
    calls = []
    initializations = []
    failure = []
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="reply"))])
    if provider_type is providers.AnthropicProvider:
        response = SimpleNamespace(content=[SimpleNamespace(text="reply")])
    elif provider_type is providers.GeminiProvider:
        response = SimpleNamespace(text="reply")
    elif provider_type is providers.OllamaProvider:
        response = {"message": {"content": "reply"}}
    elif provider_type is providers.HuggingFaceProvider:
        response = "reply"
    elif provider_type is providers.TogetherAIProvider:
        response = {"output": {"choices": [{"text": "reply"}]}}
    elif provider_type is providers.LiteLLMProvider:
        response = {"choices": [{"message": {"content": "reply"}}]}

    def operation(*args, **kwargs):
        calls.append((args, kwargs, threading.get_ident()))
        if failure:
            raise failure[0]
        return response

    client = SimpleNamespace(
        messages=SimpleNamespace(create=operation),
        chat=operation if provider_type is providers.MistralProvider else SimpleNamespace(
            completions=SimpleNamespace(create=operation)),
        generate_content=operation, text_generation=operation,
    )

    def initialize(*args, **kwargs):
        initializations.append((args, kwargs))
        return client

    if constructor:
        setattr(module, constructor, operation if provider_type is providers.LiteLLMProvider else initialize)
    if provider_type is providers.GeminiProvider:
        module.configure = lambda **kwargs: initializations.append(((), kwargs))
    elif provider_type is providers.OllamaProvider:
        module.chat = operation
    elif provider_type is providers.TogetherAIProvider:
        module.Complete = SimpleNamespace(create=operation)

    monkeypatch.setitem(sys.modules, module_name, module)
    if "." in module_name:
        parent_name, child_name = module_name.split(".")
        parent = ModuleType(parent_name)
        parent.__path__ = []
        setattr(parent, child_name, module)
        monkeypatch.setitem(sys.modules, parent_name, parent)
    return calls, initializations, failure, module


@pytest.mark.parametrize("provider_type,module_name,constructor,default_model", CASES)
async def test_sdk_query_contracts_and_lazy_client_reuse(
    monkeypatch, provider_type, module_name, constructor, default_model,
):
    calls, initializations, failure, module = install_sdk(
        monkeypatch, provider_type, module_name, constructor)
    provider = provider_type(api_key="explicit-key")
    assert provider._model == default_model
    assert provider._client is None
    assert not initializations and not calls
    assert await provider.query("hello") == "reply"
    assert await provider.query("again") == "reply"
    assert len(calls) == 2
    assert all(thread_id != threading.get_ident() for _, _, thread_id in calls)
    model = default_model
    messages = [{"role": "user", "content": "hello"}]
    expected_args = ()
    expected_kwargs = {"model": model, "messages": messages}
    if provider_type is providers.AnthropicProvider:
        expected_kwargs["max_tokens"] = 1024
    elif provider_type is providers.GeminiProvider:
        expected_args, expected_kwargs = ("hello",), {}
    elif provider_type is providers.HuggingFaceProvider:
        expected_args, expected_kwargs = ("hello",), {"max_new_tokens": 1024}
    elif provider_type is providers.TogetherAIProvider:
        expected_kwargs = {"model": model, "prompt": "hello", "max_tokens": 1024}
    elif provider_type is providers.LiteLLMProvider:
        expected_kwargs["api_key"] = "explicit-key"
    assert calls[0][:2] == (expected_args, expected_kwargs)
    if provider_type is providers.GeminiProvider:
        assert initializations == [((), {"api_key": "explicit-key"}), ((model,), {})]
    elif provider_type is providers.HuggingFaceProvider:
        assert initializations == [((), {"model": model, "token": "explicit-key"})]
    elif constructor and provider_type is not providers.LiteLLMProvider:
        assert initializations == [((), {"api_key": "explicit-key"})]
    else:
        assert not initializations
    if provider_type is providers.TogetherAIProvider:
        assert module.api_key == "explicit-key"
    failure.append(RuntimeError("SDK failed"))
    with pytest.raises(RuntimeError, match="SDK failed") as exc:
        await provider.query("failure")
    assert exc.value is failure[0]


@pytest.mark.parametrize("provider_type,module_name,constructor,default_model", CASES)
def test_constructor_key_resolution_and_model_override(
    monkeypatch, provider_type, module_name, constructor, default_model,
):
    if provider_type.ENV_KEY:
        monkeypatch.delenv(provider_type.ENV_KEY, raising=False)
        with pytest.raises(ValueError, match=f"{provider_type.ENV_KEY} env var or api_key param required"):
            provider_type()
        monkeypatch.setenv(provider_type.ENV_KEY, "environment-key")
        assert provider_type()._api_key == "environment-key"
        assert provider_type(api_key="")._api_key == "environment-key"
    explicit = provider_type(api_key="explicit-key", model="custom-model")
    assert explicit._api_key == (None if provider_type is providers.OllamaProvider else "explicit-key")
    assert explicit._model == "custom-model"


@pytest.mark.parametrize("provider_type,module_name,constructor,default_model", CASES)
async def test_missing_sdk_stays_lazy_and_has_install_guidance(
    monkeypatch, provider_type, module_name, constructor, default_model,
):
    original_import = builtins.__import__

    def missing_sdk(name, *args, **kwargs):
        if name == module_name:
            raise ImportError("not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_sdk)
    provider = provider_type(api_key="explicit-key")
    package = {"google.generativeai": "google-generativeai", "mistralai.client": "mistralai",
               "huggingface_hub": "huggingface-hub"}.get(module_name, module_name)
    with pytest.raises(ImportError) as exc:
        await provider.query("hello")
    assert str(exc.value) == f"{package} package required. Install with: pip install {package}"
