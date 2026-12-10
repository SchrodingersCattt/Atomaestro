"""Helpers shared by command-line static export paths."""

from __future__ import annotations

import json
import os
import tempfile
from importlib.metadata import version


def _plotly_write_probe() -> tuple[bool, str | None]:
    probe_path = None
    try:
        import plotly.graph_objects as go

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
            probe_path = handle.name
        go.Figure(go.Scatter(x=[0, 1], y=[0, 1])).write_image(
            probe_path,
            width=64,
            height=64,
            scale=1,
        )
        if os.path.getsize(probe_path) <= 0:
            return False, "Plotly/Kaleido write probe produced an empty PNG"
        return True, None
    except Exception as exc:
        return False, f"Plotly/Kaleido write probe failed: {type(exc).__name__}: {exc}"
    finally:
        if probe_path:
            try:
                os.unlink(probe_path)
            except OSError:
                pass


def plotly_static_export_available(
    *, real_write_probe: bool = True
) -> tuple[bool, str | None]:
    """Check that Plotly/Kaleido can perform a real static image write."""
    try:
        major = int(version("kaleido").split(".", 1)[0])
    except Exception:
        return False, "Kaleido is not installed"
    if major < 1:
        return _plotly_write_probe() if real_write_probe else (True, None)
    try:
        from choreographer.browsers.chromium import Chromium

        browser = Chromium.find_browser(skip_local=False)
    except Exception as exc:
        return False, f"browser detection failed: {exc}"
    if browser:
        if not real_write_probe:
            return True, None
        return _plotly_write_probe()
    return False, "Kaleido 1+ could not find Chrome or Chromium"


def ortep_figure_metadata(policy, output_format: str) -> dict:
    """Encode the resolved policy in the native PNG, PDF or SVG text field."""
    if not policy or output_format not in {"png", "pdf", "svg"}:
        return {}
    key = "Subject" if output_format == "pdf" else "Description"
    return {key: json.dumps({"ortep_adp": policy}, sort_keys=True)}


def ortep_png_metadata(policy):
    if not policy:
        return None
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    for key, value in ortep_figure_metadata(policy, "png").items():
        info.add_text(key, value)
    return info


def tag_plotly_png(data: bytes, policy) -> bytes:
    """Insert the policy text chunk without decoding the image.

    Re-encoding the IDAT payload changes compression and costs a full PNG
    write. The pixels stay the bytes Plotly already produced.
    """
    if not policy:
        return data
    text = ortep_figure_metadata(policy, "png")["Description"]
    chunk = _png_text_chunk("Description", text)
    signature = b"\x89PNG\r\n\x1a\n"
    index = data.rfind(b"IEND")
    if data.startswith(signature) and index >= 8:
        return data[: index - 4] + chunk + data[index - 4 :]
    from io import BytesIO

    from PIL import Image

    output = BytesIO()
    with Image.open(BytesIO(data)) as image:
        image.save(output, format="PNG", pnginfo=ortep_png_metadata(policy))
    return output.getvalue()


def _png_text_chunk(keyword: str, text: str) -> bytes:
    import struct
    import zlib

    payload = keyword.encode("latin-1") + b"\x00" + text.encode("latin-1")
    kind = b"tEXt"
    crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)
