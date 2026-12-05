"""Verify that an installed wheel serves the same Dash files as its source archive."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def check(dist: Path, source_assets: Path) -> None:
    from mat_viewer.app import create_app
    from mat_viewer.app.build_info import frontend_asset_dir

    wheel, = dist.glob("*.whl")
    source, = dist.glob("*.tar.gz")
    installed = Path(frontend_asset_dir()).resolve()
    if installed.name != "_web_assets" or installed == source_assets.resolve():
        raise RuntimeError(f"expected installed wheel assets, found {installed}")
    files = {p.relative_to(source_assets).as_posix(): p for p in source_assets.rglob("*") if p.is_file()}
    assert {"mattervis.js", "workbench.css"} <= files.keys()
    os.environ["MATTERVIS_PREWARM"] = "0"
    with TemporaryDirectory() as root, ZipFile(wheel) as wheel_zip, tarfile.open(source) as sdist:
        source_members = {name.split("/frontend/assets/", 1)[1]: name for name in sdist.getnames()
                          if "/frontend/assets/" in name}
        app = create_app(root_dir=root, preset_path=str(Path(root) / "preset.json"), names=[])
        try:
            client = app.server.test_client()
            index = client.get("/")
            assert index.status_code == 200
            for name, path in files.items():
                expected = path.read_bytes()
                assert wheel_zip.read("mat_viewer/_web_assets/" + name) == expected, name
                with sdist.extractfile(source_members[name]) as member:
                    assert member.read() == expected, name
                url = app.get_asset_url(name)
                response = client.get(url)
                try:
                    assert response.status_code == 200 and response.data == expected, url
                finally:
                    response.close()
                if name.endswith((".js", ".css", ".mjs")):
                    assert url in index.get_data(as_text=True), url
            print(f"{wheel.name} served {len(files)} verified frontend assets")
            print("mattervis.js sha256", hashlib.sha256((installed / "mattervis.js").read_bytes()).hexdigest())
        finally:
            app.close_extensions()
            app.crystal_backend.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("source_assets", type=Path)
    options = parser.parse_args()
    check(options.dist, options.source_assets)
