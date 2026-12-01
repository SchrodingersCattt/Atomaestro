"""Record the decoded pixels and encoded evidence for CPU PNG golden checks."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path

from PIL import Image, features


def assert_decoded_png(request, name: str, png: bytes, *, size: tuple[int, int], sha256_rgba: str) -> None:
    with Image.open(BytesIO(png)) as image:
        rgba = image.convert("RGBA")
        result = {
            "size": list(rgba.size),
            "rgba_sha256": sha256(rgba.tobytes()).hexdigest(),
            "png_sha256": sha256(png).hexdigest(),
            "pillow_zlib": features.version_codec("zlib"),
        }
    request.node.user_properties.append((name, json.dumps(result, sort_keys=True)))
    destination = os.environ.get("MATTERVIS_RASTER_EVIDENCE_DIR")
    if destination:
        folder = Path(destination)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.png").write_bytes(png)
        (folder / f"{name}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    assert result["size"] == list(size), name
    assert result["rgba_sha256"] == sha256_rgba, name
