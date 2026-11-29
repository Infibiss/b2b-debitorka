"""Optional generic wording only; this module never receives customer records.

Official request contract checked 2026-10-24:
https://aistudio.yandex.ru/en/docs/ai-studio/text-generation/api-ref/TextGeneration/completion
"""
import json
import os
import re
import hashlib
import threading
import time

import httpx

ENDPOINT = "https://ai.api.cloud.yandex.net/foundationModels/v1/completion"
FORBIDDEN = re.compile(r"руб|копе|сумм|стоим|процент|скид|реквизит|банк|карт|бик|сч[её]т|суд|штраф|пен[яию]|закон|пристав|иск|угроз|санкц|обязат|долг|задолж|немед|претенз|коллект|уголов|арест|изъят|досудеб|должны|перевед|перечисл|срочн", re.IGNORECASE)
CHARACTERS = re.compile(r"[А-Яа-яЁё .,!?;:—–()«»\"\-]+")
# An allowlist makes semantic scope small: no newly invented action, amount,
# condition, recipient, legal claim or physical visit can pass this boundary.
VOCABULARY = set("""подскажите пожалуйста когда планируется оплата просим сообщить
дату оплаты и подтвердить её ее ответным письмом если нужны документы для сверки
сообщите нам по поставке есть разногласия детали благодарим вас за обратную связь
можете ли вы уточнить ожидаемую направить информацию планируемой дате ожидаем
вашего ответа поможем подготовить недостающие уточняющие уточнения уточните чтобы
проверить данные добрый день здравствуйте приветствуем уважением спасибо ваш планируемую
сотрудничество благодарностью ответ с о в готовы будем признательны""".split())
_cache = {}
_cache_lock = threading.Lock()
MODEL_URI = re.compile(r"gpt://[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?")


def configured():
    from .ai_provider import offline
    return not offline() and bool(os.getenv("YANDEX_API_KEY") and MODEL_URI.fullmatch(os.getenv("YANDEX_MODEL", "")))


def configuration_status():
    """Operator-facing metadata only: never return credentials or model folder IDs."""
    missing = [name for name in ("YANDEX_API_KEY", "YANDEX_MODEL") if not os.getenv(name)]
    valid_model = bool(MODEL_URI.fullmatch(os.getenv("YANDEX_MODEL", "")))
    return {"configured": configured(), "missing": missing,
            "reason": "missing_configuration" if missing else "ready" if valid_model else "invalid_model_uri",
            "key_id_present": bool(os.getenv("YANDEX_API_KEY_ID"))}


def probe():
    """One live request, bypassing cached fallbacks; report only redacted outcomes."""
    result = configuration_status()
    if not result["configured"]:
        return {**result, "status": "configuration_error"}
    _, source, reason, http_status = _generate_result("soft")
    return {**result, "status": "ok" if source == "yandex" else "unavailable",
            "source": source, "reason": reason, "http_status": http_status}


def fallback(tone):
    return {
        "greeting": "Здравствуйте!",
        "request": "Подскажите, пожалуйста, когда планируется оплата? Если нужны документы для сверки, сообщите нам." if tone == "soft" else "Просим сообщить дату оплаты и подтвердить её ответным письмом. Если по поставке есть разногласия, сообщите детали для сверки.",
        "closing": "С уважением,",
    }


def validate_fragments(value):
    if not isinstance(value, dict) or set(value) != {"greeting", "request", "closing"}:
        raise ValueError("Invalid fragment structure")
    for key, text in value.items():
        maximum = 240 if key == "request" else 80
        if not isinstance(text, str) or not 2 <= len(text) <= maximum:
            raise ValueError("Invalid fragment length")
        if not CHARACTERS.fullmatch(text) or FORBIDDEN.search(text):
            raise ValueError("Unsafe generated wording")
        if any(word.casefold() not in VOCABULARY for word in re.findall(r"[А-Яа-яЁё]+", text)):
            raise ValueError("Generated wording exceeds the permitted vocabulary")
    return {key: text.strip() for key, text in value.items()}


def phrases(tone):
    """Return (safe fragments, source). Input is a two-value tone enum only."""
    if tone not in ("soft", "firm") or not configured():
        return fallback(tone), "template"
    key = (tone, hashlib.sha256(os.environ["YANDEX_API_KEY"].encode()).hexdigest(), os.environ["YANDEX_MODEL"])
    # The request depends only on tone. Reuse it across tenants without customer
    # data; serialize misses to avoid paid-call amplification from public signup.
    with _cache_lock:
        cached = _cache.get(key)
        if cached and cached[0] > time.monotonic():
            return dict(cached[1]), cached[2]
        result, source = _generate(tone)
        if len(_cache) > 8:
            _cache.clear()
        _cache[key] = (time.monotonic() + (300 if source == "yandex" else 30), dict(result), source)
        return result, source


def _generate(tone):
    fragments, source, _, _ = _generate_result(tone)
    return fragments, source


def _generate_result(tone):
    # A short, generic wording adapter is deliberately a closed task. Constrain
    # generation with a schema instead of repeatedly extending a word allowlist
    # for unconstrained prose. Financial facts remain entirely outside the call.
    requests = [fallback(tone)["request"]]
    requests += (["Просим уточнить планируемую дату оплаты. Если нужны документы для сверки, сообщите нам.",
                  "Подскажите, пожалуйста, когда планируется оплата? Готовы подготовить документы для сверки."]
                 if tone == "soft" else
                 ["Просим направить информацию о планируемой дате оплаты и подтвердить её ответным письмом.",
                  "Ожидаем вашего ответа о планируемой дате оплаты. Если по поставке есть разногласия, сообщите детали."])
    payload = {
        "modelUri": os.environ["YANDEX_MODEL"],
        "completionOptions": {"stream": False, "temperature": 0.15, "maxTokens": "220"},
        "jsonSchema": {"schema": {
            "type": "object", "additionalProperties": False,
            "required": ["greeting", "request", "closing"],
            "properties": {
                "greeting": {"type": "string", "enum": ["Здравствуйте!", "Добрый день!"]},
                "request": {"type": "string", "enum": requests},
                "closing": {"type": "string", "enum": ["С уважением,", "Спасибо за сотрудничество."]},
            },
        }},
        "messages": [
            {"role": "system", "text": "Выбери сочетающиеся нейтральные фразы делового письма на русском из вариантов JSON-схемы. Верни только JSON с greeting, request, closing. Не добавляй и не изменяй факты, имена, суммы, сроки, реквизиты или правовые утверждения."},
            {"role": "user", "text": "Тон: " + tone + ". Сформулируй приветствие, просьбу сообщить дату оплаты и вежливое завершение. Только JSON."},
        ],
    }
    try:
        response = httpx.post(ENDPOINT, json=payload,
                              headers={"Authorization": "Api-Key " + os.environ["YANDEX_API_KEY"], "x-data-logging-enabled": "false"},
                              timeout=7.0, follow_redirects=False, trust_env=False)
        response.raise_for_status()
        if len(response.content) > 32000:
            raise ValueError("Oversized provider response")
        result = response.json()
        # Both the established result envelope and current documented direct body.
        text = result.get("result", result)["alternatives"][0]["message"]["text"]
        parsed = json.loads(text)
        try:
            fragments = validate_fragments(parsed)
        except ValueError:
            return fallback(tone), "template", "output_rejected", response.status_code
        return fragments, "yandex", "ok", response.status_code
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        reason = {401: "authentication", 403: "permission", 429: "rate_limit"}.get(status)
        return fallback(tone), "template", reason or ("provider_unavailable" if status >= 500 else "model_or_request"), status
    except httpx.TimeoutException:
        return fallback(tone), "template", "timeout", None
    except httpx.HTTPError:
        return fallback(tone), "template", "network", None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return fallback(tone), "template", "invalid_response", None
