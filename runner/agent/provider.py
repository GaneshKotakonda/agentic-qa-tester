
import os
from typing import Protocol

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

from runner.agent.schema import MAX_BATCH_SIZE, AgentProposal


class ProposalProvider(Protocol):
    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        ...


class ProposalProviderError(ValueError):
    """A provider failure with a message safe to include in a run result."""


def _describe_gemini_error(exc: errors.APIError) -> str:
    code = exc.code
    if not isinstance(code, int) or not 400 <= code <= 599:
        return "Gemini API request failed"

    summary = {
        400: "invalid request parameters",
        401: "authentication failed. Check GEMINI_API_KEY",
        403: "permission denied. Check API key restrictions and project access",
        404: "model unavailable. Check GEMINI_MODEL and project access",
        429: "quota or rate limit exceeded",
    }.get(code, "server error" if code >= 500 else "request rejected")

    # Classify bad requests without copying server text or payloads into reports.
    if code == 400 and isinstance(exc.message, str):
        message = exc.message.casefold()
        if "api key" in message or "api_key_invalid" in message:
            summary = "authentication failed. Check GEMINI_API_KEY"
        elif "schema" in message:
            summary = "invalid response schema"

    return f"Gemini API HTTP {code} ({summary})"


class GeminiProvider:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        client=None,
    ):
        load_dotenv()

        self.request_count = 0
        self.last_error_status: int | None = None
        self.token_usage: dict[str, int] = {}
        self.model = (
            model
            or os.getenv(
                "GEMINI_MODEL",
                "gemini-3.5-flash-lite"
            )
        )

        if client is not None:
            self.client = client
        else:
            key = api_key or os.getenv("GEMINI_API_KEY")

            if not key:
                raise ValueError(
                    "GEMINI_API_KEY is not configured"
                )

            self.client = genai.Client(api_key=key)

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_ms: int = 20_000,
        max_batch_size: int = MAX_BATCH_SIZE,
    ) -> str:

        self.last_error_status = None
        try:
            schema = AgentProposal.model_json_schema()
            # Keep legacy step parsing local and advertise only the batch format to Gemini.
            del schema["properties"]["step"]
            steps_schema = schema["properties"]["steps"]["anyOf"][0]
            steps_schema["maxItems"] = max_batch_size
            self.request_count += 1
            response = self.client.models.generate_content(
                model=self.model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    http_options=types.HttpOptions(
                        timeout=min(timeout_ms, 20_000),
                        retry_options=types.HttpRetryOptions(attempts=1),
                    ),
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    # The legacy responseSchema type cannot represent additionalProperties.
                    response_json_schema=schema,
                    temperature=0,
                    max_output_tokens=1200,
                ),
            )
        except errors.APIError as exc:
            self.last_error_status = exc.code if isinstance(exc.code, int) else None
            raise ProposalProviderError(_describe_gemini_error(exc)) from None
        except httpx.RequestError:
            raise ProposalProviderError("Gemini transport request failed") from None

        usage = getattr(response, "usage_metadata", None)
        for key, attribute in (
            ("prompt_tokens", "prompt_token_count"),
            ("candidate_tokens", "candidates_token_count"),
            ("total_tokens", "total_token_count"),
        ):
            count = getattr(usage, attribute, None)
            if isinstance(count, int):
                self.token_usage[key] = self.token_usage.get(key, 0) + count

        text = response.text
        if not text:
            raise ProposalProviderError(
                "Gemini returned no action proposal"
            )

        return text
