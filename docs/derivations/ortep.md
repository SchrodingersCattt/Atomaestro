# ORTEP Geometry Derivations

ORTEP rendering converts atomic displacement parameters into probability
ellipsoids.  Atomaestro has two rendering languages for the same mathematics:
3D ellipsoid meshes and camera-facing 2D billboard ellipses.

Both paths use the same displacement policy. The mesh uses the
three-dimensional probability radius `k_3D`. The default flat and billboard
outline uses the two-dimensional confidence contour `k_2D`.
`ortep_outline_contour="ellipsoid_silhouette"` projects the 3D ellipsoid.

```mermaid
flowchart LR
    Atom["atom dict<br/>U (ADP) or uiso fallback"] --> Clamp["OrtepPolicy<br/>optional visual size limits<br/>(visual only · CIF data untouched)"]
    Clamp --> Eig["ellipsoid_principal_axes<br/>U = V Λ Vᵀ · sort λ desc<br/>L = k_3D(p) · √λ"]
    Eig --> Style{"(material, style)"}
    Style -->|"mesh, ortep"| M3D["ortep_mesh3d<br/>spherical lat/lon mesh<br/>real 3D Mesh3d"]
    Style -->|"flat, ortep"| BB["ortep_billboard_polygon<br/>U₂ = P U Pᵀ on (view_x, view_y)<br/>default contour k_2D(p); silhouette k_3D(p)"]
    M3D --> MeshTraces["ortep_atom_mesh_traces<br/>(batched by color · opacity)"]
    BB --> BBTraces["ortep_atom_billboard_traces<br/>+ axis dashes · outlines"]
    Eig --> Axes["ortep_principal_axis_segments<br/>± L_i V_:i"]
    Eig --> Octs["ortep_octant_shading<br/>front-lit if d · v̂ ≥ 0"]
```

The mesh and its visible silhouette use the same three-dimensional probability radius.
The low-level billboard primitive also supports a two-dimensional marginal probability contour.

## Derivation

### ADP Tensor

Let the anisotropic displacement tensor be

\[
U=U^\top\succeq0.
\]

MolCrysKit may supply anisotropic \(U_\mathrm{cart}\) or a measured isotropic
\(U_\mathrm{iso}\). If neither is available, the agent-facing renderer raises
by default. The explicit `missing_adp_policy="sphere"` option draws a
non-quantitative sphere and records that policy; it does not invent an
isotropic displacement value.

The displacement distribution is a centered Gaussian with covariance \(U\).
The probability ellipsoid containing probability \(p\) is

\[
\vec y^\top U^{-1}\vec y \le k^2.
\]

For three dimensions,

\[
k_{3D}(p)=\sqrt{\chi^2_3{}^{-1}(p)}.
\]

For the default \(p=0.5\),

\[
k_{3D}(0.5)=\sqrt{2.3659738843753377}.
\]

### Principal Axes

Diagonalize

\[
U = V\Lambda V^\top,
\qquad
\Lambda=\operatorname{diag}(\lambda_1,\lambda_2,\lambda_3),
\]

with eigenvalues sorted from largest to smallest.  The semi-axis lengths are

\[
\vec L = k_{3D}(p)
\left(
\sqrt{\lambda_1},
\sqrt{\lambda_2},
\sqrt{\lambda_3}
\right).
\]

A point on the ellipsoid is generated from a unit sphere vector \(\vec s\):

\[
\vec x = \vec c + V(\vec L\odot\vec s).
\]

### Mesh Parameterization

Use spherical parameters

\[
\vec s(\theta,\phi)=
(\sin\theta\cos\phi,\ \sin\theta\sin\phi,\ \cos\theta).
\]

The north pole is \(\theta=0\), the south pole is \(\theta=\pi\), and
intermediate latitude rings use

\[
\theta_i=\frac{\pi i}{N_\theta},
\qquad
\phi_j=\frac{2\pi j}{N_\phi}.
\]

Triangles connect the north cap, adjacent latitude rings, and south cap.

### 2D Billboard Projection

For flat ORTEP billboards, project the 3D covariance into the screen plane.
Let

\[
P=
\begin{bmatrix}
\hat v_x\\
\hat v_y
\end{bmatrix}
\]

where \(\hat v_x\) and \(\hat v_y\) are the scene's screen-right and screen-up
unit vectors.  The projected covariance is

\[
U_2 = PUP^\top.
\]

For a 2D Gaussian, the probability inside radius \(r\) satisfies

\[
p = 1-\exp(-r^2/2),
\]

so

\[
k_{2D}(p)=\sqrt{-2\ln(1-p)}.
\]

Diagonalize

\[
U_2 = W\operatorname{diag}(\mu_1,\mu_2)W^\top.
\]

The marginal probability contour has semi-axis lengths

\[
A_i=k_{2D}(p)\sqrt{\mu_i}.
\]

For the projected silhouette of a 3D ellipsoid, substitute \(k_{3D}(p)\) for \(k_{2D}(p)\).

If \(W_{:,0}\) and \(W_{:,1}\) are 2D screen-plane directions, convert them back
to 3D screen-plane vectors:

\[
\vec e_0=W_{0,0}\hat v_x+W_{1,0}\hat v_y,
\qquad
\vec e_1=W_{0,1}\hat v_x+W_{1,1}\hat v_y.
\]

The billboard polygon is

\[
\vec x(t)=
\vec c
+ A_0\cos t\,\vec e_0
+ A_1\sin t\,\vec e_1.
\]

### Principal-Axis Segments

The three principal-axis outline segments are

\[
[\vec c - L_i V_{:,i},\ \vec c + L_i V_{:,i}]
\quad i=1,2,3.
\]

### Octant Shading

For each sign triple

\[
\vec s=(s_x,s_y,s_z),\qquad s_i\in\{-1,1\},
\]

define

\[
\vec d=V(\vec L\odot\vec s).
\]

The octant center is

\[
\vec c_\mathrm{oct}=\vec c+\frac12\vec d.
\]

An octant is front-lit when

\[
\vec d\cdot\hat v_\mathrm{view}\ge0.
\]

### Visual Uiso Clamp

Some CIFs encode disorder by inflating Uiso.  Atomaestro clamps only the visual
ellipsoid size, not the underlying atom data.

For isotropic atoms:

\[
U_\mathrm{iso,render}=\min(U_\mathrm{iso},U_\mathrm{cap}).
\]

For anisotropic atoms, let \(\lambda_\max\) be the largest eigenvalue of
\((U+U^\top)/2\).  If \(\lambda_\max>U_\mathrm{cap}\), scale the full tensor:

\[
U_\mathrm{render} =
U\frac{U_\mathrm{cap}}{\lambda_\max}.
\]

This preserves eigenvectors and ellipsoid shape while reducing all radii by

\[
\sqrt{\frac{U_\mathrm{cap}}{\lambda_\max}}.
\]

## Current Code Mapping

The renderer uses `chi_square_radius` in `render/geometry.py` to invert
the three-dimensional radial CDF by bisection for each requested probability.

Tensor validation and axes:

- `mat_viewer.ortep.core._as_u_matrix` validates or builds the \(U\) matrix:
  3x3 shape, symmetry, positive semidefinite eigenvalues, and symmetrization.
- `mat_viewer.ortep.core.ellipsoid_principal_axes` diagonalizes \(U\), sorts eigenvalues
  descending, clips tiny negative values, and computes semi-axis lengths.

3D mesh:

- `mat_viewer.ortep.core.ortep_mesh3d` generates vertices from spherical
  lat/lon samples and returns triangle indices.

2D billboard:

- `mat_viewer.ortep.core.ortep_billboard_polygon` forms
  `P = np.array([view_x, view_y])`, computes `U2 = P @ mat @ P.T`,
  diagonalizes it, scales by the selected probability radius, maps 2D eigenvectors
  back through `view_x` / `view_y`, and emits a polygon.

Principal axes and octants:

- `mat_viewer.ortep.core.ortep_principal_axis_segments` emits the three principal-axis segments.
- `mat_viewer.ortep.core.ortep_octant_shading` evaluates eight sign triples and marks
  an octant lit if its direction dots positively with the view direction.

Missing-data policy:

- MolCrysKit keeps absent Uiso/Ucart values absent rather than substituting a
  default tensor.
- `RenderSpec.missing_adp_policy="error"` is the default and stops an ORTEP
  render when required ADP data is missing.
- `RenderSpec.missing_adp_policy="sphere"` is an explicit visual placeholder;
  it is not a measured or fabricated Uiso and must be reported in provenance.

Renderer integration:

- `mat_viewer.ortep.core.ortep_atom_mesh_traces` starts ORTEP mesh batching by color and
  opacity, using `ortep_probability` from style.
- The API contract for caller-facing ORTEP behavior is summarized separately in
  `docs/agents/ortep_api.md`.

## Audit Notes

A projection of a three-dimensional probability ellipsoid has screen-plane
semi-axes `k_3D(p) * sqrt(eig(P U Pᵀ))`. A marginal two-dimensional Gaussian
probability contour uses `k_2D(p)`. At probability 0.5 the ratio
`k_3D / k_2D` is 1.306; at 0.3 it is 1.413. Both are probability
definitions, not visual caps. Default flat and billboard display paths use
`k_2D`. `ortep_outline_contour="ellipsoid_silhouette"` and
`ortep_billboard_polygon(..., project_ellipsoid=True)` use `k_3D`.

The effective displacement comes from `ortep_adp_mode`. The
`crystallographic` policy uses the supplied ADP and bypasses both the
eigenvalue ceiling and the H/D size floor. The full policies and export
metadata are documented in [the ORTEP API](../agents/ortep_api.md).

The billboard projection uses `scene["view_x"]` / `scene["view_y"]`, not the
live Plotly camera.  That is appropriate for static flat ORTEP traces generated
from the scene view frame, but it is a different projection authority from the
interactive camera compass in `camera.md`.  A redesign should make projection
authority explicit for every rendered object.

## Invariants

- \(U\) must be symmetric positive semidefinite before rendering.
- 3D ORTEP radii use \(k_{3D}(p)=\sqrt{\chi^2_3{}^{-1}(p)}\).
- A rendered billboard projects the 3D ellipsoid using \(k_{3D}(p)\).
- The 2D marginal radius is \(k_{2D}(p)=\sqrt{-2\ln(1-p)}\).
- Anisotropic visual clamping scales the entire tensor, preserving principal
  directions and ellipsoid shape.
- Visual clamping must not mutate the atom's source ADP data.
- Mesh and billboard ORTEP renderings are two projections of the same \(U\)
  semantics; style choices should not change the underlying probability model.

