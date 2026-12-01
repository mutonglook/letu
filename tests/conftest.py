"""pytest 共享 fixture：旧套件用的 `tmp` 映射到 tmp_path 并预置样本图。"""
from __future__ import annotations

import pytest


@pytest.fixture
def tmp(tmp_path):
    from test_core import make_images
    make_images(tmp_path)
    return tmp_path


@pytest.fixture
def files(tmp):
    from test_core import make_images
    return make_images(tmp)
