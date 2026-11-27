"""Keep pytest artifacts separate between terminal and sandbox Windows users."""
import os
from pathlib import Path
import uuid

import pytest


WORKSPACE = Path(__file__).resolve().parent
RUN_DIRECTORY = (WORKSPACE / 'test-results' / 'pytest' / ('run-' + uuid.uuid4().hex)).resolve()
if not RUN_DIRECTORY.is_relative_to(WORKSPACE):
    raise pytest.UsageError('Pytest artifacts must stay inside this workspace.')


def pytest_addoption(parser):
    # A fresh default also avoids an old .pytest_cache with inaccessible ACLs.
    # Registering an ini default preserves explicit config/-o cache_dir values.
    parser.addini('cache_dir', 'Per-run pytest cache directory', type='string',
                  default=str(RUN_DIRECTORY / 'cache'))


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # Run before pytest creates TempPathFactory. Never reuse an existing
    # basetemp: pytest recursively deletes that directory when initializing it.
    if config.option.basetemp is None and not os.environ.get('PYTEST_DEBUG_TEMPROOT'):
        RUN_DIRECTORY.mkdir(parents=True, exist_ok=False)
        config.option.basetemp = str(RUN_DIRECTORY / 'tmp')
