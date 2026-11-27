"""Bounded, server-side Hugging Face chat calls for topic learning.

Provider support is checked against the Hub's live conversational mappings.
No token discovery, local model download, paid call, or network check happens
when this module is imported or its public configuration is read.
"""
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import re
import time
from threading import Lock
from urllib.parse import urlsplit

import httpx
from huggingface_hub import HfApi, InferenceClient


DEFAULT_MODEL = 'meta-llama/Llama-3.1-8B-Instruct'
DEFAULT_PROVIDER = 'novita'
_availability = {}
_availability_lock = Lock()
_CACHE_SECONDS = 600


class LearningModelError(ValueError):
    def __init__(self, message, status_code=503):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    model: str
    provider: str
    endpoint: str = field(repr=False)
    temperature: float
    max_tokens: int
    timeout: float
    max_retries: int


def _number(name, default, minimum, maximum, integer=False):
    try:
        value = int(os.getenv(name, str(default))) if integer else float(os.getenv(name, str(default)))
        if not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError()
        return value
    except (ValueError, OverflowError):
        raise LearningModelError(f'{name} is outside the supported range.', 422) from None


def _endpoint(value):
    if not value:
        return ''
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ''
        valid = (parsed.scheme == 'https' and host.endswith('.endpoints.huggingface.cloud')
                 and host != '.endpoints.huggingface.cloud' and parsed.port in (None, 443)
                 and not parsed.username and not parsed.password and not parsed.query
                 and not parsed.fragment and not re.search(r'[\s\\]', value)
                 and parsed.path.rstrip('/') in ('', '/v1'))
    except ValueError:
        valid = False
    if not valid:
        raise LearningModelError('HF_ENDPOINT_URL must be an HTTPS Hugging Face Inference Endpoint URL.', 422)
    return value.rstrip('/')


def settings():
    token = os.getenv('HF_TOKEN', '').strip()
    model = os.getenv('LLM_MODEL', DEFAULT_MODEL).strip()
    provider = os.getenv('HF_PROVIDER', DEFAULT_PROVIDER).strip() or DEFAULT_PROVIDER
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', model):
        raise LearningModelError('LLM_MODEL must be a Hugging Face model identifier.', 422)
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,39}', provider):
        raise LearningModelError('HF_PROVIDER must be a supported provider name or auto.', 422)
    endpoint = _endpoint(os.getenv('HF_ENDPOINT_URL', '').strip())
    return Settings(token=token, model=model, provider=provider, endpoint=endpoint,
                    temperature=_number('LLM_TEMPERATURE', .3, 0, 1),
                    max_tokens=_number('LLM_MAX_TOKENS', 1200, 128, 2400, True),
                    timeout=_number('HF_TIMEOUT_SECONDS', 45, 5, 90),
                    max_retries=_number('HF_MAX_RETRIES', 1, 0, 2, True))


def settings_public():
    try:
        config = settings()
    except LearningModelError as exc:
        return {'configured': False, 'error': str(exc), 'provider': 'huggingface'}
    error = '' if config.token else 'Set HF_TOKEN in the local .env file to enable topic explanations.'
    return {'configured': bool(config.token), 'model': config.model, 'provider': config.provider,
            'endpoint_configured': bool(config.endpoint), 'temperature': config.temperature,
            'max_tokens': config.max_tokens, 'timeout': config.timeout,
            'max_retries': config.max_retries, 'error': error}


def _error(exc):
    # Never include exception text, request bodies/headers, token, or endpoint.
    status = getattr(getattr(exc, 'response', None), 'status_code', None)
    if status == 403:
        # HF can return a billing-limit denial as 403, even with valid token
        # permissions. Inspect structured text only to select a fixed message.
        message = ''
        try:
            body = exc.response.json()
            error = body.get('error', '') if isinstance(body, dict) else ''
            message = error.get('message', '') if isinstance(error, dict) else error
        except (ValueError, AttributeError):
            pass
        if isinstance(message, str) and 'monthly spending limit' in message[:8000].lower():
            return LearningModelError('Hugging Face monthly inference spending limit has been reached. Check your Hugging Face billing and spending limit settings.', 503)
    if status in (401, 403):
        return LearningModelError('Hugging Face access was denied. Check HF_TOKEN permissions and model access.', 503)
    if status == 402:
        return LearningModelError('Hugging Face inference credits are exhausted. Check your Hugging Face billing allowance.', 503)
    if status == 429:
        return LearningModelError('Hugging Face is rate limited. Please try again later.', 429)
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)) or status in (408, 504):
        return LearningModelError('The learning model timed out. Please try again later.', 504)
    if status in (400, 404, 410, 422) or isinstance(exc, (ValueError, StopIteration, NotImplementedError)):
        return LearningModelError('The configured model or provider does not support this chat request. Check LLM_MODEL and HF_PROVIDER.', 503)
    return LearningModelError('The learning model is temporarily unavailable. Please try again later.', 503)


def _transient(exc):
    status = getattr(getattr(exc, 'response', None), 'status_code', None)
    return (isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.TransportError))
            or status in (408, 429, 500, 502, 503, 504))


def _retry(operation, config):
    for attempt in range(config.max_retries + 1):
        try:
            return operation()
        except LearningModelError:
            raise
        except Exception as exc:
            if attempt == config.max_retries or not _transient(exc):
                raise _error(exc) from None
            # Bounded exponential backoff. No unbounded provider Retry-After.
            time.sleep(min(2 ** attempt, 4))


def _field(value, name):
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def _chat_providers(mapping):
    """Normalize legacy keyed mappings and current SDK provider records."""
    if mapping is None:
        return []
    if isinstance(mapping, dict):
        entries = mapping.items()
    elif isinstance(mapping, (list, tuple)):
        entries = ((_field(value, 'provider'), value) for value in mapping)
    else:
        raise LearningModelError('Hugging Face returned an unsupported provider metadata format. Please try again later.', 503)
    providers = []
    for name, value in entries:
        if (isinstance(name, str) and re.fullmatch(r'[a-z][a-z0-9-]{0,39}', name)
                and _field(value, 'status') == 'live'
                and _field(value, 'task') == 'conversational'
                and name not in providers):
            providers.append(name)
    return providers


def validate_available(config=None):
    """Check model/provider metadata only; never send a generation request.

    A dedicated endpoint's deployed task is administrator configured and cannot
    be inferred from public Hub mappings; its chat response is checked on use.
    """
    config = config or settings()
    if not config.token:
        raise LearningModelError('Set HF_TOKEN in the local .env file to enable topic explanations.', 503)
    if not re.fullmatch(r'hf_[A-Za-z0-9]{8,}', config.token):
        raise LearningModelError('HF_TOKEN is not a valid Hugging Face token format.', 503)
    if config.endpoint:
        return {'model': config.model, 'provider': 'dedicated-endpoint', 'checked': False,
                'message': 'Dedicated endpoint must support chat completions; checked when generating.'}
    key = (config.model, config.provider, hashlib.sha256(config.token.encode()).hexdigest())
    now = time.monotonic()
    with _availability_lock:
        previous = _availability.get(key)
        if previous and now - previous[0] < _CACHE_SECONDS:
            return dict(previous[1])
    def inspect_model():
        # Explicit endpoint avoids an HF_ENDPOINT environment override forwarding
        # an application token to a different server. No local token discovery.
        return HfApi(endpoint='https://huggingface.co', token=config.token).model_info(
            config.model, expand=['inferenceProviderMapping'], timeout=min(config.timeout, 15), token=config.token)
    info = _retry(inspect_model, config)
    providers = _chat_providers(_field(info, 'inference_provider_mapping'))
    if not providers or (config.provider != 'auto' and config.provider not in providers):
        raise LearningModelError('No live chat provider supports this model configuration. Choose a supported LLM_MODEL and HF_PROVIDER or configure a dedicated endpoint.', 503)
    result = {'model': config.model, 'provider': config.provider, 'available_providers': providers, 'checked': True}
    with _availability_lock:
        if len(_availability) >= 64:
            _availability.clear()
        _availability[key] = (time.monotonic(), result)
    return dict(result)


def generate(messages, max_tokens=None):
    config = settings()
    if (not isinstance(messages, list) or not 1 <= len(messages) <= 12 or
            any(not isinstance(m, dict) or set(m) != {'role', 'content'} or
                m['role'] not in ('system', 'user', 'assistant') or
                not isinstance(m['content'], str) or not m['content'].strip() for m in messages)):
        raise LearningModelError('Invalid learning prompt.', 422)
    if len(json.dumps(messages, ensure_ascii=False).encode('utf-8')) > 64000:
        raise LearningModelError('The learning prompt is too large.', 422)
    if max_tokens is not None and (type(max_tokens) is not int or not 32 <= max_tokens <= config.max_tokens):
        raise LearningModelError('Invalid learning token limit.', 422)
    validate_available(config)
    def call():
        client = InferenceClient(model=config.endpoint or config.model,
                                 provider=None if config.endpoint else config.provider,
                                 token=config.token, timeout=config.timeout)
        try:
            response = client.chat_completion(messages=messages, model=config.model,
                                              max_tokens=max_tokens or config.max_tokens,
                                              temperature=config.temperature, stream=False)
        finally:
            client.close()
        choices = _field(response, 'choices') or []
        if not choices:
            raise LearningModelError('The learning model returned no explanation. Please try again.', 502)
        choice = choices[0]
        if _field(choice, 'finish_reason') not in ('stop', 'eos_token', 'end_turn'):
            raise LearningModelError('The learning explanation was incomplete or blocked. Please retry with a supported model.', 502)
        text = _field(_field(choice, 'message'), 'content')
        if not isinstance(text, str) or not text.strip() or len(text) > 32000:
            raise LearningModelError('The learning model returned an invalid explanation. Please try again.', 502)
        return text.strip()
    return _retry(call, config)
