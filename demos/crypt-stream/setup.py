"""Setuptools configuration with Android-aware runtime dependencies."""

import platform
import sys

from setuptools import setup


def _is_android() -> bool:
    """Detect Android even when older CPython versions report Linux."""

    return (
        sys.platform == "android"
        or callable(getattr(sys, "getandroidapilevel", None))
        or platform.system().lower() == "android"
    )


setup(
    install_requires=[] if _is_android() else ["PyNaCl>=1.5.0"],
)
