"""Проверка, что форма Pages CMS (.pages.yml) соответствует content/site.json.

Если PyYAML не установлен, тесты корректно пропускаются.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(yaml is not None, "PyYAML не установлен — проверка .pages.yml пропущена")
class PagesConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = yaml.safe_load((ROOT / ".pages.yml").read_text(encoding="utf-8"))
        cls.data = json.loads((ROOT / "content" / "site.json").read_text(encoding="utf-8"))
        cls.site = cls.cfg["content"][0]
        cls.fields = {f["name"]: f for f in cls.site["fields"]}

    def field_names(self, obj: dict) -> list[str]:
        return [f["name"] for f in obj["fields"]]

    def test_site_entry_points_to_content(self):
        self.assertEqual(self.site["type"], "file")
        self.assertEqual(self.site["path"], "content/site.json")
        self.assertEqual(self.site["format"], "json")

    def test_media_library_is_safe(self):
        media = self.cfg["media"]
        self.assertEqual(media["input"], "images")
        self.assertEqual(media["output"], "/images")
        self.assertEqual(media["rename"], "random")
        self.assertTrue(media.get("maxsize"))
        exts = [x.lower() for x in media["extensions"]]
        self.assertEqual(set(exts), {"jpg", "jpeg", "png", "webp"})
        for dangerous in ("svg", "html", "htm", "js", "php"):
            self.assertNotIn(dangerous, exts)

    def test_top_level_fields_match_content(self):
        self.assertEqual(self.field_names(self.site), list(self.data.keys()))

    def test_nested_fields_match_content(self):
        data = self.data

        self.assertEqual(self.field_names(self.fields["hero"]), list(data["hero"].keys()))
        self.assertEqual(self.field_names(self.fields["facts"]), list(data["facts"][0].keys()))
        self.assertEqual(self.field_names(self.fields["about"]), list(data["about"].keys()))
        self.assertEqual(self.field_names(self.fields["about"]["fields"][2]), list(data["about"]["specs"][0].keys()))
        self.assertEqual(self.field_names(self.fields["advantages"]), list(data["advantages"].keys()))
        self.assertEqual(
            self.field_names(self.fields["advantages"]["fields"][1]), list(data["advantages"]["items"][0].keys())
        )
        self.assertEqual(set(self.field_names(self.fields["gallery"])), {"image", "caption"})
        self.assertEqual(self.field_names(self.fields["location"]), list(data["location"].keys()))
        self.assertEqual(self.field_names(self.fields["terms"]), list(data["terms"].keys()))
        self.assertEqual(self.field_names(self.fields["contacts"]), list(data["contacts"].keys()))
        self.assertEqual(self.field_names(self.fields["seo"]), list(data["seo"].keys()))

    def test_flags_lists_and_selects(self):
        self.assertEqual(self.fields["draft"]["type"], "boolean")
        self.assertTrue(self.fields["draft"]["default"])

        status = self.fields["status"]
        self.assertEqual(status["type"], "select")
        values = [v["value"] for v in status["options"]["values"]]
        self.assertEqual(values, ["for_sale", "reserved", "sold"])

        self.assertEqual(self.fields["facts"]["list"]["max"], 4)
        self.assertEqual(self.fields["gallery"]["list"]["max"], 20)
        self.assertEqual(self.fields["advantages"]["fields"][1]["list"]["max"], 6)

    def test_every_field_has_russian_label(self):
        cyrillic = set("абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
        brand_names = {"WhatsApp", "Telegram"}
        labels: list[str] = []

        def walk(fields):
            for f in fields:
                label = f.get("label", "")
                labels.append(label)
                self.assertTrue(label, f"У поля {f['name']} нет подписи")
                is_russian = any(ch.lower() in cyrillic for ch in label) or label in brand_names
                self.assertTrue(is_russian, f"Подпись поля {f['name']} не на русском")
                nested = f.get("fields")
                if isinstance(nested, list):
                    walk(nested)

        walk(self.site["fields"])
        self.assertGreater(len(labels), 40)

    def test_image_fields_use_image_type(self):
        self.assertEqual(self.fields["hero"]["fields"][5]["name"], "image")
        self.assertEqual(self.fields["hero"]["fields"][5]["type"], "image")
        gallery_fields = {f["name"]: f for f in self.fields["gallery"]["fields"]}
        self.assertEqual(gallery_fields["image"]["type"], "image")
        self.assertTrue(gallery_fields["image"].get("required"))

    def test_exact_address_is_off_by_default(self):
        loc = {f["name"]: f for f in self.fields["location"]["fields"]}
        self.assertEqual(loc["show_exact_address"]["type"], "boolean")
        self.assertFalse(loc["show_exact_address"]["default"])


if __name__ == "__main__":
    unittest.main()
