"""Cognito sessions. Only validated access tokens in HttpOnly cookies identify users."""
from functools import lru_cache
import os

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field

from .config import is_cloud

COOKIE = 'ctet_session'
REFRESH_COOKIE = 'ctet_refresh'


class Credentials(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
    password: str = Field(min_length=12, max_length=128)


class Confirmation(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
    code: str = Field(min_length=6, max_length=6, pattern=r'^\d{6}$')


class EmailRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$')


class PasswordReset(Confirmation):
    password: str = Field(min_length=12, max_length=128)


def required():
    return is_cloud() or bool(os.getenv('CTET_COGNITO_USER_POOL_ID'))


def settings():
    pool, client = os.getenv('CTET_COGNITO_USER_POOL_ID'), os.getenv('CTET_COGNITO_CLIENT_ID')
    if not pool or not client:
        raise HTTPException(503, 'Student sign-in is not configured.')
    region = pool.split('_', 1)[0]
    return pool, client, region


@lru_cache(maxsize=4)
def jwks(issuer):
    from jwt import PyJWKClient
    return PyJWKClient(issuer + '/.well-known/jwks.json', cache_keys=True, timeout=5)


def decode_token(token):
    import jwt
    pool, client, region = settings()
    issuer = f'https://cognito-idp.{region}.amazonaws.com/{pool}'
    try:
        key = jwks(issuer).get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=['RS256'], issuer=issuer,
                            options={'verify_aud': False, 'require': ['exp', 'iat', 'sub', 'token_use', 'client_id']})
        if claims['token_use'] != 'access' or claims['client_id'] != client:
            raise ValueError('Wrong token audience or type')
        return {'id': claims['sub'], 'email': claims.get('username', '')}
    except Exception:
        raise HTTPException(401, 'Please sign in to continue.') from None


def _set_session(response, authentication):
    response.set_cookie(COOKIE, authentication['AccessToken'], httponly=True, secure=required(), samesite='lax',
                        max_age=min(int(authentication.get('ExpiresIn', 3600)), 3600), path='/')
    if authentication.get('RefreshToken'):
        response.set_cookie(REFRESH_COOKIE, authentication['RefreshToken'], httponly=True, secure=required(),
                            samesite='lax', max_age=7 * 86400, path='/api')


def current_user(request: Request, response: Response = None):
    if not required():
        return {'id': 'local', 'email': ''}
    token = request.cookies.get(COOKIE)
    if token:
        try:
            return decode_token(token)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
    # Full CTET papers last 150 minutes, beyond a Cognito access token's one
    # hour validity. Refresh in the backend; no credential reaches JavaScript.
    refresh = request.cookies.get(REFRESH_COOKIE)
    if refresh and response is not None:
        _, app_client, _ = settings()
        try:
            result = client().initiate_auth(ClientId=app_client, AuthFlow='REFRESH_TOKEN_AUTH',
                                           AuthParameters={'REFRESH_TOKEN': refresh})['AuthenticationResult']
            user = decode_token(result['AccessToken'])
            _set_session(response, result)
            return user
        except Exception:
            pass
    raise HTTPException(401, 'Please sign in to continue.')


def session(request: Request, response: Response = None):
    try:
        user = current_user(request, response)
        if is_cloud():
            from .repository import get_store
            profile = get_store().get('USER#' + user['id'], 'PROFILE')
            if profile:
                user['email'] = profile.get('email', '')
        return {'authenticated': True, 'auth_required': required(), 'user': user}
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        return {'authenticated': False, 'auth_required': True, 'user': None}


def client():
    import boto3
    _, _, region = settings()
    return boto3.client('cognito-idp', region_name=region)


def auth_error(exc):
    code = getattr(exc, 'response', {}).get('Error', {}).get('Code', '')
    messages = {
        'UserNotConfirmedException': 'Confirm your email address before signing in.',
        'CodeMismatchException': 'The confirmation code is incorrect.',
        'ExpiredCodeException': 'The confirmation code has expired. Request a new code.',
        'InvalidPasswordException': 'Use at least 12 characters with uppercase, lowercase, a number and a symbol.',
        'TooManyRequestsException': 'Too many sign-in requests. Please try again later.',
        'LimitExceededException': 'Too many requests. Please try again later.',
    }
    raise HTTPException(429 if code in ('TooManyRequestsException', 'LimitExceededException') else 400,
                        messages.get(code, 'The request could not be completed. Check your details or try again later.')) from None


def signup(payload: Credentials):
    _, app_client, _ = settings()
    try:
        client().sign_up(ClientId=app_client, Username=payload.email.lower(), Password=payload.password,
                         UserAttributes=[{'Name': 'email', 'Value': payload.email.lower()}])
    except Exception as exc:
        auth_error(exc)
    return {'message': 'Check your email for a confirmation code.', 'confirmation_required': True}


def confirm(payload: Confirmation):
    _, app_client, _ = settings()
    try:
        client().confirm_sign_up(ClientId=app_client, Username=payload.email.lower(), ConfirmationCode=payload.code)
    except Exception as exc:
        auth_error(exc)
    return {'message': 'Email confirmed. You can now sign in.'}


def login(payload: Credentials, response: Response):
    _, app_client, _ = settings()
    try:
        result = client().initiate_auth(ClientId=app_client, AuthFlow='USER_PASSWORD_AUTH',
                                       AuthParameters={'USERNAME': payload.email.lower(), 'PASSWORD': payload.password})
        authentication = result.get('AuthenticationResult')
        if not authentication:
            raise ValueError('Additional challenge required')
        token = authentication['AccessToken']
    except Exception as exc:
        auth_error(exc)
    user = decode_token(token)
    if is_cloud():
        from .repository import get_store
        get_store().put('USER#' + user['id'], 'PROFILE', {'email': payload.email.lower()})
    _set_session(response, authentication)
    return {'user': {**user, 'email': payload.email.lower()}}


def logout(response: Response, request: Request = None):
    if request is not None and request.cookies.get(REFRESH_COOKIE):
        try:
            _, app_client, _ = settings()
            client().revoke_token(ClientId=app_client, Token=request.cookies[REFRESH_COOKIE])
        except Exception:
            pass
    response.delete_cookie(COOKIE, path='/', secure=required(), httponly=True, samesite='lax')
    response.delete_cookie(REFRESH_COOKIE, path='/api', secure=required(), httponly=True, samesite='lax')
    return {'message': 'Signed out.'}


def resend(payload: EmailRequest):
    _, app_client, _ = settings()
    try:
        client().resend_confirmation_code(ClientId=app_client, Username=payload.email.lower())
    except Exception as exc:
        code = getattr(exc, 'response', {}).get('Error', {}).get('Code', '')
        if code not in ('UserNotFoundException', 'InvalidParameterException'):
            auth_error(exc)
    return {'message': 'If your account needs confirmation, a new code has been sent.'}


def forgot(payload: EmailRequest):
    _, app_client, _ = settings()
    try:
        client().forgot_password(ClientId=app_client, Username=payload.email.lower())
    except Exception as exc:
        code = getattr(exc, 'response', {}).get('Error', {}).get('Code', '')
        if code not in ('UserNotFoundException', 'InvalidParameterException'):
            auth_error(exc)
    return {'message': 'If your account can be recovered, a reset code has been sent to your email.'}


def reset(payload: PasswordReset):
    _, app_client, _ = settings()
    try:
        client().confirm_forgot_password(ClientId=app_client, Username=payload.email.lower(),
                     ConfirmationCode=payload.code, Password=payload.password)
    except Exception as exc:
        auth_error(exc)
    return {'message': 'Password updated. You can now sign in.'}
