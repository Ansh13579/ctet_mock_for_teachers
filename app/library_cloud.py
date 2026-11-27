"""Download a prepared retrieval-only index once per Lambda environment."""
import hashlib
import os
from threading import Lock

from . import config

_lock = Lock()


def prepare_library():
    if not config.is_cloud():
        return
    with _lock:
        marker = config.DB.with_suffix('.ready')
        if marker.exists() and config.DB.exists():
            return
        import boto3
        bucket = os.getenv('CTET_ASSETS_BUCKET')
        if not bucket:
            raise ValueError('The study library bucket is not configured.')
        temporary = config.DB.with_suffix('.download')
        boto3.client('s3').download_file(bucket, os.getenv('CTET_LIBRARY_S3_KEY', 'library/index.sqlite3'), str(temporary))
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        expected = os.getenv('CTET_LIBRARY_SHA256')
        if expected and digest != expected:
            temporary.unlink(missing_ok=True)
            raise ValueError('The prepared study library checksum did not match.')
        temporary.replace(config.DB)
        marker.write_text(digest, encoding='ascii')


def prepare_embeddings():
    """Optional free CPU inference; model assets are private and fetched once."""
    if not config.is_cloud() or os.getenv('CTET_ENABLE_SEMANTIC','false')!='true':
        return
    from .embeddings import model_directory
    with _lock:
        directory = model_directory()
        marker = directory/'.ready'
        if marker.exists():
            return
        import boto3
        client = boto3.client('s3')
        for filename in ('tokenizer.json','onnx/model_quantized.onnx'):
            target = directory/filename
            target.parent.mkdir(parents=True,exist_ok=True)
            client.download_file(os.environ['CTET_ASSETS_BUCKET'],'embedding_model/'+filename,str(target))
        marker.write_text('ready',encoding='ascii')
