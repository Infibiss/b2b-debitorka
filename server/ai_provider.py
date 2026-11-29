"""Model provider chosen by the deployment, never by a client request.

MANDATO_AI_PROVIDER:
  yandex — YandexGPT in Yandex Cloud (Russian cloud, data logging disabled);
  local  — an OpenAI-compatible endpoint inside the bank perimeter
           (vLLM, Ollama, Yandex AI Studio on-prem, GigaChat on-prem, T-lite and similar);
  off    — no model: incoming replies go to a person.

MANDATO_OFFLINE=true is the closed-perimeter profile: no call leaves for the
public internet (cloud model, DaData, CBR rates, Yandex OCR, Langfuse); internal
addresses such as a local model or the bank's 1C stay allowed. A failing local
model never falls back to the cloud: the message waits for a person.
"""
import ipaddress
import json
import os
import socket
import time
from urllib.parse import urlsplit

import httpx

from .agent_models import Extraction

PROVIDERS = ('yandex', 'local', 'off')


def offline():
    return os.getenv('MANDATO_OFFLINE', 'false').strip().lower() == 'true'


def provider():
    value = os.getenv('MANDATO_AI_PROVIDER', 'yandex').strip().lower()
    if value not in PROVIDERS:
        return 'off'
    if offline() and value == 'yandex':
        return 'off'
    return value


def public_address(host):
    """True when the host resolves to the public internet."""
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except OSError:
        return True
    return any(ipaddress.ip_address(address.split('%')[0]).is_global for address in addresses)


def local_settings():
    url = os.getenv('LOCAL_LLM_URL', '').strip()
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        return None
    model = os.getenv('LOCAL_LLM_MODEL', '').strip()
    if not model:
        return None
    try:
        timeout = min(max(float(os.getenv('LOCAL_LLM_TIMEOUT', '30')), 1.0), 120.0)
    except ValueError:
        timeout = 30.0
    return dict(url=url, host=parsed.hostname, model=model, key=os.getenv('LOCAL_LLM_API_KEY', ''), timeout=timeout)


def status():
    """What the deployment uses; no secrets."""
    kind = provider()
    local = local_settings()
    if kind == 'local':
        model, configured = (local or {}).get('model'), local is not None
    elif kind == 'yandex':
        model, configured = 'YandexGPT', bool(os.getenv('YANDEX_API_KEY'))
    else:
        model, configured = None, False
    return {'provider': kind, 'offline': offline(), 'model': model, 'configured': configured}


def _empty(error, model, prompt_version):
    return {'payload': None, 'error': error, 'usage': {}, 'latency_ms': 0, 'model': model,
            'prompt_version': prompt_version, 'trace_id': None, 'estimated_cost_rub': None}


def extract_local(text, received_at, proposal_id, *, observer=None):
    """Same contract as the cloud extractor: a validated Extraction or an error code."""
    from .agent_graph import PROMPT_VERSION, SLOTS, extraction_messages
    from .agent_observability import AgentObservability
    settings = local_settings()
    if not settings:
        return _empty('provider_unconfigured', '', PROMPT_VERSION)
    if offline() and public_address(settings['host']):
        # The closed profile keeps client text inside the perimeter.
        return _empty('provider_outside_perimeter', settings['model'], PROMPT_VERSION)
    if not SLOTS.acquire(blocking=False):
        return _empty('provider_busy', settings['model'], PROMPT_VERSION)
    started, usage, payload, error = time.monotonic(), {}, None, None
    system, user = extraction_messages(text, received_at)
    request = {'model': settings['model'], 'temperature': 0, 'max_tokens': 900,
               'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
               'response_format': {'type': 'json_schema', 'json_schema': {'name': 'extraction', 'schema': Extraction.model_json_schema()}}}
    headers = {'Authorization': 'Bearer ' + settings['key']} if settings['key'] else {}
    observer = observer or AgentObservability()
    try:
        with observer.observe('extract', proposal_id, model='local:' + settings['model']) as observation:
            try:
                response = httpx.post(settings['url'], json=request, headers=headers, timeout=settings['timeout'],
                                      follow_redirects=False, trust_env=False)
                response.raise_for_status()
                if len(response.content) > 64000:
                    raise ValueError('oversized')
                body = response.json()
                payload = json.loads(body['choices'][0]['message']['content'])
                Extraction.model_validate(payload)
                for name, source in (('input', 'prompt_tokens'), ('output', 'completion_tokens')):
                    value = (body.get('usage') or {}).get(source)
                    if isinstance(value, int) and 0 <= value <= 1_000_000:
                        usage[name] = value
            except httpx.TimeoutException:
                error = 'provider_timeout'
            except httpx.HTTPStatusError as exc:
                error = {401: 'provider_authentication', 403: 'provider_permission', 429: 'provider_rate_limit'}.get(exc.response.status_code, 'provider_http_error')
            except httpx.HTTPError:
                error = 'provider_network'
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                error = 'provider_invalid_response'
            if error:
                payload = None
            elapsed = int((time.monotonic() - started) * 1000)
            observation.finish(status=error or 'ok', usage=usage, latency_ms=elapsed, estimated_cost_rub=None)
            return {'payload': payload, 'error': error, 'usage': usage, 'latency_ms': elapsed, 'estimated_cost_rub': None,
                    'model': 'local:' + settings['model'], 'prompt_version': PROMPT_VERSION, 'trace_id': observation.trace_id}
    finally:
        SLOTS.release()


def extract_message(text, received_at, proposal_id, *, observer=None):
    """The one entry point for reading a debtor's reply with a model."""
    from .agent_graph import PROMPT_VERSION, extract_yandex
    kind = provider()
    if kind == 'yandex':
        return extract_yandex(text, received_at, proposal_id, observer=observer)
    if kind == 'local':
        return extract_local(text, received_at, proposal_id, observer=observer)
    return _empty('provider_disabled' if offline() or os.getenv('MANDATO_AI_PROVIDER') == 'off' else 'provider_unconfigured', '', PROMPT_VERSION)
