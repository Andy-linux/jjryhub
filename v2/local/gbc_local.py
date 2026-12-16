"""Generic single-image KohakuGBC profile, not a user-tuned recipe.

KohakuBlueleaf/KohakuGBC 3202d9b95c21760c338ef5278faa1eb8ecb93ae1 [torch].
Use the isolated .runtime/gbc/venv with the two safetensors snapshots below
under .runtime/gbc/models/, and a separately managed llama.cpp vision server.
Set JJRY_GBC_KEY in the adapter and Hub, JJRY_GBC_PROFILE=kohaku-lfm3-owlv2-mini-v1
and Hub JJRY_GBC_URL=http://127.0.0.1:8791/gbc. From the project directory:
.runtime/gbc/venv/Scripts/python.exe -IB gbc_adapter.py --recipe gbc_local.py
"""
from pathlib import Path
from kohakugbc.engines.registry import entry as _entry
from kohakugbc.engines.torch.entries import detector as _detector, embedder as _embedder

# PyPI Togeari 0.3.0 lacks the subprocess CLI used by this upstream revision.
# Use the same upstream factories locally; no engine host or CUDA is needed.
_entry('detect', 'local_cpu')(_detector)
_entry('embed', 'local_cpu')(_embedder)

import os
_models = Path(os.environ['JJRY_ENGINE_HOME']) / 'gbc' / 'models'
engines = {
    'vlm': {
        'entry': 'api', 'protocol': 'openai', 'flavour': 'llama.cpp',
        'model': 'LiquidAI/LFM3-VL-2B', 'structured': 'grammar',
        'endpoints': [{'base_url': 'http://127.0.0.1:8792/v1', 'max_inflight': 1}],
        'connect_timeout_s': 3, 'timeout_s': 45,
        'sampling': {'temperature': 0.0},
    },
    'detect': {
        # google/owlv2-base-patch16-ensemble @ cfd3195ba4ea9592eec887ded089f4c08eff231d
        'entry': 'local_cpu', 'devices': ['cpu'], 'dtype': 'float32', 'max_batch': 1,
        'model': str(_models / 'owlv2-base-patch16-ensemble'),
    },
    'embed': {
        # sentence-transformers/all-MiniLM-L6-v2 @ 1110a243fdf4706b3f48f1d95db1a4f5529b4d41
        'entry': 'local_cpu', 'devices': ['cpu'], 'dtype': 'float32', 'impl': 'st',
        'model': str(_models / 'all-MiniLM-L6-v2'),
    },
}
machine = {'program': 'gbc', 'max_jobs': 1}
controls = {
    'root': 'query', 'min_nodes': 2, 'max_nodes': 7, 'max_rounds': 2,
    'max_depth': 2, 'max_top_level': 5, 'max_features_per_entity': 2,
    'entity_batch': 1, 'leaf_caption': 'query', 'relational': 'both', 'relate': 'end',
}
