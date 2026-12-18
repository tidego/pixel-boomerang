"""Strict checks on the notices in the actual outbound JSON, without logging the image."""

import re
from copy import deepcopy

PREFIX = "[Codex compressed preview."
REFERENCE = re.compile(r'path="(codex-history://[a-f0-9]{20})"')


def is_note(p):
    return p.get("type") == "input_text" and p.get("text", "").startswith(PREFIX)


def reference(part):
    assert is_note(part)
    [ref] = REFERENCE.findall(part["text"])
    assert "view_image" in part["text"] and "Only if" in part["text"]
    return ref


def inspect_images(items):
    rows = []
    for entry in items:
        field = "content" if entry["type"] == "message" else "output"
        parts = entry.get(field)
        if not isinstance(parts, list):
            continue
        for i, p in enumerate(parts):
            if is_note(p):
                assert i + 1 < len(parts) and parts[i + 1]["type"] == "input_image"
            if p["type"] == "input_image" and "image_url" in p:
                ref = reference(parts[i - 1]) if i and is_note(parts[i - 1]) else None
                rows.append((p["image_url"], ref))
    return rows


def split_notes(before, after):
    # An image changes iff exactly one marker was inserted immediately before it.
    src = inspect_images(before)
    dst = inspect_images(after)
    assert len(src) == len(dst)
    for (old, _), (new, ref) in zip(src, dst):
        assert (old != new) == (ref is not None)
        if ref:
            assert len(new) < len(old)
    out = deepcopy(after)
    for entry in out:
        key = "content" if entry["type"] == "message" else "output"
        parts = entry.get(key)
        if not isinstance(parts, list):
            continue
        entry[key] = [p for p in parts if not is_note(p)]
    return out
