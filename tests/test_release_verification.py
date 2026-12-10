from pathlib import Path
import runpy

import fsresourcetree as fs


def test_distribution_verifier_uses_the_single_dynamic_version_source():
    verifier = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts" / "verify_distribution.py")
    )
    assert verifier["source_version"]() == fs.__version__
