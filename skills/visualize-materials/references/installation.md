# Install Atomaestro

The command is `mat-vis`. Python imports stay `mat_viewer`.

The renamed release is published on PyPI as `atomaestro`. Install it in a
fresh environment, using the published minimum when recovering a missing or
older install:

```bash
python -m pip install "atomaestro>=0.0.7"
```

Do not install published `matter-vis` 0.0.6 and `atomaestro` into the same
environment. That predecessor owns `mat_viewer` and the `mat-vis` script.
Uninstall `matter-vis` first, or use a new environment.
`pip install -U matter-vis` is not the migration and stays on 0.0.6.
The migration notes are in the repository file `docs/rebranding.md`.
Add optional extras only when required; see [capabilities and installation](./capabilities-and-install.md).

If `atomaestro` is already installed and meets `>=0.0.7`, leave it in place.
Do not run `pip install --upgrade` or `-U` against a satisfying install.
Install or add an extra only when the command is missing, the distribution
is older than that published minimum, or `mat-vis capabilities` reports a
missing requirement. Use the exact `install` command from that resolver
result; never install `[all]` when a smaller reported extra is sufficient.

For requested Atomaestro source changes, install a checkout instead:

```bash
git clone https://github.com/SchrodingersCattt/Atomaestro.git
cd Atomaestro
python -m pip install .
```
