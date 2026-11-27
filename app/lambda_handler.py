"""API Gateway HTTP API -> FastAPI, with one-time prepared-library loading."""
from mangum import Mangum
from .main import app
from .library_cloud import prepare_library

_adapter = Mangum(app, lifespan='off')


def handler(event, context):
    path = event.get('rawPath', event.get('path', ''))
    if path.startswith(('/api/dashboard', '/api/library', '/api/sources', '/api/tests', '/api/mocks', '/api/dataset', '/api/reading/')):
        prepare_library()
    return _adapter(event, context)
