from types import SimpleNamespace
import time

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException, Request, Response
import jwt
import pytest

from app import auth


@pytest.fixture(autouse=True)
def isolated_auth_environment(monkeypatch):
    for name in ('CTET_DEPLOYMENT', 'AWS_LAMBDA_FUNCTION_NAME', 'CTET_COGNITO_USER_POOL_ID', 'CTET_COGNITO_CLIENT_ID'):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def signed_tokens(monkeypatch):
    pool, client, region = 'us-east-1_example', 'student-client', 'us-east-1'
    issuer = f'https://cognito-idp.{region}.amazonaws.com/{pool}'
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setenv('CTET_COGNITO_USER_POOL_ID', pool)
    monkeypatch.setenv('CTET_COGNITO_CLIENT_ID', client)
    class LocalJWKS:
        def get_signing_key_from_jwt(self, token):
            return SimpleNamespace(key=private_key.public_key())
    def jwks(url):
        assert url == issuer
        return LocalJWKS()
    monkeypatch.setattr(auth, 'jwks', jwks)
    def encode(**overrides):
        claims = {'iss': issuer, 'sub': 'student-a', 'client_id': client, 'token_use': 'access', 'iat': int(time.time()) - 1, 'exp': int(time.time()) + 3600, 'username': 'student@example.com'}
        claims.update(overrides)
        return jwt.encode(claims, private_key, algorithm='RS256', headers={'kid': 'local-test-key'})
    return encode


def request(cookie=None):
    headers = [(b'cookie', f'{auth.COOKIE}={cookie}'.encode())] if cookie else []
    return Request({'type': 'http', 'method': 'GET', 'path': '/', 'headers': headers})


def test_local_mode_needs_no_authentication():
    assert auth.required() is False
    assert auth.current_user(request()) == {'id': 'local', 'email': ''}
    assert auth.session(request()) == {'authenticated': True, 'auth_required': False, 'user': {'id': 'local', 'email': ''}}


def test_expired_access_token_refreshes_without_javascript_credentials(signed_tokens, monkeypatch):
    renewed = signed_tokens()
    class Cognito:
        def initiate_auth(self, **kwargs):
            assert kwargs['AuthFlow'] == 'REFRESH_TOKEN_AUTH'
            assert kwargs['AuthParameters'] == {'REFRESH_TOKEN': 'private-refresh'}
            return {'AuthenticationResult': {'AccessToken': renewed, 'ExpiresIn': 3600}}
    monkeypatch.setattr(auth, 'client', lambda: Cognito())
    req = Request({'type': 'http', 'method': 'GET', 'path': '/api/dashboard',
                   'headers': [(b'cookie', f'{auth.COOKIE}={signed_tokens(exp=1)}; {auth.REFRESH_COOKIE}=private-refresh'.encode())]})
    response = Response()
    assert auth.current_user(req, response)['id'] == 'student-a'
    cookie = response.headers['set-cookie']
    assert 'HttpOnly' in cookie and 'Secure' in cookie and 'SameSite=lax' in cookie
    assert 'private-refresh' not in str(auth.session(req, Response()))


def test_cloud_mode_requires_configuration_and_sign_in(monkeypatch):
    monkeypatch.setenv('CTET_DEPLOYMENT', 'aws')
    assert auth.required()
    assert auth.session(request()) == {'authenticated': False, 'auth_required': True, 'user': None}
    with pytest.raises(HTTPException) as error:
        auth.settings()
    assert error.value.status_code == 503
    assert 'not configured' in error.value.detail


def test_valid_access_token_identifies_only_signed_subject(signed_tokens):
    token = signed_tokens()
    assert auth.decode_token(token) == {'id': 'student-a', 'email': 'student@example.com'}
    assert auth.current_user(request(token))['id'] == 'student-a'
    assert auth.session(request(token))['authenticated']


@pytest.mark.parametrize('overrides', [
    {'client_id': 'another-client'}, {'token_use': 'id'},
    {'iss': 'https://attacker.invalid/us-east-1_example'},
    {'exp': 1}, {'iat': 4102444800}, {'sub': None},
])
def test_token_audience_type_issuer_expiry_and_subject_are_checked(signed_tokens, overrides):
    with pytest.raises(HTTPException) as error:
        auth.decode_token(signed_tokens(**overrides))
    assert error.value.status_code == 401
    assert error.value.detail == 'Please sign in to continue.'


def test_modified_signature_and_missing_required_claim_are_rejected(signed_tokens):
    good = signed_tokens()
    pieces = good.split('.')
    pieces[2] = ('A' if pieces[2][0] != 'A' else 'B') + pieces[2][1:]
    for token in ('.'.join(pieces), signed_tokens(exp=None), 'raw-secret-bad-token'):
        with pytest.raises(HTTPException) as error:
            auth.decode_token(token)
        assert error.value.status_code == 401
        assert token not in error.value.detail


def test_session_reports_invalid_cookie_without_leaking_token(signed_tokens):
    result = auth.session(request('secret-broken-cookie'))
    assert result == {'authenticated': False, 'auth_required': True, 'user': None}


def test_login_sets_secure_http_only_cookie_without_returning_tokens(signed_tokens, monkeypatch):
    token = signed_tokens()
    class Client:
        def initiate_auth(self, **kwargs):
            assert kwargs['ClientId'] == 'student-client'
            assert kwargs['AuthFlow'] == 'USER_PASSWORD_AUTH'
            assert kwargs['AuthParameters']['USERNAME'] == 'student@example.com'
            return {'AuthenticationResult': {'AccessToken': token, 'ExpiresIn': 86400}}
    monkeypatch.setattr(auth, 'client', lambda: Client())
    response = Response()
    body = auth.login(auth.Credentials(email='Student@Example.com', password='Example-Password12'), response)
    cookie = response.headers['set-cookie']
    assert 'HttpOnly' in cookie and 'Secure' in cookie and 'SameSite=lax' in cookie
    assert 'Max-Age=3600' in cookie
    assert body == {'user': {'id': 'student-a', 'email': 'student@example.com'}}
    assert token not in str(body)


def test_logout_clears_same_secure_cookie(signed_tokens):
    response = Response()
    assert auth.logout(response) == {'message': 'Signed out.'}
    cookie = response.headers['set-cookie']
    assert 'Max-Age=0' in cookie and 'HttpOnly' in cookie and 'Secure' in cookie and 'Path=/' in cookie


def test_upstream_auth_errors_are_sanitized(signed_tokens, monkeypatch):
    class Client:
        def initiate_auth(self, **kwargs):
            raise RuntimeError('SECRET_ACCESS_TOKEN=do-not-return-this')
    monkeypatch.setattr(auth, 'client', lambda: Client())
    with pytest.raises(HTTPException) as error:
        auth.login(auth.Credentials(email='student@example.com', password='Example-Password12'), Response())
    assert error.value.status_code == 400
    assert 'SECRET' not in error.value.detail
    assert 'do-not-return' not in error.value.detail


def test_auth_throttles_are_reported_as_429():
    error = RuntimeError('sensitive server response')
    error.response = {'Error': {'Code': 'TooManyRequestsException'}}
    with pytest.raises(HTTPException) as caught:
        auth.auth_error(error)
    assert caught.value.status_code == 429
    assert 'sensitive' not in caught.value.detail
