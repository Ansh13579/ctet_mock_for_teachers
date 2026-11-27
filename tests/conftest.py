import pytest

from app import config
from app.storage import initialize


@pytest.fixture(autouse=True)
def isolated_runtime(monkeypatch):
    # Tests never inherit deployment flags, credentials or opt-in paid calls
    # from the user's local environment. AWS adapter tests set their own mocks.
    for name in ('AWS_LAMBDA_FUNCTION_NAME', 'CTET_DEPLOYMENT', 'CTET_ASSETS_BUCKET',
                 'AWS_PROFILE', 'AWS_DEFAULT_PROFILE',
                 'CTET_COGNITO_USER_POOL_ID', 'CTET_COGNITO_CLIENT_ID', 'CTET_LIBRARY_SHA256',
                 'CTET_GENERATION_QUEUE_URL'):
        monkeypatch.delenv(name, raising=False)
    import boto3
    monkeypatch.setattr(boto3, 'DEFAULT_SESSION', None)
    monkeypatch.setenv('CTET_STORAGE', 'local')
    monkeypatch.setenv('CTET_MODEL_PROVIDER', 'bedrock')
    monkeypatch.setenv('CTET_ENABLE_GENERATION', 'false')
    monkeypatch.setenv('CTET_AUTO_EMBED', 'false')
    monkeypatch.setenv('CTET_ENABLE_LEARNING', 'false')
    monkeypatch.setenv('CTET_LEARNING_PROVIDER', 'huggingface')


@pytest.fixture
def database(tmp_path, monkeypatch):
    """Each test owns a database; the real PDF index and attempts stay untouched."""
    monkeypatch.setattr(config, 'DB', tmp_path / 'ctet.sqlite3')
    initialize()
    return config.DB


@pytest.fixture
def hf_environment(monkeypatch):
    for name in ('HF_TOKEN', 'HUGGINGFACEHUB_API_TOKEN', 'HF_ENDPOINT_URL', 'LLM_MODEL', 'LLM_PROVIDER'):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch
