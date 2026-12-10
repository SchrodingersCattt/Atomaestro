# User state and install trees

A checkout and an installed wheel do not share a writable root.

`mat_viewer.presets.workspace_root(package_dir)` still returns the
repository when `package_dir` is the checkout's `mat_viewer` directory.
That path is the one `ViewerBackend` receives from `create_app` in a
development tree, so `scripts/data/DAP-4.cif` continues to resolve.

When the parent of `package_dir` is an install tree, the same function
returns the platform user data directory instead. An install tree is a
path whose parts include `site-packages` or `dist-packages`, or a
directory that contains `mat_viewer` and a `*.dist-info` directory and
does not contain `pyproject.toml`. A checkout, including an editable
install, has `pyproject.toml` beside `mat_viewer` and is not redirected.

The user data directory is
`platformdirs.user_data_dir("atomaestro", appauthor=False)`. State files
stay under `<user data>/.local/`, the same `LOCAL_STATE_DIRNAME` the
preset jail already uses. On Linux this follows `XDG_DATA_HOME`. The
config file is separate:
`platformdirs.user_config_dir("atomaestro", appauthor=False) / "config.toml"`.

## What is not written

`save_preset`, `SceneStore.write_payload`, and `write_user_config` raise
`OSError` when the destination is inside an install tree. They do not
create the file. A migration that cannot copy leaves the source bytes
unchanged.

## Migration

The first redirect of an install container copies legacy state into the
user data directory:

- `<install>/.local/`
- `<install>/catalog.local.json`
- `<install>/mat_viewer/.local/` when that directory exists
- the install directory itself when its name is `mat_viewer`

The copy does not delete the source, does not replace a destination
that already exists, and does not follow symlinks. A symlink that
resolves outside its source directory is skipped. A per-file `OSError`
does not remove the source. A failed copy is retried on the next
redirect in the same process; a completed copy is not repeated.

If the user preset is still missing after that copy,
`default_preset_path` returns the legacy file so it can be read.
`save_preset` still refuses to write that path.

`~/.config/mattervis/config.toml` is copied once to the platform config
path when `ATOMAESTRO_CONFIG` and `MATTERVIS_CONFIG` are unset and the
new file does not exist. The legacy file stays. A symlink that resolves
outside `~/.config/mattervis` is not copied. If the copy fails,
`load_config` reads the legacy file.

## Config lifetime

`mat_viewer.config` does not read the user file at import. The first
call that needs the config loads it into the calling process.
`reload_config()` replaces that object. `CONFIG_RELOAD_SCOPE` is
`"process"`.

`CONFIG_CROSS_PROCESS_LIMIT` is the contract for the rest: there is no
file watcher and no shared memory. A dict copied out earlier stays
stale. Two processes of one user share the file and not the loaded
object. Two operating-system users do not share the file. A render
revision that should follow a reload belongs to the sync package; this
package does not add a watcher.

## Packaged example

The wheel includes `mat_viewer/distribution/data/synthetic_nacl.cif`,
an original synthetic NaCl cell. It is catalog key `synthetic-nacl`.
The entry is added when the caller omits `root_dir`, or when `root_dir`
is the checkout repository or the user data directory. An explicit
scratch root used by tests does not gain the example.

`scripts/data/DAP-4.cif` is not in the wheel. In a checkout, a catalog
rooted at the repository still prefers `DAP-4` when that file exists.
`importlib.resources` returns the on-disk path for a normal wheel. A
zip import materializes a copy under `<user data>/cache/`, not under
site-packages.
