"""Central numeric ceilings for interactive scientific work.

Values are the existing per-module limits. Call sites should import from this
registry rather than declaring a second copy of the same ceiling.
"""

from __future__ import annotations

# workbench.construction
MAX_SOURCE_SITES = 2_000
MAX_PRODUCT_SITES = 50_000
MAX_SHAPE_UNITS = 1_000_000
MAX_TERMINATIONS = 32

# workbench.forward_crystals
MAX_SITES = 2048
MAX_POSES = 64
MAX_OPERATIONS = 192

# workbench.path_records
MAX_FRAMES = 256
MAX_SITE_FRAMES = 100_000

# operations.disorder_ensemble
MAX_DISORDER_SITES = 2000
