from tools.toolkit_support import schema, prop
from tools.vision_support import image_payload, describe, EXTENSIONS

SCHEMA = schema("analyze_image", "Analyze a local PNG/JPEG/GIF/WebP/BMP/SVG/TIFF with the configured vision model. GIF/TIFF use the first frame/page.", {
    "path": prop(), "pergunta": prop(description="Question about the image; optional"),
}, ["path"])


def run(args):
    question = args.get("pergunta") or "Briefly describe the main subjects and any important visible text."
    return describe([image_payload(args["path"])], question)
