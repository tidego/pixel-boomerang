"""Legacy history budget invariants for the native module, using generated test data."""

import base64
import io
import random
import unittest
from functools import partial

import adapter
from notices import inspect_images, is_note, split_notes
from PIL import Image, ImageChops, ImageDraw, ImageStat

operation = partial(adapter.operation, mode="legacy")


def url(im, fmt="PNG", **kw):
    f = io.BytesIO()
    im.save(f, format=fmt, **kw)
    return "data:image/" + fmt.lower() + ";base64," + base64.b64encode(f.getvalue()).decode()


def decode(s):
    f = io.BytesIO(base64.b64decode(s.split(",")[1], validate=True))
    im = Image.open(f)
    im.load()
    return im


def picture(data, detail="original"):
    return {"type": "input_image", "image_url": data, "detail": detail}


def user(*images):
    return {
        "type": "message",
        "role": "user",
        "content": [{"type": "input_text", "text": "unchanged text 绿茶🍃"}]
        + [picture(v) for v in images],
    }


def output(data, custom=False, call="call_12"):
    return {
        "type": "custom_tool_call_output" if custom else "function_call_output",
        "call_id": call,
        "output": [
            {"type": "input_text", "text": "preserve structured output"},
            picture(data, detail="high"),
        ],
    }


def answer():
    return {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "received"}],
    }


def marker():
    return {"type": "function_call", "name": "demo", "call_id": "call_12", "arguments": "{}"}


def unimage(entry):
    for item in entry:
        for k in ["content", "output"]:
            if not isinstance(item.get(k), list):
                continue
            for part in item[k]:
                if part.get("type") == "input_image" and "image_url" in part:
                    part["image_url"] = "<image>"
    return entry


class Cases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Image.frombytes("RGB", (900, 700), random.Random(611).randbytes(900 * 700 * 3))
        cls.p = url(cls.source)
        cls.tiny = url(Image.new("RGB", (40, 40), "green"))
        cls.j = url(cls.source, "JPEG", quality=96)

    def run_case(self, items, budget=128):
        return split_notes(items, operation(items, budget)[0])

    def test_new_images_and_parallel_results(self):
        items = [
            user(self.p),
            marker(),
            output(self.p),
            output(self.j, True, call="call_13"),
            user(self.p),
        ]
        actual = self.run_case(items)
        self.assertLess(len(actual[0]["content"][-1]["image_url"]), len(self.p) // 2)
        self.assertTrue(actual[2:] == items[2:])
        self.assertTrue(unimage(actual) == unimage(items))

    def test_reference_selection_and_scope(self):
        items = [user(self.p, self.tiny, self.j), marker(), output(self.p), answer(), user(self.j)]
        wire = operation(items, 128)[0]
        clear = split_notes(items, wire)
        self.assertTrue(clear[-1] == items[-1])
        links = [ref for url, ref in inspect_images(wire)]
        self.assertEqual(len(links), 5)
        self.assertTrue(links[0] and links[2] and links[0] != links[2])
        self.assertEqual(links[0], links[3])
        self.assertIsNone(links[1])
        self.assertIsNone(links[4])
        for i, want in [(0, self.p), (2, self.j)]:
            actual = operation(items, 128, lookup=links[i])[0]
            self.assertTrue(actual == want)
        self.assertIsNone(operation(items, 128, lookup=links[0], thread="other")[0])
        self.assertIsNone(operation([user(self.j), answer()], 128, lookup=links[0])[0])
        self.assertIsNone(operation(items, 0, lookup=links[0])[0])
        for bad in (
            "codex-history://unknown",
            "codex-history:///tmp/file",
            "codex-history://" + ("0" * 20),
            links[0] + "/x",
        ):
            self.assertIsNone(operation(items, 128, lookup=bad)[0])

    def test_private_and_expired_sources(self):
        items = [user(self.p), answer()]
        token = inspect_images(operation(items, 128)[0])[0][1]
        self.assertTrue(token)
        for role, enc in [("developer", None), ("assistant", None), ("user", "sealed")]:
            masked = user(self.p)
            masked["role"] = role
            if enc:
                masked["encrypted_content"] = enc
            self.assertIsNone(operation([masked, answer()], 128, lookup=token)[0])

    def test_harness_alignment(self):
        meta = "internal_chat_message_metadata_passthrough"
        items = [user(self.p, self.j), marker(), output(self.j, True), answer()]
        for i, n in [(0, 3), (2, 2)]:
            items[i][meta] = {
                "content_item_kinds": ["user.text"] + ["user.image"] * (n - 1),
                "content_item_metadata": [{"provenance": {"type": "user"}}] * n,
            }
        out = operation(items, 128)[0]
        for i, field in [(0, "content"), (2, "output")]:
            tags = out[i][meta]["content_item_kinds"]
            attrs = out[i][meta]["content_item_metadata"]
            self.assertEqual(len(tags), len(out[i][field]))
            self.assertEqual(len(attrs), len(out[i][field]))
            for part, tag, attr in zip(out[i][field], tags, attrs):
                if is_note(part):
                    self.assertEqual(tag, "images.history_preview")
                    self.assertIn("harness", str(attr))
                else:
                    self.assertEqual(
                        tag, "user.image" if part["type"] == "input_image" else "user.text"
                    )

    def test_requested_image_is_fresh(self):
        # Simulate the subsequent view_image result. A previous copy may be
        # small but this one must arrive without a notice or a second downscale.
        items = [user(self.p), answer(), marker(), output(self.p)]
        wire = operation(items, 128)[0]
        rows = inspect_images(wire)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0][1] and len(rows[0][0]) < len(self.p))
        self.assertTrue(rows[1][0] == self.p and rows[1][1] is None)

    def test_only_fresh(self):
        for items in [[user(self.p)], [marker(), output(self.p)], [marker(), output(self.p, True)]]:
            self.assertTrue(self.run_case(items) == items)

    def test_many_small_images_trigger_aggregate_budget(self):
        # Each historical image fits separately. A per-image threshold misses this case.
        thumb = url(self.source.resize((260, 190)))
        limit = 512 * 1024
        self.assertLess(len(thumb), limit)
        items = [user(thumb), marker()] + [output(thumb, call=f"call_{n}") for n in range(12)]
        items.extend([answer(), user(thumb)])
        result = self.run_case(items, 512)
        links = [
            x.get("content", x.get("output"))[-1]["image_url"]
            for x in result[:-2]
            if x["type"] != "function_call"
        ]
        self.assertEqual(len(links), 13)
        self.assertGreater(len(thumb) * len(links), limit)
        self.assertLess(sum(map(len, links)), limit)
        self.assertGreaterEqual(len(links[0]), len(links[1]))
        self.assertGreaterEqual(len(links[-1]), len(links[1]))
        self.assertTrue(items[-1] == result[-1])
        self.assertTrue(unimage(result) == unimage(items))

    def test_unchanged_controls(self):
        items = [user(self.p), answer(), user(self.tiny)]
        for b in (0, -1, 127, 33000, 4096):
            self.assertTrue(self.run_case(items, b) == items)
        self.assertTrue(self.run_case([user(self.tiny), answer()]) == [user(self.tiny), answer()])

    def test_tools_user_and_resume(self):
        items = [
            user(self.j, self.tiny),
            marker(),
            output(self.p),
            output(self.j, True),
            answer(),
            user(self.j),
        ]
        actual = self.run_case(items, 768)
        self.assertTrue(actual[-1] == items[-1])
        self.assertTrue(actual[0]["content"][-1] == items[0]["content"][-1])
        for i, k, part in [(0, "content", 1), (2, "output", 1), (3, "output", 1)]:
            media = actual[i][k][part]["image_url"]
            self.assertLess(len(media), len(items[i][k][part]["image_url"]))
            width, height = decode(media).size
            self.assertLess(abs(width / height - 900 / 700), 0.01)
        self.assertTrue(unimage(actual) == unimage(items))

    def test_unsupported_inputs(self):
        opaque = user(self.p)
        opaque["encrypted_content"] = "untouched"
        unusual = user(
            "https://example.invalid/not-fetched",
            "data:image/gif;base64," + "A" * 150000,
            "data:image/png;base64," + "?" * 220000,
        )
        unusual["content"].append({"type": "input_image", "file_id": "file-demo", "detail": "auto"})
        data = [opaque, unusual, answer()]
        self.assertTrue(data == self.run_case(data))

    def test_animated_and_alpha(self):
        second = Image.new("RGB", self.source.size, "blue")
        apng = url(self.source, "PNG", save_all=True, append_images=[second], duration=200, loop=0)
        self.assertTrue(self.run_case([user(apng), answer()]) == [user(apng), answer()])
        alpha = self.source.copy().convert("RGBA")
        alpha.putalpha(110)
        v = url(alpha)
        result = self.run_case([user(v), answer()], 512)[0]["content"][1]["image_url"]
        self.assertLess(len(result), len(v))
        im = decode(result)
        self.assertTrue(im.mode == "RGBA" and im.getchannel("A").getextrema() == (110, 110))

    def test_exif_orientation(self):
        exif = Image.Exif()
        exif[274] = 6
        rotated = url(self.source, "JPEG", quality=97, exif=exif)
        v = self.run_case([user(rotated), answer()])[0]["content"][1]["image_url"]
        im = decode(v)
        self.assertGreater(im.height, im.width)

    def test_high_contrast_retention(self):
        # Fine bars on a lightly textured background, measured against the
        # full-size reference projected to the new resolution.
        w, h = 1080, 810
        im = self.source.resize((w, h)).point(lambda x: round(x / 16) + 220)
        draw = ImageDraw.Draw(im)
        for y in range(20, h - 20, 30):
            for x in range(20, w - 20, 51):
                draw.rectangle((x, y, x + 14, y + 12), fill=(12, 20, 24))
                draw.line((x + 22, y, x + 43, y + 11), fill=(44, 48, 50), width=3)
        v = url(im)
        self.assertGreater(len(v), 512 * 1024)
        out = self.run_case([user(v), answer()], 512)[0]["content"][1]["image_url"]
        check = decode(out).convert("RGB")
        self.assertGreaterEqual(check.width, 640)
        err = ImageStat.Stat(
            ImageChops.difference(im.resize(check.size, Image.Resampling.BILINEAR), check)
        ).mean
        self.assertLess(max(err), 10)
        print(
            "synthetic sharp edges",
            im.size,
            check.size,
            "mean absolute error",
            round(max(err), 2),
            "of 255",
            flush=True,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
