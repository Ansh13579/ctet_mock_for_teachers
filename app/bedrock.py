"""A metered Bedrock Converse runnable for the existing LangChain RAG chains."""
import json
import math
import os

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from .config import model_settings, setting_int
from .generation import GenerationLimitError, charge_call, record_usage

NOVA_PRO = 'amazon.nova-pro-v1:0'
NOVA_LITE = 'amazon.nova-lite-v1:0'
NOVA_MODELS = {NOVA_PRO} | {
    prefix + model for prefix in ('', 'us.')
    for model in (NOVA_LITE, 'amazon.nova-micro-v1:0')
}


def token_rates(model_id):
    if model_id not in NOVA_MODELS:
        raise GenerationLimitError('Use an approved Bedrock model: Nova Lite, Micro or Pro.')
    defaults = (1.0, 4.0) if model_id == NOVA_PRO else (0.10, 0.40)
    rates = []
    for name, default in zip(('CTET_INPUT_USD_PER_MILLION', 'CTET_OUTPUT_USD_PER_MILLION'), defaults):
        try:
            rate = float(os.getenv(name, str(default)))
            if not math.isfinite(rate) or not 0 < rate <= 1000:
                raise ValueError
        except ValueError:
            raise GenerationLimitError(f'{name} must be a positive number at most 1000.') from None
        # A Lite override must not cause the Pro deployment to undercount spend.
        rates.append(max(default, rate) if model_id == NOVA_PRO else rate)
    return tuple(rates)


def runtime_client(region, timeout=120):
    """Use the normal AWS profile/IAM chain with bounded SDK retries."""
    import boto3
    from botocore.config import Config
    return boto3.client('bedrock-runtime', region_name=region,
                        config=Config(connect_timeout=5, read_timeout=timeout,
                                      retries={'total_max_attempts': 1}))


def converse(runtime, model_id, body, max_tokens, temperature):
    return runtime.converse(modelId=model_id, **body,
                            inferenceConfig={'maxTokens': max_tokens, 'temperature': temperature})


def get_bedrock_model(owner=None, job_id=None, lease=None, client=None, *, mode='subject'):
    settings = model_settings()
    model_id = settings['model']
    if model_id == NOVA_PRO and mode != 'subject':
        model_id = NOVA_LITE  # Full papers need dozens of draft and review calls within the same job cap.
    input_rate, output_rate = token_rates(model_id)
    output_limit = setting_int('CTET_MAX_OUTPUT_TOKENS', 7000, 1024, 8192)
    prompt_limit = setting_int('CTET_MAX_PROMPT_BYTES', 64000, 4000, 100000)
    runtime = client or runtime_client(settings['region'])

    def invoke(prompt):
        messages, system = [], []
        for message in prompt.to_messages():
            if message.type == 'system':
                system.append({'text': message.content})
            else:
                messages.append({'role': 'assistant' if message.type == 'ai' else 'user', 'content': [{'text': message.content}]})
        body = {'messages': messages, 'system': system}
        size = len(json.dumps(body, ensure_ascii=False).encode('utf-8'))
        if size > prompt_limit:
            raise GenerationLimitError('The evidence prompt is too large for the configured AI allowance.')
        # UTF-8 bytes plus protocol margin provide a deliberately generous input
        # token estimate. Successful replies settle using Bedrock usage values.
        upper = ((size + 2048) * input_rate + output_limit * output_rate) / 1_000_000
        if not owner or not job_id or not lease:
            raise GenerationLimitError('Bedrock requests must run through a budgeted generation job.')
        charge_call(owner, job_id, lease, upper)
        response = converse(runtime, model_id, body, output_limit, 0.25)
        usage = response.get('usage', {})
        inputs, outputs = int(usage.get('inputTokens', size + 2048)), int(usage.get('outputTokens', output_limit))
        actual = (inputs * input_rate + outputs * output_rate) / 1_000_000
        record_usage(owner, job_id, upper, actual, inputs, outputs)
        if response.get('stopReason') not in ('end_turn', 'stop_sequence'):
            raise ValueError('Model response was truncated or blocked; no partial batch was accepted.')
        text = ''.join(part.get('text', '') for part in response.get('output', {}).get('message', {}).get('content', []))
        return AIMessage(content=text, usage_metadata={'input_tokens': inputs, 'output_tokens': outputs, 'total_tokens': inputs + outputs})

    return RunnableLambda(invoke)
