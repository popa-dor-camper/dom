"""Проверка, что форма Pages CMS (.pages.yml) соответствует content/site.json.

Pages CMS не сохраняет пустые необязательные поля, поэтому тесты проверяют
совместимость: все ключи из JSON описаны в форме, обязательные поля на месте,
а вложенные объекты и списки имеют правильную структуру.

Если PyYAML не установлен, тесты корректно пропускаются.
"""
from __future__ import annotations

import copy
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
        cls.fixture = json.loads((ROOT / "tests" / "fixtures" / "site.json").read_text(encoding="utf-8"))
        cls.site = cls.cfg["content"][0]
        cls.fields = {f["name"]: f for f in cls.site["fields"]}

    def assert_compatible(self, fields: list[dict], obj: object, path: str = "site") -> None:
        self.assertIsInstance(obj, dict, f"{path}: ожидался объект")
        schema = {f["name"]: f for f in fields}
        for key in obj:
            self.assertIn(key, schema, f"Ключ {path}.{key} есть в JSON, но не описан в .pages.yml")
        for name, field in schema.items():
            if field.get("required"):
                self.assertIn(name, obj, f"Обязательное поле {path}.{name} отсутствует в JSON")
            if name not in obj:
                # Pages CMS пропускает пустые необязательные поля — это нормально.
                continue
            nested = field.get("fields")
            if not isinstance(nested, list):
                continue
            value = obj[name]
            if field.get("list"):
                self.assertIsInstance(value, list, f"{path}.{name}: ожидался список")
                for idx, item in enumerate(value):
                    self.assert_compatible(nested, item, f"{path}.{name}[{idx}]")
            else:
                self.assert_compatible(nested, value, f"{path}.{name}")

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

    def test_current_content_is_compatible_with_form(self):
        # После сохранения через Pages CMS пустые поля могут отсутствовать,
        # а порядок ключей может измениться — проверяем совместимость, а не равенство.
        self.assert_compatible(self.site["fields"], self.data)

    def test_full_fixture_is_compatible_with_form(self):
        # Полный набор полей (включая пустые image, gallery, address и т. д.).
        self.assert_compatible(self.site["fields"], self.fixture)

    def test_form_supports_full_content_including_gallery(self):
        full = copy.deepcopy(self.data)
        full.setdefault("hero", {})["image"] = "/images/hero.jpg"
        full["gallery"] = [
            {"image": "/images/one.jpg", "caption": "Фасад"},
            {"image": "/images/two.jpg"},
        ]
        full.setdefault("contacts", {}).update({"telegram": "@user", "avito_url": "https://www.avito.ru/user/1"})
        self.assert_compatible(self.site["fields"], full)

    def test_schema_contains_all_important_sections(self):
        expected_top = {
            "draft", "brand", "status", "hero", "facts", "about", "advantages",
            "gallery", "location", "terms", "contacts", "seo",
        }
        self.assertEqual(set(self.fields), expected_top)
        self.assertEqual(set(self.field_names(self.fields["hero"])), {"badge", "title", "lead", "price", "price_note", "image", "image_alt"})
        self.assertEqual(set(self.field_names(self.fields["facts"])), {"value", "label"})
        self.assertEqual(set(self.field_names(self.fields["about"])), {"title", "text", "specs"})
        self.assertEqual(set(self.field_names(self.fields["about"]["fields"][2])), {"name", "value"})
        self.assertEqual(set(self.field_names(self.fields["advantages"])), {"title", "items"})
        self.assertEqual(set(self.field_names(self.fields["advantages"]["fields"][1])), {"title", "text"})
        self.assertEqual(set(self.field_names(self.fields["gallery"])), {"image", "caption"})
        self.assertEqual(set(self.field_names(self.fields["location"])), {"title", "district", "text", "landmarks", "show_exact_address", "address", "map_url"})
        self.assertEqual(set(self.field_names(self.fields["terms"])), {"title", "tags", "text"})
        self.assertEqual(set(self.field_names(self.fields["contacts"])), {"heading", "text", "name", "role", "phone", "whatsapp", "telegram", "avito_url"})
        self.assertEqual(set(self.field_names(self.fields["seo"])), {"title", "description"})

    def test_required_fields_are_present(self):
        # Только эти поля помечены required в форме — остальное админ может
        # менять и удалять, поэтому тесты не должны зависеть от контента.
        self.assertTrue(self.data.get("brand"))
        self.assertTrue(self.data.get("hero", {}).get("title"))
        self.assertIsInstance(self.data.get("draft", False), bool)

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
        hero_fields = {f["name"]: f for f in self.fields["hero"]["fields"]}
        self.assertEqual(hero_fields["image"]["type"], "image")
        gallery_fields = {f["name"]: f for f in self.fields["gallery"]["fields"]}
        self.assertEqual(gallery_fields["image"]["type"], "image")
        self.assertTrue(gallery_fields["image"].get("required"))

    def test_exact_address_is_off_by_default(self):
        loc = {f["name"]: f for f in self.fields["location"]["fields"]}
        self.assertEqual(loc["show_exact_address"]["type"], "boolean")
        self.assertFalse(loc["show_exact_address"]["default"])


if __name__ == "__main__":
    unittest.main()
