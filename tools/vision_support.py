"""Normalize image containers before sending them to the configured vision model."""
import base64
import io
from dataclasses import dataclass
from pathlib import Path

import httpx

from tools import execution_control as execution, inference_backend
from tools.inference_support import inference_client
from tools.model_config import VISION_MODEL

EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".tif", ".tiff"}


def image_payload(path):
    from PIL import Image, ImageOps
    path = Path(path)
    if path.suffix.lower() not in EXTENSIONS:
        raise ValueError("Unsupported image extension")
    if path.stat().st_size > 30 * 1024 * 1024:
        raise ValueError("Image limited to 30 MB")
    if path.suffix.lower() == ".svg":
        import resvg_py
        from defusedxml import ElementTree
        svg = path.read_text(encoding="utf-8")
        tree = ElementTree.fromstring(svg)
        for element in tree.iter():
            for key, value in element.attrib.items():
                if key.rsplit("}", 1)[-1] == "href" and not value.startswith(("#", "data:image/")):
                    raise ValueError("External SVG references are unsupported")
        source = io.BytesIO(resvg_py.svg_to_bytes(svg_string=svg, width=1536))
    else:
        source = path
    with Image.open(source) as im:
        im.seek(0)
        im = ImageOps.exif_transpose(im).convert("RGBA")
        im.thumbnail((1536, 1536))
        background = Image.new("RGB", im.size, "white")
        background.paste(im, mask=im.getchannel("A"))
        out = io.BytesIO()
        background.save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


@dataclass(frozen=True)
class VisionDescription:
    text: str
    incomplete_reason: str = ""


def describe_result(images, question, *, timeout=180):
    request = {
        "model": VISION_MODEL,
        "think": False,
        "messages": [{"role": "user", "content": question, "images": images}],
        "options": {"temperature": .2, "num_predict": 1200},
    }
    if inference_backend.name() != "strata":
        with execution.helper_scope('vision'), inference_client(timeout=timeout) as client:
            response = client.chat(**request, stream=False)
        return VisionDescription((response.message.content or "").strip())

    parts = []
    incomplete_reason = ""
    try:
        with execution.helper_scope('vision'), inference_client(timeout=timeout) as client:
            stream = client.chat(**request, stream=True)
            try:
                for chunk in stream:
                    content = chunk.message.content
                    if content:
                        parts.append(content)
                    if chunk.done_reason == "length":
                        incomplete_reason = "Vision reached its output limit."
            finally:
                stream.close()
    except (execution.OperationStopped, httpx.TimeoutException) as exc:
        execution.check()  # A deadline or cancellation from the enclosing task still stops it.
        if isinstance(exc, execution.OperationStopped) and exc.status != "timeout":
            raise
        text = "".join(parts).strip()
        if not text:
            raise execution.OperationStopped("timeout") from exc
        return VisionDescription(text, "Vision reached its time limit.")
    return VisionDescription("".join(parts).strip(), incomplete_reason)


def describe(images, question):
    description = describe_result(images, question)
    if not description.text:
        return "Error: vision model returned no description"
    if description.incomplete_reason:
        return f"{description.text}\n\n[Partial vision result. {description.incomplete_reason}]"
    return description.text
