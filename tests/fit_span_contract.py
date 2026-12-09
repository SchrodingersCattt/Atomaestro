"""Painted WebGL span limits for the elongated NaCl supercell.

The matrix browser used to reject any x-range wider than 32. The same
frame measured 32.256, which is the fitted range rather than a crop.
The limit now follows the supercell length and the fitted span, with a
slack taken from the frame size. A range that cannot hold the cell still
fails, including when the painted span and the server span agree on that
crop.
"""

from __future__ import annotations

from mat_viewer.render.screen_projection import FIT_MARGIN_FRACTION

# ``tests/fixtures/structures/synthetic_nacl.cif`` ``_cell_length_a``.
# The matrix runner grows that cell with ``build_supercell`` a=4, b=1, c=1.
NACL_A_ANGSTROM = 5.64
ELONGATED_A_REPEAT = 4
ELONGATED_CELL_EXTENT = NACL_A_ANGSTROM * ELONGATED_A_REPEAT
_FIT_PIXEL_SLACK = 1.5
# One eighth of the 8% fit pad. The painted shutter already uses this
# fraction when it decides the WebGL ranges match the fitted ranges.
_SHUTTER_RELATIVE = FIT_MARGIN_FRACTION / 8.0


def span_slack(server_span: float, plot_width: float, plot_height: float) -> float:
    """Data-unit tolerance for one fitted axis on this canvas.

    ``1.5`` px is the CPU fit's projection slack, converted with this
    plot's short side so a smaller frame gets a larger data allowance.
    The other term is one eighth of the fit margin, as a fraction of
    the fitted span. The larger of the two is the tolerance.
    """

    short = max(min(float(plot_width), float(plot_height)), 1.0)
    pixel = float(server_span) / short
    return max(_FIT_PIXEL_SLACK * pixel, _SHUTTER_RELATIVE * float(server_span))


def elongated_span_problem(
    span: float,
    *,
    server_span: float,
    plot_width: float,
    plot_height: float,
    cell_extent: float = ELONGATED_CELL_EXTENT,
) -> str | None:
    """Return why this painted span is not the fitted frame, or None."""

    if span <= cell_extent:
        return (
            f"x span {span:.6g} does not contain the {cell_extent:.6g} Å supercell"
        )
    slack = span_slack(server_span, plot_width, plot_height)
    delta = abs(span - server_span)
    if delta > slack:
        return (
            f"painted span {span:.6g} differs from fitted span {server_span:.6g} "
            f"by {delta:.6g}, past the {slack:.6g} frame tolerance"
        )
    return None
