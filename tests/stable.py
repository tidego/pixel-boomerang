"""Check the production encoder on generated data without an account or a network."""

import json
import random
import unittest
from copy import deepcopy

from adapter import operation
from cases import answer, decode, marker, output, picture, url, user
from notices import inspect_images
from PIL import Image, ImageDraw


def noise(w, h, seed=601):
    return Image.frombytes("RGB", (w, h), random.Random(seed).randbytes(w * h * 3))


class StableWebP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = noise(640, 480)
        cls.original = url(cls.source)
        cls.preview, cls.ref = inspect_images(operation([user(cls.original)])[0])[0]
        image = Image.new("RGB", (800, 600), "#17212c")
        pen = ImageDraw.Draw(image)
        for y in range(0, 600, 18):
            pen.text((5, y), f"{y:04d}  terminal and editor    0123456789", fill="white")
        cls.screen = image

    def test_first_send_is_the_tested_quality_setting(self):
        reference = url(self.source, "WEBP", method=4, quality=85, exact=True)
        self.assertTrue(self.preview == reference, "libwebp did not match the quality-85 reference")
        self.assertTrue(self.ref)
        self.assertLess(len(self.preview) + 384, len(self.original))
        self.assertEqual(decode(self.preview).size, self.source.size)
        self.assertTrue(operation([user(self.original)], lookup=self.ref)[0] == self.original)
        self.assertIsNone(operation([user(self.original)], lookup=self.ref, thread="other")[0])

    def test_prefix_is_independent_of_turn_role_budget_and_other_images(self):
        start = [user(self.original)]
        history = start + [marker(), output(self.original), answer(), user(self.original)]
        history += [output(self.original, custom=True, call="call_999")]
        first = operation(start, 32768)[0]
        rest = operation(history, 128)[0]
        self.assertTrue(first == rest[:1])
        self.assertTrue(inspect_images(rest) == [(self.preview, self.ref)] * 4)
        self.assertTrue(operation(history, mode="webp")[0] == rest)

    def test_lossless_keeps_pixels_including_hidden_rgb(self):
        alpha = self.screen.convert("RGBA")
        ImageDraw.Draw(alpha).rectangle((31, 33, 480, 420), fill=(17, 173, 29, 0))
        alpha.putpixel((0, 0), (251, 99, 255, 144))
        for im in (self.screen, alpha):
            src = url(im, compress_level=0)
            [(encoded, ref)] = inspect_images(operation([user(src)])[0])
            self.assertIsNone(ref)
            self.assertTrue(encoded.startswith("data:image/webp;base64,"))
            self.assertLess(len(encoded) + 384, len(src))
            self.assertTrue(decode(encoded).convert(im.mode).tobytes() == im.tobytes())

    def test_never_use_lossy_for_transparency_or_small_images(self):
        alpha = self.source.copy().convert("RGBA")
        alpha.putpixel((5, 7), (4, 9, 201, 120))
        small = noise(150, 135)
        self.assertLess(len(url(small)), 128 * 1024)
        for im in (alpha, small):
            src = url(im)
            [(encoded, ref)] = inspect_images(operation([user(src)])[0])
            self.assertIsNone(ref)
            self.assertTrue(decode(encoded).convert(im.mode).tobytes() == im.tobytes())

    def test_recall_bypasses_only_the_matching_output(self):
        direct = marker()
        direct.update(name="view_image", arguments=json.dumps({"path": self.ref}))
        normal = {**direct, "call_id": "other", "arguments": '{"path":"local.png"}'}
        mixed = {
            "type": "custom_tool_call",
            "name": "exec",
            "call_id": "exec_1",
            "input": 'image(await tools.view_image({path:"' + self.ref + '"}));',
        }
        result = output(self.original, custom=True, call="exec_1")
        result["output"].append(picture(url(noise(640, 480, 55))))
        data = [
            user(self.original),
            direct,
            output(self.original),
            normal,
            output(self.original, call="other"),
            mixed,
            result,
            answer(),
        ]
        rows = inspect_images(operation(data)[0])
        self.assertTrue(rows[0] == rows[2] == (self.preview, self.ref))
        self.assertTrue(rows[1] == rows[3] == (self.original, None))
        self.assertTrue(rows[4][1] and rows[4][1] != self.ref)

    def test_retains_detail_and_aligns_metadata(self):
        field = "internal_chat_message_metadata_passthrough"
        message = user(self.original)
        message[field] = {"content_item_kinds": ["user.text", "user.image"]}
        actual = operation([message])[0][0]
        self.assertEqual(
            actual[field]["content_item_kinds"],
            [
                "user.text",
                "images.history_preview",
                "user.image",
            ],
        )
        self.assertEqual(actual["content"][-1]["detail"], "original")

    def test_skip_animations_over_limit_depth_and_unsupported_inputs(self):
        tiny = url(Image.new("RGB", (10, 10), "red"))
        src = user(
            tiny,
            "https://example.invalid/no-fetch",
            "data:image/png;base64," + "?" * 2048,
            "data:image/gif;base64," + "A" * 2048,
            url(Image.new("I;16", (180, 180), 3333), compress_level=0),
            url(Image.new("L", (3201, 3200), 1)),
            url(
                self.screen,
                "PNG",
                save_all=True,
                append_images=[self.source.resize(self.screen.size)],
            ),
            url(
                self.screen,
                "WEBP",
                save_all=True,
                append_images=[self.source.resize(self.screen.size)],
            ),
        )
        src["content"].append({"type": "input_image", "file_id": "file-fixture", "detail": "auto"})
        encrypted = dict(user(self.original), encrypted_content="sealed")
        privileged = dict(user(self.original), role="developer")
        data = [src, encrypted, privileged, answer()]
        self.assertTrue(operation(deepcopy(data))[0] == data)
        self.assertTrue(operation([user(self.original)], 0)[0] == [user(self.original)])

    def test_exif_orientation_and_webp_source(self):
        exif = Image.Exif()
        exif[274] = 6
        rotated = url(self.source, "JPEG", quality=99, exif=exif)
        webp = url(self.source, "WEBP", lossless=True, exact=True)
        rows = inspect_images(operation([user(rotated, webp)])[0])
        self.assertEqual(decode(rows[0][0]).size, self.source.size[::-1])
        self.assertTrue(rows[0][1] and rows[1][1])
        self.assertTrue(rows[1][0] == self.preview)


if __name__ == "__main__":
    unittest.main(verbosity=2)
