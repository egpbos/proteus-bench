"""The related-work skill scripts, which live outside the package, loaded fresh per test."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[2] / '.claude' / 'skills' / 'related-work-review' / 'scripts'


def _load(name):
    spec = importlib.util.spec_from_file_location(f'skill_{name}', SCRIPTS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def related():
    return _load('related')


@pytest.fixture
def people():
    return _load('people')
