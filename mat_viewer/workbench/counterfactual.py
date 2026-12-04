"""Bridge scoped, stable site selections to MolCrysKit's frozen CF0 writer."""

from __future__ import annotations

from .cf0_archive import CF0Report, RefusedCF0
from .cf0_edit import EditOptions, chemical_edit
from .cf0_inventory import InventoryReport, inventory
from .cf0_packing import PackingOptions, packing_transfer
from .contracts import Capability, Parameters


_MCK = "molcrys_kit.operations.chemical_edit."
SPECS = (
    Capability(
        "structure_inventory",
        "Inspect molecule roles and stable sites",
        "AnalysisReport",
        Parameters,
        inventory,
        data_model=InventoryReport,
    ),
    Capability(
        "apply_chemical_edit",
        "Construct a mapped CF0 substitution",
        "Structure",
        EditOptions,
        chemical_edit,
        (_MCK + "apply_chemical_edit", _MCK + "write_cf0"),
        target_required=True,
        data_model=CF0Report, rejected_model=RefusedCF0,
    ),
    Capability(
        "transfer_packing",
        "Transfer a composition into template packing",
        "Structure",
        PackingOptions,
        packing_transfer,
        (_MCK + "transfer_packing", _MCK + "write_cf0"),
        target_required=True,
        data_model=CF0Report, rejected_model=RefusedCF0,
    ),
)
