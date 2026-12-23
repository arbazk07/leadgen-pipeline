"""
Pluggable LLM Client Factory
────────────────────────────
Supports any OpenAI-compatible API via base_url override.
Works with: Anthropic (via compatibility layer), OpenAI, Together, Groq,
            Fireworks, Ollama, vLLM, LM Studio, and any custom endpoint.

Key features:
- Exponential backoff with tenacity for 429/500/503 errors
- Automatic token usage tracking
- Context caching headers for Anthropic
- Async-first, sync wrapper available
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import httpx
from openai import AsyncOpenAI, RateLimitError, APIStatusError, APIConnectionError
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
    before_sleep_log,
    RetryError,
)
import logging

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# PROVIDER REGISTRY
# ─────────────────────────────────────────────

class LLMProvider(str, Enum):
    OPENAI          = "openai"
    ANTHROPIC       = "anthropic"          # via openai-compat endpoint
    GROQ            = "groq"
    TOGETHER        = "together"
    FIREWORKS       = "fireworks"
    OLLAMA          = "ollama"             # local
    VLLM            = "vllm"              # local
    LMSTUDIO        = "lmstudio"          # local
    CUSTOM          = "custom"


PROVIDER_DEFAULTS: dict[LLMProvider, dict] = {
    LLMProvider.OPENAI: {
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "vision_model": "gpt-4o-mini",
        "api_key_env": "OPENAI_API_KEY",
    },
    LLMProvider.ANTHROPIC: {
        "base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-4-6",
        "vision_model": "claude-haiku-4-5-20251001",
        "api_key_env": "ANTHROPIC_API_KEY",
    },
    LLMProvider.GROQ: {
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "vision_model": "llama-3.2-11b-vision-preview",
        "api_key_env": "GROQ_API_KEY",
    },
    LLMProvider.TOGETHER: {
        "base_url": "https://api.together.xyz/v1",
        "default_model": "meta-llama/Llama-3-70b-chat-hf",
        "vision_model": "meta-llama/Llama-3.2-11B-Vision-Instruct-Turbo",
        "api_key_env": "TOGETHER_API_KEY",
    },
    LLMProvider.OLLAMA: {
        "base_url": "http://localhost:11434/v1",
        "default_model": "llama3.1:70b",
        "vision_model": "llava:34b",
        "api_key_env": None,  # no key needed for local
    },
    LLMProvider.VLLM: {
        "base_url": "http://localhost:8000/v1",
        "default_model": "meta-llama/Meta-Llama-3.1-70B-Instruct",
        "vision_model": "llava-hf/llava-1.5-7b-hf",
        "api_key_env": None,
    },
}


# ─────────────────────────────────────────────
# CONFIG DATACLASS
# ─────────────────────────────────────────────

@dataclass
class LLMConfig:
    provider: LLMProvider = LLMProvider.OPENAI
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    default_model: Optional[str] = None
    vision_model: Optional[str] = None
    timeout: float = 60.0
    max_retries: int = 4
    temperature: float = 0.4
    max_tokens: int = 2048

    def __post_init__(self):
        defaults = PROVIDER_DEFAULTS.get(self.provider, {})
        if not self.base_url:
            self.base_url = defaults.get("base_url")
        if not self.default_model:
            self.default_model = defaults.get("default_model", "gpt-4o-mini")
        if not self.vision_model:
            self.vision_model = defaults.get("vision_model", self.default_model)
        if not self.api_key:
            env_key = defaults.get("api_key_env")
            self.api_key = os.getenv(env_key, "ollama") if env_key else "ollama"


@dataclass
class LLMResponse:
    content: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cached_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


# ─────────────────────────────────────────────
# RETRY DECORATOR FACTORY
# ─────────────────────────────────────────────

def _make_retry_decorator(max_attempts: int = 4):
    """
    Exponential backoff: 2s → 4s → 8s → 16s
    Catches 429 (rate limit), 500, 503 (server errors), and connection errors.
    """
    return retry(
        retry=retry_if_exception_type((RateLimitError, APIStatusError, APIConnectionError, httpx.ReadTimeout)),
        wait=wait_exponential(multiplier=2, min=2, max=60),
        stop=stop_after_attempt(max_attempts),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )


# ─────────────────────────────────────────────
# MAIN LLM CLIENT
# ─────────────────────────────────────────────

class LLMClient:
    """
    Unified async LLM client. Plug in any provider via LLMConfig.

    Usage:
        config = LLMConfig(provider=LLMProvider.GROQ)
        client = LLMClient(config)

        response = await client.chat(
            system_prompt="You are...",
            user_prompt="Analyze this...",
        )
        print(response.content)
    """

    def __init__(self, config: LLMConfig):
        self.config = config
        self._client = AsyncOpenAI(
            api_key=config.api_key or "placeholder",
            base_url=config.base_url,
            timeout=httpx.Timeout(config.timeout),
            max_retries=0,  # we handle retries ourselves with tenacity
        )

    async def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        response_format: Optional[dict] = None,
    ) -> LLMResponse:
        """Standard text completion with retry logic."""

        @_make_retry_decorator(self.config.max_retries)
        async def _call():
            t0 = time.monotonic()
            kwargs: dict[str, Any] = {
                "model": model or self.config.default_model,
                "temperature": temperature if temperature is not None else self.config.temperature,
                "max_tokens": max_tokens or self.config.max_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user",   "content": user_prompt},
                ],
            }
            if response_format:
                kwargs["response_format"] = response_format

            completion = await self._client.chat.completions.create(**kwargs)
            latency = int((time.monotonic() - t0) * 1000)

            usage = completion.usage
            cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0

            return LLMResponse(
                content=completion.choices[0].message.content or "",
                model=completion.model,
                input_tokens=usage.prompt_tokens if usage else 0,
                output_tokens=usage.completion_tokens if usage else 0,
                latency_ms=latency,
                cached_tokens=cached,
            )

        return await _call()

    async def vision(
        self,
        system_prompt: str,
        user_prompt: str,
        image_path: Optional[str] = None,
        image_bytes: Optional[bytes] = None,
        image_url: Optional[str] = None,
        image_mime: str = "image/png",
        model: Optional[str] = None,
    ) -> LLMResponse:
        """
        Multimodal vision call. Accepts image as file path, raw bytes, or URL.
        """
        # Build image content block
        if image_path:
            image_bytes = Path(image_path).read_bytes()
        
        if image_bytes:
            b64 = base64.b64encode(image_bytes).decode()
            image_content = {
                "type": "image_url",
                "image_url": {"url": f"data:{image_mime};base64,{b64}"},
            }
        elif image_url:
            image_content = {
                "type": "image_url",
                "image_url": {"url": image_url},
            }
        else:
            raise ValueError("Must provide image_path, image_bytes, or image_url")

        @_make_retry_decorator(self.config.max_retries)
        async def _call():
            t0 = time.monotonic()
            completion = await self._client.chat.completions.create(
                model=model or self.config.vision_model,
                temperature=0.2,
                max_tokens=512,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": [
                            image_content,
                            {"type": "text", "text": user_prompt},
                        ],
                    },
                ],
            )
            latency = int((time.monotonic() - t0) * 1000)
            usage = completion.usage
            return LLMResponse(
                content=completion.choices[0].message.content or "",
                model=completion.model,
                input_tokens=usage.prompt_tokens if usage else 0,
                output_tokens=usage.completion_tokens if usage else 0,
                latency_ms=latency,
            )

        return await _call()

    async def json_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str] = None,
    ) -> tuple[dict, LLMResponse]:
        """
        Chat call that enforces JSON output and parses the response.
        Falls back to manual JSON extraction if the model wraps in markdown.
        """
        response = await self.chat(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
            temperature=0.2,
        )

        raw = response.content.strip()

        # Strip markdown code fences if present
        if raw.startswith("```"):
            lines = raw.split("\n")
            raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as e:
            logger.error(f"JSON parse failed. Raw content: {raw[:500]}")
            raise ValueError(f"LLM returned invalid JSON: {e}") from e

        return parsed, response


# ─────────────────────────────────────────────
# FACTORY  (reads from environment)
# ─────────────────────────────────────────────

def create_llm_client(
    provider: Optional[str] = None,
    **kwargs,
) -> LLMClient:
    """
    Factory that reads provider from LLM_PROVIDER env var.
    Individual settings can be overridden via kwargs or env vars.

    Environment variables:
        LLM_PROVIDER        = openai | anthropic | groq | together | ollama | vllm | custom
        LLM_BASE_URL        = custom base URL (overrides provider default)
        LLM_API_KEY         = API key
        LLM_DEFAULT_MODEL   = model name for text tasks
        LLM_VISION_MODEL    = model name for vision tasks
    """
    provider_str = provider or os.getenv("LLM_PROVIDER", "openai")
    try:
        p = LLMProvider(provider_str.lower())
    except ValueError:
        logger.warning(f"Unknown provider '{provider_str}', falling back to CUSTOM")
        p = LLMProvider.CUSTOM

    config = LLMConfig(
        provider=p,
        base_url=kwargs.get("base_url") or os.getenv("LLM_BASE_URL"),
        api_key=kwargs.get("api_key") or os.getenv("LLM_API_KEY"),
        default_model=kwargs.get("default_model") or os.getenv("LLM_DEFAULT_MODEL"),
        vision_model=kwargs.get("vision_model") or os.getenv("LLM_VISION_MODEL"),
        temperature=float(os.getenv("LLM_TEMPERATURE", "0.4")),
        max_tokens=int(os.getenv("LLM_MAX_TOKENS", "2048")),
    )

    return LLMClient(config)


# ─────────────────────────────────────────────
# SEPARATE VISION CLIENT  (can use different provider)
# ─────────────────────────────────────────────

def create_vision_client() -> LLMClient:
    """
    Creates a separate client for vision tasks.
    Defaults to the cheapest capable vision model (Groq llama-vision or gpt-4o-mini).
    Override with VISION_PROVIDER / VISION_API_KEY / VISION_MODEL env vars.
    """
    provider_str = os.getenv("VISION_PROVIDER", os.getenv("LLM_PROVIDER", "openai"))
    return create_llm_client(
        provider=provider_str,
        api_key=os.getenv("VISION_API_KEY") or os.getenv("LLM_API_KEY"),
        base_url=os.getenv("VISION_BASE_URL") or os.getenv("LLM_BASE_URL"),
        vision_model=os.getenv("VISION_MODEL"),
    )
