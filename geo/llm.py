"""The AI helper used for grouping and drafting: a main Gemini model and a fallback."""
import json
import re

from . import config
from .config import env
from .http import ApiError, QuotaExhausted, request

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"


def _gemini(model, prompt):
    data = request("POST", GEMINI_URL.format(model),
                   headers={"x-goog-api-key": env("GEMINI_API_KEY")},
                   json={"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                         "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}})
    return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])


def ask_json(prompt, models=config.WORK_MODELS):
    """Return the model's JSON object. Raises QuotaExhausted only if every model is out of quota."""
    if not env("GEMINI_API_KEY"):
        raise ApiError("No AI key set: add GEMINI_API_KEY")
    errors = []
    for model in models:
        for _ in range(2):  # a second go when the reply is not valid JSON
            try:
                reply = json.loads(re.sub(r"^```(?:json)?|```$", "", _gemini(model, prompt).strip()))
                if isinstance(reply, dict):
                    return reply
                errors.append(ApiError("reply was not a JSON object"))
            except ApiError as e:
                errors.append(e)
                break
            except (ValueError, KeyError, IndexError) as e:
                errors.append(ApiError(f"unusable reply: {type(e).__name__}"))
    kind = QuotaExhausted if all(isinstance(e, QuotaExhausted) for e in errors) else ApiError
    raise kind("; ".join(str(e) for e in errors))
