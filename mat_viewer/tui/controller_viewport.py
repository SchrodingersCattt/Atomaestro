"""Orthographic scale, camera framing and resize controls for the terminal.

The controller owns the camera, selection and display state. The unzoomed
viewport is separate from the projection actually used to draw and pick.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from ..math.camera import Camera, ProjectionMode, project_points
from .annotations import axes_scene_height
from .controller_validate import copy_camera, validate_dimensions
from .projection import Viewport, _compute_viewport, physical_viewport, viewport_from_bounds
from .state import TerminalFocusState, TerminalObservation, TerminalViewportState


class ViewportControls:
    """Manage whole-scene framing and fixed-scale local views."""

    @property
    def columns_per_angstrom(self) -> float | None:
        """Base horizontal sampling density before zoom, or None for auto-fit."""
        return self._columns

    def toggle_scale(self) -> TerminalObservation:
        """Toggle whole-scene fit, remembering the last local center and zoom."""
        if self.camera.projection != ProjectionMode.ORTHOGRAPHIC:
            raise ValueError("physical scale requires orthographic projection")
        if self._columns is not None:
            return self.set_scale(None)
        if self._local_view is None:
            return self.set_scale(6.0)
        self._columns, local, self._focus = self._local_view
        self.camera = copy_camera(local)
        self._ghost_camera = None
        self._fit_viewport = self._fit_all_viewport()
        return self._changed()

    def set_scale(self, columns_per_angstrom: float | None) -> TerminalObservation:
        """Enter a physical view centered on the focus or camera target, or reset to the whole scene."""
        if columns_per_angstrom is not None:
            physical_viewport(self.camera, self.width, self.height, columns_per_angstrom)
        elif self._columns is not None:
            self._remember_local_view()
        self._columns = columns_per_angstrom
        self._ghost_camera = None
        self.camera = replace(self.camera, viewport_zoom=1.0, pan_x=0.0, pan_y=0.0)
        if columns_per_angstrom is None:
            self._focus = TerminalFocusState()
            return self.fit()
        self._scale_used = True
        # An auto-fit focus frames bounds without moving the target; center it here.
        framed = self._focused_frame_indices() if self._focus.kind is not None else ()
        self._fit_viewport = self._fit_indices_viewport(framed) if framed else self._fit_all_viewport()
        return self._changed()

    def _remember_local_view(self) -> None:
        """Keep the physical camera that toggle_scale returns to from the overview."""
        self._local_view = (self._columns, copy_camera(self.camera), self._focus)

    def resize(self, width: int, height: int) -> TerminalObservation:
        """Set terminal dimensions and explicitly refit for the new aspect ratio."""
        self._width, self._height = validate_dimensions(width, height)
        self._fit_viewport = self._fit_all_viewport()
        return self._changed()

    def resize_viewport(self, width: int, height: int) -> TerminalObservation:
        """Resize the existing stable frame without changing its fitted bounds."""
        self._width, self._height = validate_dimensions(width, height)
        if self._columns is not None:
            self._fit_viewport = self._fit_all_viewport()
            return self._changed()
        self._fit_viewport = viewport_from_bounds(
            self._fit_viewport.x_min,
            self._fit_viewport.x_max,
            self._fit_viewport.y_min,
            self._fit_viewport.y_max,
            self._width,
            self._height,
        )
        return self._changed()

    def reset_view(self) -> TerminalObservation:
        """Restore the supplied startup camera and all-view framing only."""
        self._local_view = None
        self._columns = self._initial_columns
        self.camera = copy_camera(self._initial_camera)
        self._focus = TerminalFocusState()
        self._fit_viewport = self._fit_all_viewport()
        return self._changed()

    def _fit_all_viewport(self) -> Viewport:
        if self._columns is not None:
            return physical_viewport(self.camera, self.width, self.height, self._columns)
        coords = self._all_view_coords()
        if len(coords) == 0:
            return _compute_viewport(np.empty((0, 2)), [], self._width, self._height)

        points, _ = project_points(self.camera, coords)
        return _compute_viewport(points, [], self._width, self._height)

    def _effective_viewport(self) -> Viewport:
        """Return the same zoomed/panned viewport passed to the compositor."""
        return self._resolve_viewport(self.camera, self._fit_viewport, self._show_axes,
                                      self._width, self._height)

    def _resolve_viewport(self, camera, viewport, show_axes, width, height) -> Viewport:
        if viewport.columns_per_angstrom is not None:
            rows = axes_scene_height(height, show_axes=show_axes,
                                     has_lattice=self.crystal.lattice is not None)
            return physical_viewport(
                camera, width, rows, viewport.columns_per_angstrom,
                zoom=camera.viewport_zoom, pan_x=camera.pan_x, pan_y=camera.pan_y,
            )
        return viewport_from_bounds(
            viewport.x_min, viewport.x_max, viewport.y_min, viewport.y_max,
            width, height, zoom=camera.viewport_zoom,
            pan_x=camera.pan_x, pan_y=camera.pan_y,
        )

    def _viewport_state_for(
        self, camera: Camera, viewport: Viewport, show_axes: bool
    ) -> TerminalViewportState:
        effective = self._resolve_viewport(camera, viewport, show_axes, viewport.width, viewport.height)
        return TerminalViewportState(
            width=viewport.width,
            height=viewport.height,
            scale=float(effective.scale),
            x_min=float(effective.x_min),
            x_max=float(effective.x_max),
            y_min=float(effective.y_min),
            y_max=float(effective.y_max),
        )

    def _all_view_coords(self) -> np.ndarray:
        coords = [
            atom.cart
            for atom in self.crystal.atoms
            if self._atom_in_fit(atom)
        ]
        return np.asarray(coords, dtype=float) if coords else np.empty((0, 3))

    def _atom_in_fit(self, atom) -> bool:
        """Atoms that define the fitted projection. The cell is drawn separately."""
        hidden_minor = not self._show_minor and atom.is_minor
        hidden_hydrogen = self._display_level == "atom" and not self._show_hydrogen and atom.element == "H"
        hidden_boundary = not self._show_boundary and atom.is_boundary_replica
        return not (hidden_minor or hidden_hydrogen or hidden_boundary)

    def _all_view_center(self) -> np.ndarray:
        coords = self._all_view_coords()
        return coords.mean(axis=0) if len(coords) else np.zeros(3)

    def _fit_indices_viewport(self, indices: tuple[int, ...]) -> Viewport:
        coords = np.asarray(
            [self.crystal.atoms[index].cart for index in indices], dtype=float
        )
        if self._columns is not None:
            self.camera = replace(self.camera, target=coords.mean(axis=0))
            return self._fit_all_viewport()
        points, _ = project_points(self.camera, coords)
        return _compute_viewport(points, [], self._width, self._height)
