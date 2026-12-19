"""Setuptools configuration with Android-aware runtime dependencies."""

import sys

from setuptools import setup


def _is_android() -> bool:
    """Detect Android even when older CPython versions report Linux."""

    return (
        sys.platform == "android"
        or callable(getattr(sys, "getandroidapilevel", None))
    )


setup(
    install_requires=[] if _is_android() else ["PyNaCl>=1.5.0"],
)
