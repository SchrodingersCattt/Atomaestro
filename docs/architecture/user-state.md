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
create the file. Only these three writers check. The upload manifest
(`.local/crystal_view_uploads.json`) and the effect session
(`.local/effect-session.json`) are written under the viewer's
`root_dir`; an installed wheel resolves the default root to the user
data directory, but an explicit `root_dir` is not checked. A migration
that cannot copy leaves the source bytes unchanged.

Importing `mat_viewer` writes nothing. `mat_viewer.app.WORKSPACE_DIR`,
`DEFAULT_PRESET_PATH`, and `mat_viewer.scene.core.WORKSPACE_DIR` are
computed with `workspace_root(..., migrate=False)`: they name the user
data directory in a wheel, but nothing is copied and no directory is
created. `ViewerBackend` runs the migration when it is constructed with
that directory as `root_dir`. `workspace_root()` with the default
`migrate=True` also runs it.

## Migration

The first migration of an install container copies legacy state into
the user data directory:

- `<install>/.local/`
- `<install>/catalog.local.json`
- `<install>/mat_viewer/.local/` when that directory exists
- the install directory itself when its name is `mat_viewer`

The copy does not delete the source, does not replace a destination
that already exists, and does not follow symlinks. Each file is written
to a unique temporary file in the destination directory and published
with an exclusive create (`os.link`, or `O_EXCL` where hard links are
unavailable), so two processes migrating at once never overwrite each
other or a file the user already has. An install tree without legacy
state creates nothing.

After the pass, a marker
`<user data>/migrations/install-state-<hash>.json` is written
atomically; the hash names the install container. While that marker
exists, no process copies those files again, so a preset, scene, or
catalog file the user deletes stays deleted after a restart, upgrade,
or reinstall. A file whose copy failed is listed in the marker as
pending, and a later pass retries only the pending files. If the marker
itself cannot be written, the next pass repeats the copy and skips the
files that already exist.

Until the marker records no pending file, two readers fall back to the
legacy tree: the default preset (`preset_read_path`) and the catalog
files (`catalog.local.json`, `.local/catalog.local.json`). Scene files
and upload manifests have no fallback; they appear only after their
copy succeeds. `default_preset_path` always returns the write location
under the user data directory, so `save_preset` writes there even
while the legacy preset is the one being read. `save_preset` refuses
the legacy path.

`~/.config/mattervis/config.toml` is copied to the platform config path
when `ATOMAESTRO_CONFIG` and `MATTERVIS_CONFIG` are unset and the new
file does not exist. The legacy file stays. A symlink at the legacy
path is followed, as the previous loader did: the target's bytes are
copied, not the link, so dotfile managers keep working. After the copy,
or when the platform file already existed, the marker
`<user data>/migrations/legacy-config.json` is written and the legacy
file is never copied or read again. `delete_user_config()` (and
`DELETE /api/v2/config`) writes the same marker before it removes the
platform file, so a reset returns built-in defaults instead of the
legacy values. If the copy fails, no marker is written; `load_config`
reads the legacy file and the next load retries.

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
zip import materializes a copy in
`platformdirs.user_cache_dir("atomaestro", appauthor=False)`, not under
site-packages.
