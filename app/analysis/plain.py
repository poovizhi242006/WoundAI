"""Patient-friendly wording for why a photo's wound outline was not accepted (keys of REVIEW_REASONS)."""
from .segmentation import REVIEW_METHOD

PLAIN_REASONS = {
    "no-skin": "We couldn't see enough skin in this photo to find the wound.",
    "off-skin": "The edge we found ran off the skin, so we couldn't trust it.",
    "too-large": "We couldn't tell where the wound ends and healthy skin begins.",
    "cut-off": "The wound seems to reach the edge of the photo. Try a photo with some skin all around the wound.",
    "low-confidence": "We couldn't clearly see where the wound's edges are in this photo.",
    "blurry-edge": "The photo is a little blurry at the wound's edge. Try again holding the camera still.",
    "box-tight": "The box you drew cuts through the wound. Draw it with a little healthy skin all round.",
    "none-in-box": "We couldn't find the wound inside the box you drew.",
    "edge-unclear": "We found part of the wound, but its outer edge blends into the skin or shadow around it.",
    "mostly-skin": "The area we found looked mostly like healthy skin, so we didn't use it.",
    "box-loose": "The box is much bigger than the wound, so we couldn't tell which part is the wound. Try a snugger box.",
    "box-dependent": "The edge changed when the box moved slightly, so it isn't reliable.",
}


def plain_review_message(method):
    """Simple explanation for a rejected outline, from the stored Scan.method; None if it was accepted."""
    if not method or not method.startswith(REVIEW_METHOD):
        return None
    return PLAIN_REASONS.get(method.partition(":")[2], PLAIN_REASONS["low-confidence"])
