"""The model behind the agent. The loop talks to this small interface, so tests can put a scripted
model in its place. Contents go in and out as plain JSON, exactly as they are stored in the transcript."""

from typing import Protocol

from app.config import settings

CALL_TIMEOUT_SECONDS = 40


class ModelUnavailable(Exception):
    """The model failed, refused, or the request limit was reached."""


class Model(Protocol):
    def generate(
        self,
        *,
        system: str,
        tools: list[dict],
        contents: list[dict],
        json_schema: dict | None = None,
    ) -> dict: ...


class GeminiModel:
    def __init__(self, api_key: str, model: str):
        from google import genai
        from google.genai import types

        # The free tier can be slow at busy hours. Give up on a call after 40 seconds instead of hanging.
        self._client = genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=CALL_TIMEOUT_SECONDS * 1000)
        )
        self._model = model

    def generate(
        self,
        *,
        system: str,
        tools: list[dict],
        contents: list[dict],
        json_schema: dict | None = None,
    ) -> dict:
        from google.genai import errors, types

        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[
                types.Tool(function_declarations=[types.FunctionDeclaration(**t) for t in tools])
            ]
            if tools
            else None,
            # We run the tools ourselves, one step at a time.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            response_mime_type="application/json" if json_schema else None,
            response_json_schema=json_schema,
        )
        try:
            response = self._client.models.generate_content(
                model=self._model,
                contents=[types.Content.model_validate(c) for c in contents],
                config=config,
            )
        except errors.APIError as error:
            raise ModelUnavailable(f"{error.code}: {str(error)[:200]}") from error
        except Exception as error:  # network trouble, timeouts
            raise ModelUnavailable(repr(error)[:200]) from error
        candidates = response.candidates or []
        if not candidates or not candidates[0].content or not candidates[0].content.parts:
            raise ModelUnavailable("the model returned no content")
        content = candidates[0].content.model_dump(mode="json", exclude_none=True)
        content["role"] = "model"
        return content


_model: Model | None = None


def get_model() -> Model:
    global _model
    if _model is None:
        if not settings().gemini_api_key:
            raise ModelUnavailable("GEMINI_API_KEY is not set")
        _model = GeminiModel(settings().gemini_api_key, settings().gemini_model)
    return _model


def set_model(model: Model | None) -> None:
    """Tests and the conversation test runner use this."""
    global _model
    _model = model
