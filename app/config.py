from pathlib import Path
import os
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
# A deployed function uses its IAM role and environment, never a packaged .env.
if not os.getenv('AWS_LAMBDA_FUNCTION_NAME'):
    load_dotenv(ROOT / '.env')
DATA = Path(os.getenv('CTET_DATA_DIR', '/tmp/ctet' if os.getenv('AWS_LAMBDA_FUNCTION_NAME') else str(ROOT / 'data'))).resolve()
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'ctet.sqlite3'


def model_settings():
    provider = os.getenv('CTET_MODEL_PROVIDER', 'bedrock').strip().lower()
    region = os.getenv('CTET_BEDROCK_REGION') or os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'us-east-1'
    enabled = generation_enabled() and provider == 'bedrock'
    return {
        'provider': 'bedrock', 'model': os.getenv('CTET_BEDROCK_MODEL_ID', 'us.amazon.nova-lite-v1:0'),
        'region': region, 'configured': enabled,
        'missing': [] if enabled else ['CTET_MODEL_PROVIDER=bedrock' if provider != 'bedrock' else 'CTET_ENABLE_GENERATION=true'],
        'message': 'Amazon Bedrock uses the AWS credential chain locally and an IAM role on Lambda. Model access is checked when generating a test.' if enabled else 'Live generation is disabled to protect your credits. Saved tests and starter tests remain available.',
    }


def is_cloud():
    return os.getenv('CTET_DEPLOYMENT', '').lower() == 'aws' or bool(os.getenv('AWS_LAMBDA_FUNCTION_NAME'))


def generation_enabled():
    return os.getenv('CTET_ENABLE_GENERATION', 'false').lower() in ('1', 'true', 'yes')


def setting_int(name, default, minimum=0, maximum=1000000):
    value = int(os.getenv(name, str(default)))
    if not minimum <= value <= maximum:
        raise ValueError(f'{name} is outside the supported range.')
    return value


def allowed_hosts():
    return [v.strip() for v in os.getenv('CTET_ALLOWED_HOSTS', 'localhost,127.0.0.1,[::1],testserver').split(',') if v.strip()]
