"""CLI periodic-chain request decoder used until MolCrysKit publishes one."""

from __future__ import annotations

def load_periodic_chain_request(config):
    """Return templates, rules, and the chain spec for one JSON request file.

    MolCrysKit 0.9.0 exposes this decoder only as a CLI helper. See workaround
    ``cli-periodic-chain-request``.
    """

    from .registry import require_supported_molcryskit

    require_supported_molcryskit()
    from molcrys_kit.cli.periodic_chain_cmd import load_chain_request

    return load_chain_request(config)
