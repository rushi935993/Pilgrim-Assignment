"""The AI helper used for grouping and drafting. Gemini first, Groq as fallback."""
import json
import re

from . import config
from .config import env
from .http import ApiError, QuotaExhausted, request

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


def _gemini(prompt):
    data = request("POST", GEMINI_URL.format(config.GEMINI_WORK_MODEL),
                   headers={"x-goog-api-key": env("GEMINI_API_KEY")},
                   json={"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                         "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}})
    return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])


def _groq(prompt):
    data = request("POST", GROQ_URL, headers={"Authorization": f"Bearer {env('GROQ_API_KEY')}"},
                   json={"model": config.GROQ_WORK_MODEL, "temperature": 0.2,
                         "response_format": {"type": "json_object"},
                         "messages": [{"role": "user", "content": prompt}]})
    return data["choices"][0]["message"]["content"]


def ask_json(prompt):
    """Return the model's JSON object. Raises QuotaExhausted only if every provider is out."""
    providers = [f for f, key in ((_gemini, "GEMINI_API_KEY"), (_groq, "GROQ_API_KEY")) if env(key)]
    if not providers:
        raise ApiError("No AI key set: add GEMINI_API_KEY or GROQ_API_KEY")
    errors = []
    for provider in providers:
        for _ in range(2):  # a second go when the reply is not valid JSON
            try:
                reply = json.loads(re.sub(r"^```(?:json)?|```$", "", provider(prompt).strip()))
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
