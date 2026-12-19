"""Setuptools configuration with Android-specific wheel metadata."""

import platform
import sys


def _is_android() -> bool:
    """Detect Android even when older CPython versions report Linux."""

    return (
        sys.platform == "android"
        or callable(getattr(sys, "getandroidapilevel", None))
        or platform.system().lower() == "android"
    )


cmdclass = {}
install_requires = ["PyNaCl>=1.5.0"]

if _is_android():
    from wheel.bdist_wheel import bdist_wheel

    class AndroidBdistWheel(bdist_wheel):
        """Build a platform-specific, Python-ABI-independent Android wheel."""

        def finalize_options(self):
            super().finalize_options()
            self.root_is_pure = False

        def get_tag(self):
            _, _, platform_tag = super().get_tag()
            if platform_tag == "any" or not platform_tag.startswith("android_"):
                raise RuntimeError(
                    "Android wheels require an Android platform tag; "
                    f"got {platform_tag!r}. Check sysconfig.get_platform()."
                )
            return "py3", "none", platform_tag

    cmdclass["bdist_wheel"] = AndroidBdistWheel
    install_requires = []


from setuptools import setup

setup(
    install_requires=install_requires,
    cmdclass=cmdclass,
)
