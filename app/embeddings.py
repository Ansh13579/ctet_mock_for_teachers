"""Small multilingual CPU encoder; no paid calls or implicit model downloads.

Uses the quantized ONNX export of multilingual MiniLM. SQLite stores float32
vectors alongside the existing retrieval database. Downloading is an explicit
offline administration step, never part of a student request.
"""
from functools import lru_cache
from pathlib import Path
import os
import math
import struct
from . import config

MODEL_ID = 'Xenova/paraphrase-multilingual-MiniLM-L12-v2'
DIMENSION = 384
VERSION = MODEL_ID + ':onnx-int8:mean:128:v1'


class EmbeddingUnavailable(ValueError):
    pass


def model_directory():
    return Path(os.getenv('CTET_EMBEDDING_DIR', str(config.DATA / 'embedding_model'))).resolve()


def download_model():
    from huggingface_hub import snapshot_download
    directory = model_directory()
    snapshot_download(MODEL_ID, local_dir=str(directory), allow_patterns=[
        'onnx/model_quantized.onnx', 'tokenizer.json', 'config.json', 'tokenizer_config.json',
        'special_tokens_map.json'], token=False)
    return directory


@lru_cache(maxsize=2)
def _encoder(directory):
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError:
        raise EmbeddingUnavailable('Install requirements-semantic.txt to enable local semantic retrieval.') from None
    directory = Path(directory)
    if not (directory / 'onnx/model_quantized.onnx').is_file() or not (directory / 'tokenizer.json').is_file():
        raise EmbeddingUnavailable('The multilingual embedding model is not installed. Run scripts/process_papers.py model-download.')
    tokenizer = Tokenizer.from_file(str(directory / 'tokenizer.json'))
    tokenizer.enable_truncation(max_length=128)
    pad_token = '<pad>' if tokenizer.token_to_id('<pad>') is not None else '[PAD]'
    pad_id = tokenizer.token_to_id(pad_token)
    if pad_id is None:
        raise EmbeddingUnavailable('Embedding tokenizer has no recognized padding token.')
    tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_token)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    session = ort.InferenceSession(str(directory / 'onnx/model_quantized.onnx'), sess_options=opts, providers=['CPUExecutionProvider'])
    return tokenizer, session


def encode(texts):
    if not texts:
        return []
    from .library_cloud import prepare_embeddings
    prepare_embeddings()
    import numpy as np
    tokenizer, session = _encoder(str(model_directory()))
    batches = tokenizer.encode_batch(texts)
    inputs = {'input_ids': np.array([b.ids for b in batches], dtype=np.int64),
              'attention_mask': np.array([b.attention_mask for b in batches], dtype=np.int64),
              'token_type_ids': np.array([b.type_ids for b in batches], dtype=np.int64)}
    tokens = session.run(None, {i.name: inputs[i.name] for i in session.get_inputs()})[0]
    if tokens.ndim == 3:
        mask = inputs['attention_mask'][..., None]
        vectors = (tokens * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1, None)
    else:
        vectors = tokens
    vectors = vectors / np.clip(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12, None)
    if vectors.shape[1] != DIMENSION or not np.isfinite(vectors).all():
        raise EmbeddingUnavailable('Unexpected embedding shape or non-finite vector.')
    return [v.tolist() for v in vectors]


def pack(vector):
    if len(vector) != DIMENSION or not all(math.isfinite(v) for v in vector):
        raise ValueError('Invalid embedding')
    return struct.pack('<' + 'f' * DIMENSION, *vector)


def unpack(blob):
    return struct.unpack('<' + 'f' * DIMENSION, blob)
