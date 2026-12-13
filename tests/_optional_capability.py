"""Skip a test when an optional extra is absent, and fail when CI requires it.

``MATTERVIS_REQUIRE_CAPABILITY=1`` is set on jobs that install the extra.
A missing import there is a failed install, not a skip. A workstation
without that extra still skips with the capability name and the install
command, instead of an ImportError during collection.

``require_capability`` may be called inside a test or at module level,
before the imports that need the extra. The skip is raised with
``allow_module_level=True`` so a module-level call skips the whole file
instead of turning into a collection error.
"""

from __future__ import annotations

import os

import pytest

from mat_viewer.capabilities import CAPABILITY_REGISTRY


def require_capability(name: str):
    spec = CAPABILITY_REGISTRY[name]
    if spec.available():
        return spec
    install = spec.to_dict()["install"]
    message = f"capability {name} is not installed ({install})"
    if os.environ.get("MATTERVIS_REQUIRE_CAPABILITY") == "1":
        pytest.fail(message)
    pytest.skip(message, allow_module_level=True)
