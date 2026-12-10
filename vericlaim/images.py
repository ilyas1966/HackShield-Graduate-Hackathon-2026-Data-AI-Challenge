"""Extract evidence from local vehicle photos and the starter kit's diagrams."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from PIL import Image, ImageOps, UnidentifiedImageError
from resvg_py import svg_to_bytes

from .errors import ClaimError


DEFAULT_PHOTO_MODEL = "v2"
MAX_BYTES = 2_000_000
MAX_PHOTO_BYTES = 32_000_000
MAX_PHOTO_PIXELS = 48_000_000
RASTER_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP", ".png": "PNG"}
SVG = "{http://www.w3.org/2000/svg}"
SHAPES = {"svg", "g", "rect", "circle", "ellipse", "line", "polygon", "polyline", "path"}
PRESENTATION = {
    "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin",
    "display", "visibility", "opacity", "fill-opacity", "stroke-opacity", "fill-rule",
}
GEOMETRY = {
    "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "width", "height",
    "viewBox", "preserveAspectRatio", "d", "points", "transform",
}


def _diagram_png(data):
    """Only pass inert vector shapes to the renderer. Strip all captions."""
    text = data.decode("utf-8-sig")
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise ValueError("The diagram contains unsupported XML declarations.")
    svg = ET.fromstring(text)
    if svg.tag != SVG + "svg":
        raise ValueError("Expected an SVG vehicle diagram.")
    pending = [(svg, 0)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if count > 1000 or depth > 32:
            raise ValueError("The drawing exceeds the supported shape count or group depth.")
        for child in list(node):
            if child.tag in {SVG + name for name in ("title", "desc", "text", "metadata")}:
                node.remove(child)
            else:
                pending.append((child, depth + 1))
        if not node.tag.startswith(SVG) or node.tag[len(SVG):] not in SHAPES:
            raise ValueError("The drawing uses unsupported SVG elements.")
        for key, value in list(node.attrib.items()):
            if key in {"id", "role", "version"} or key.startswith(("aria-", "data-")):
                del node.attrib[key]
            elif (key not in GEOMETRY | PRESENTATION or "url" in value.lower()
                  or "\\" in value or "/*" in value):
                raise ValueError("The drawing uses unsupported SVG attributes.")
    # Bound the canvas before passing the document to the native renderer.
    if "viewBox" not in svg.attrib:
        try:
            width = float(svg.attrib["width"])
            height = float(svg.attrib["height"])
        except (KeyError, ValueError) as exc:
            raise ValueError("The diagram has no usable viewport.") from exc
        svg.set("viewBox", f"0 0 {width} {height}")
    box = [float(v) for v in re.split(r"[\s,]+", svg.attrib["viewBox"].strip())]
    if len(box) != 4 or not (1 <= box[2] <= 16384 and 1 <= box[3] <= 16384):
        raise ValueError("The diagram has an unsupported viewport.")
    if not 1.15 <= box[2] / box[3] <= 3:
        raise ValueError("The vehicle diagram needs a landscape view.")
    svg.set("width", "216")
    svg.set("height", str(round(216 * box[3] / box[2])))
    return svg_to_bytes(svg_string=ET.tostring(svg, encoding="unicode"), skip_system_fonts=True)


def _mask(image, predicate):
    mask = Image.new("L", image.size)
    mask.putdata([255 if predicate(*pixel) else 0 for pixel in image.get_flattened_data()])
    return mask


def _fraction(mask, cx, cy, rx, ry):
    """Proportion within a rectangle in normalized vehicle coordinates."""
    w, h = mask.size
    patch = mask.crop((int(w * (cx - rx)), int(h * (cy - ry)),
                       int(w * (cx + rx)) + 1, int(h * (cy + ry)) + 1))
    return patch.histogram()[255] / (patch.width * patch.height)


def _observe(image):
    if min(image.size) < 45 or image.width * image.height > 8_000_000:
        raise ValueError("The diagram is outside the supported image dimensions.")
    # Use the same normalized pixels for SVGs and exported PNG diagrams.
    if not 1.15 <= image.width / image.height <= 3:
        raise ValueError("The vehicle diagram needs a landscape view.")
    rgba = image.convert("RGBA")
    canvas = Image.new("RGB", rgba.size, "white")
    canvas.paste(rgba, mask=rgba.getchannel("A"))
    canvas.thumbnail((216, 216))
    # Starter captions are above the vehicle. This also removes captions in PNGs.
    scene = canvas.crop((0, round(canvas.height * .21), canvas.width, canvas.height))
    flat_colors = sorted(scene.getcolors(scene.width * scene.height), reverse=True)
    if sum(count for count, _ in flat_colors[:16]) < scene.width * scene.height * .6:
        raise ValueError("The image does not have the flat colors of a supported diagram.")
    ink = _mask(scene, lambda r, g, b: max(r, g, b) < 106)
    bounds = ink.getbbox()
    if not bounds:
        raise ValueError("No visible vehicle outline.")
    body = scene.crop(bounds)
    ink = ink.crop(bounds)
    if body.width < 60 or body.height < 24 or not 1.4 <= body.width / body.height <= 4.2:
        raise ValueError("The vehicle outline is unrecognized.")

    # Coordinates and tolerances describe the starter views after cropping to
    # the vehicle outline. Both sides of each feature must appear in the pixels.
    wheels = all(
        _fraction(ink, x, .77, .018, .045) < .25 and
        _fraction(ink, x + .059, .77, .012, .045) > .65
        for x in (.20, .80)
    )
    headlamps = all(
        _fraction(ink, x, .61, .020, .033) > .72 and
        _fraction(ink, x + .063, .61, .009, .03) < .25
        for x in (.205, .795)
    )
    amber = _mask(body, lambda r, g, b: r > g > b and r - b > 45 and g - b > 22)
    rear_lamps = all(_fraction(amber, x, .78, .014, .025) > .65 for x in (.14, .86))
    views = [name for name, matches in (("side", wheels), ("front", headlamps), ("rear", rear_lamps)) if matches]
    if len(views) != 1:
        raise ValueError("No unique wheel or lamp layout identifies the vehicle view.")

    red = _mask(body, lambda r, g, b: r > 125 and r - g > 50 and r - b > 35)
    # Restrict markers to the interior of the vehicle's outline on each row.
    area = 0
    for y in range(body.height):
        outline = ink.crop((0, y, body.width, y + 1)).getbbox()
        if outline:
            area += red.crop((outline[0], y, outline[2], y + 1)).histogram()[255]
    fraction = area / (body.width * body.height)
    if fraction == 0:
        return views[0], "unmarked"
    if .002 <= fraction <= .28:
        return views[0], "marked"
    raise ValueError("Red pixels do not form an interpretable damage marking.")


def _diagram_finding(image):
    view, damage = _observe(image)
    finding = (f"The {view} diagram shows a visible red damage marking."
               if damage == "marked" else f"The {view} diagram has no visible damage marking.")
    return {"view": view, "damage": damage, "media_kind": "diagram"}, finding, 0.9


def _raster_finding(image, model):
    if image.width * image.height > MAX_PHOTO_PIXELS or getattr(image, "n_frames", 1) != 1:
        raise ValueError("Expected a single vehicle photo of at most 48 megapixels.")
    if image.format == "PNG":
        # PNGs can also be exports of the supported vector drawings.
        try:
            return _diagram_finding(image)
        except ValueError:
            pass
    if model == "v1":
        from .photo_model import predict_photo
    elif model == "v2":
        from .photo_v2 import predict_photo
    else:
        raise ClaimError("invalid_input", f"Unknown photo detector {model!r}")

    oriented = ImageOps.exif_transpose(image).convert("RGB")
    prediction = predict_photo(oriented)
    prediction.update(media_kind="photo", image_size=list(oriented.size))
    regions = prediction["detections"]
    if regions:
        noun = "region" if len(regions) == 1 else "regions"
        finding = f"The local photo model flagged {len(regions)} candidate damage {noun} for inspection."
        return prediction, finding, max(region["score"] for region in regions)
    return prediction, "No region met the photo model's reporting threshold. Damage remains undetermined.", 0.0


def image_evidence(ref: str, path: Path, attachment_number: int, *, model=DEFAULT_PHOTO_MODEL, detected_format=None) -> dict:
    """Produce a source-linked finding or an explicit abstention for this attachment."""
    suffix = "." + detected_format if detected_format in {"svg", "png", "jpeg", "webp"} else path.suffix.lower()
    attrs = {"view": "unknown", "damage": "unknown"}
    if suffix in RASTER_FORMATS:
        attrs.update(media_kind="photo", detections=[])
    try:
        if suffix != ".svg" and suffix not in RASTER_FORMATS:
            raise ValueError("Unsupported vehicle image format.")
        if not path.is_file():
            raise ValueError("The image file is missing or unreadable.")
        limit = MAX_BYTES if suffix == ".svg" else MAX_PHOTO_BYTES
        with path.open("rb") as source:
            data = source.read(limit + 1)
        if len(data) > limit:
            raise ValueError("The image exceeds the supported file size.")
        attrs["sha256"] = sha256(data).hexdigest()
        if suffix == ".svg":
            with Image.open(BytesIO(_diagram_png(data)), formats=["PNG"]) as image:
                observation, finding, confidence = _diagram_finding(image)
        else:
            try:
                with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
                    observation, finding, confidence = _raster_finding(image, model)
            except UnidentifiedImageError as exc:
                raise ValueError("The attachment could not be decoded as JPEG, PNG or WebP.") from exc
        if observation["media_kind"] == "diagram":
            attrs.pop("detections", None)
        attrs.update(observation)
    except ClaimError:
        raise
    except (ValueError, OSError, ET.ParseError, Image.DecompressionBombError) as exc:
        attrs["reason"] = str(exc)
        finding = f"Image evidence unavailable: {exc}"
        confidence = 0.0
    return {
        "evidence_id": f"ev-image-{attachment_number}", "source_type": "image", "source_ref": ref,
        "claim": finding, "confidence": confidence, "attributes": attrs,
    }
