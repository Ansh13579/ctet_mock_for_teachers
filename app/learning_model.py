"""Provider selection for local lessons, sharing the existing AWS budget ledger."""
import json
import math
import os
import uuid

from botocore.exceptions import (BotoCoreError, ClientError, NoCredentialsError,
                                 PartialCredentialsError, ProfileNotFound,
                                 ReadTimeoutError, ConnectTimeoutError)
from . import bedrock, config, generation, hf_learning

LearningModelError = hf_learning.LearningModelError


def provider():
    value = (os.getenv('CTET_LEARNING_PROVIDER') or os.getenv('CTET_MODEL_PROVIDER', 'bedrock')).strip().lower()
    if value not in ('bedrock', 'huggingface'):
        raise LearningModelError('CTET_LEARNING_PROVIDER must be bedrock or huggingface.', 503)
    return value


def _number(name, default, low, high, integer=False):
    try:
        value = int(os.getenv(name, str(default))) if integer else float(os.getenv(name, str(default)))
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError
        return value
    except ValueError:
        raise LearningModelError(f'{name} must be between {low} and {high}.', 503) from None


def _bedrock_settings():
    settings = config.model_settings()
    if settings['model'] not in bedrock.NOVA_MODELS:
        raise LearningModelError('Bedrock topic learning supports Nova Lite, Micro and Pro v1 with approved cost estimates.', 503)
    return {'configured': True, 'provider': 'bedrock', 'model': settings['model'], 'region': settings['region'],
            'temperature': _number('CTET_LEARNING_TEMPERATURE', .25, 0, 1),
            'max_tokens': _number('CTET_LEARNING_MAX_TOKENS', 2400, 128, 4000, True),
            'timeout': _number('CTET_LEARNING_TIMEOUT_SECONDS', 90, 5, 120),
            'max_retries': 0, 'error': ''}


def settings_public():
    try:
        if provider() == 'huggingface':
            return {**hf_learning.settings_public(), 'backend': 'huggingface'}
        return {**_bedrock_settings(), 'backend': 'bedrock'}
    except LearningModelError as exc:
        return {'configured': False, 'error': str(exc)}


def cache_identity():
    public = settings_public()
    result = {k: public.get(k) for k in ('backend', 'model', 'provider', 'region', 'temperature', 'max_tokens')}
    if public.get('backend') == 'huggingface':
        import hashlib
        result['endpoint_hash'] = hashlib.sha256(os.getenv('HF_ENDPOINT_URL', '').encode()).hexdigest()
    return result


def check_available():
    """Metadata-only check: no generation or inference reservation."""
    if provider() == 'huggingface':
        return hf_learning.validate_available()
    settings = _bedrock_settings()
    import boto3
    from botocore.config import Config
    try:
        client = boto3.client('bedrock', region_name=settings['region'],
                              config=Config(connect_timeout=5, read_timeout=20,
                                            retries={'total_max_attempts': 1}))
        try:
            if settings['model'].startswith('us.'):
                client.get_inference_profile(inferenceProfileIdentifier=settings['model'])
            else:
                client.get_foundation_model(modelIdentifier=settings['model'])
        finally:
            client.close()
    except (BotoCoreError, ClientError) as exc:
        raise _aws_error(exc) from None
    return {'provider': 'bedrock', 'model': settings['model'], 'region': settings['region'],
            'checked': True, 'message': 'Model metadata is accessible. Invocation permissions and credits are checked when generating a lesson.'}


def _aws_error(exc):
    if isinstance(exc, (NoCredentialsError, PartialCredentialsError, ProfileNotFound)):
        return LearningModelError('AWS credentials are missing. Run aws login --profile ctet and set AWS_PROFILE=ctet in the local .env file.', 503)
    if isinstance(exc, (ReadTimeoutError, ConnectTimeoutError)):
        return LearningModelError('Amazon Bedrock timed out. Please try again later.', 504)
    code = getattr(exc, 'response', {}).get('Error', {}).get('Code', '')
    if code in ('ExpiredTokenException', 'ExpiredToken', 'InvalidClientTokenId', 'UnrecognizedClientException'):
        return LearningModelError('Your AWS session has expired or is invalid. Run aws login --profile ctet, then retry.', 503)
    if code == 'AccessDeniedException':
        return LearningModelError('Amazon Bedrock denied access. Check the AWS profile, model access and bedrock:InvokeModel permissions.', 503)
    if code in ('ThrottlingException', 'ServiceQuotaExceededException', 'LimitExceededException'):
        return LearningModelError('Amazon Bedrock request quota has been reached. Please try again later.', 429)
    if code in ('ValidationException', 'ResourceNotFoundException'):
        return LearningModelError('The selected Bedrock model or inference profile is unavailable for this request. Check the model ID and AWS region.', 503)
    if type(exc).__name__ == 'MissingDependencyException':
        return LearningModelError('AWS browser-login support is missing. Install boto3[crt] in the application virtual environment.', 503)
    return LearningModelError('Amazon Bedrock is temporarily unavailable. Check AWS service access and retry later.', 503)


def generate(messages, max_tokens=None):
    if provider() == 'huggingface':
        return hf_learning.generate(messages, max_tokens=max_tokens)
    settings = _bedrock_settings()
    if (not isinstance(messages, list) or not 1 <= len(messages) <= 12 or
            any(not isinstance(m, dict) or set(m) != {'role', 'content'} or
                m['role'] not in ('system', 'user', 'assistant') or
                not isinstance(m['content'], str) or not m['content'].strip() for m in messages)):
        raise LearningModelError('Invalid learning prompt.', 422)
    if max_tokens is not None and (type(max_tokens) is not int or not 32 <= max_tokens <= settings['max_tokens']):
        raise LearningModelError('Invalid learning token limit.', 422)
    tokens = max_tokens or settings['max_tokens']
    body = {'system': [{'text': m['content']} for m in messages if m['role'] == 'system'],
            'messages': [{'role': m['role'], 'content': [{'text': m['content']}]} for m in messages if m['role'] != 'system']}
    if not body['messages']:
        raise LearningModelError('A learning prompt must contain a user message.', 422)
    size = len(json.dumps(body, ensure_ascii=False).encode('utf-8'))
    if size > 64000:
        raise LearningModelError('The learning prompt is too large.', 422)
    try:
        input_rate, output_rate = bedrock.token_rates(settings['model'])
    except generation.GenerationLimitError as exc:
        raise LearningModelError(str(exc), 503) from None
    upper = ((size + 2048) * input_rate + tokens * output_rate) / 1_000_000
    runtime = None
    try:
        # Resolve credentials and SDK dependencies before reserving monthly funds.
        runtime = bedrock.runtime_client(settings['region'], settings['timeout'])
        call_id = 'learning-' + uuid.uuid4().hex
        reservation = generation.reserve_learning_call(call_id, upper)
        response = bedrock.converse(runtime, settings['model'], body, tokens, settings['temperature'])
    except generation.GenerationLimitError as exc:
        raise LearningModelError(str(exc), 429) from None
    except (BotoCoreError, ClientError) as exc:
        # Unknown/failed calls retain their conservative monetary reservation.
        raise _aws_error(exc) from None
    finally:
        if runtime is not None:
            runtime.close()
    usage = response.get('usage', {})
    inputs, outputs = usage.get('inputTokens'), usage.get('outputTokens')
    if type(inputs) is int and type(outputs) is int and inputs >= 0 and outputs >= 0:
        actual = (inputs * input_rate + outputs * output_rate) / 1_000_000
        generation.settle_job(call_id, reservation['budget_key'], actual)
    if response.get('stopReason') not in ('end_turn', 'stop_sequence'):
        raise LearningModelError('The Bedrock lesson was truncated or blocked. Increase CTET_LEARNING_MAX_TOKENS within its allowed range or retry with shorter context.', 502)
    text = ''.join(p.get('text', '') for p in response.get('output', {}).get('message', {}).get('content', []))
    if not text.strip() or len(text) > 32000:
        raise LearningModelError('Amazon Bedrock returned an invalid lesson. Please retry.', 502)
    return text.strip()
