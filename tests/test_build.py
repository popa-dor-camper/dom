"""Тесты сборщика сайта. Запуск: python -m unittest discover -s tests -v"""
from __future__ import annotations

import base64
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import build  # noqa: E402

# Небольшой фиксированный набор данных для тестов сборщика.
# Живой content/site.json меняется через админку, поэтому тесты не должны
# зависеть от текущих текста, цены, статуса черновика и фотографий на сайте.
FIXTURE_DATA = json.loads((ROOT / "tests" / "fixtures" / "site.json").read_text(encoding="utf-8"))
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)


class BuilderCase(unittest.TestCase):
    def make_site(self, data: dict | None = None, images: dict[str, bytes] | None = None, site_url: str | None = None):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        content = tmp / "site.json"
        content.write_text(json.dumps(data if data is not None else FIXTURE_DATA, ensure_ascii=False), encoding="utf-8")
        images_dir = tmp / "images"
        images_dir.mkdir()
        for name, raw in (images or {}).items():
            (images_dir / name).write_bytes(raw)
        out = tmp / "_site"
        # В GitHub Actions переменные GITHUB_REPOSITORY и SITE_URL заданы окружением.
        # Для тестов изолируем их, если адрес сайта не передан явно.
        env_patch = {"GITHUB_REPOSITORY": "", "SITE_URL": ""} if site_url is None else {}
        with mock.patch.dict(os.environ, env_patch):
            builder = build.SiteBuilder(
                content_path=content,
                out_dir=out,
                assets_dir=ROOT / "assets",
                images_dir=images_dir,
                site_url=site_url,
                year=2026,
            )
        result = builder.build()
        html_text = (out / "index.html").read_text(encoding="utf-8")
        return builder, result, html_text, out

    def base_data(self) -> dict:
        return copy.deepcopy(FIXTURE_DATA)


class DefaultBuildTests(BuilderCase):
    def test_default_content_builds_as_draft(self):
        builder, result, page, out = self.make_site(site_url="https://example.test/dom/")
        self.assertTrue(result["is_draft"])
        self.assertEqual(result["status"], "for_sale")
        self.assertIn('<meta name="robots" content="noindex, nofollow">', page)
        self.assertIn("Демо-режим.", page)
        self.assertIn("hero-placeholder", page)
        self.assertIn("gallery-placeholder", page)
        self.assertIn("gallery-note", page)
        self.assertIn('href="https://example.test/dom/"', page)
        self.assertTrue((out / "assets" / "styles.css").is_file())
        self.assertTrue((out / "assets" / "app.js").is_file())
        self.assertTrue((out / "assets" / "favicon.svg").is_file())
        robots = (out / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("Disallow: /", robots)
        self.assertFalse((out / "sitemap.xml").exists())
        self.assertEqual(builder.warnings, [])

    def test_default_content_has_all_main_sections(self):
        _, _, page, _ = self.make_site()
        for anchor in ('id="about"', 'id="advantages"', 'id="gallery"', 'id="location"', 'id="terms"', 'id="contacts"'):
            self.assertIn(anchor, page)
        for text in ("Продуманный дом для семьи", "Почему этот дом стоит посмотреть", "Условия сделки", "Приезжайте смотреть"):
            self.assertIn(text, page)
        # Телефон и WhatsApp из демо-данных превращаются в безопасные ссылки.
        self.assertIn('href="tel:+79000000000"', page)
        self.assertIn('href="https://wa.me/79000000000"', page)

    def test_no_external_scripts_or_styles(self):
        _, _, page, _ = self.make_site()
        self.assertNotIn("http://", page.replace("http://www.w3.org", ""))
        self.assertNotIn("cdn.", page.lower())
        self.assertNotIn("<script src=\"http", page)
        self.assertIn('<script src="assets/app.js" defer></script>', page)
        self.assertIn('<link rel="stylesheet" href="assets/styles.css">', page)


class SecurityAndPrivacyTests(BuilderCase):
    def test_user_content_is_escaped(self):
        data = self.base_data()
        payload = '<script>alert("x")</script>'
        data["draft"] = False
        data["brand"] = payload
        data["hero"]["title"] = payload
        data["hero"]["lead"] = 'Текст с "кавычками" и <b>тегом</b>'
        data["hero"]["image"] = ""
        data["gallery"] = []
        _, _, page, _ = self.make_site(data)
        self.assertNotIn(payload, page)
        self.assertNotIn("<b>тегом</b>", page)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;", page)
        self.assertIn("Текст с &quot;кавычками&quot; и &lt;b&gt;тегом&lt;/b&gt;", page)

    def test_unsafe_links_are_dropped(self):
        data = self.base_data()
        data["draft"] = False
        data["contacts"].update(
            {
                "phone": "javascript:alert(1)",
                "whatsapp": "https://evil.example/wa",
                "telegram": "@good_user",
                "avito_url": "https://avito.ru.evil.example/item/1",
            }
        )
        data["location"]["map_url"] = "javascript:alert(2)"
        builder, _, page, _ = self.make_site(data)
        self.assertNotIn("javascript:", page)
        self.assertNotIn("evil.example", page)
        self.assertNotIn("tel:", page)
        self.assertNotIn("wa.me", page)
        self.assertIn('href="https://t.me/good_user"', page)
        self.assertTrue(any("Телефон" in w for w in builder.warnings))
        self.assertTrue(any("WhatsApp" in w for w in builder.warnings))
        self.assertTrue(any("Авито" in w for w in builder.warnings))
        self.assertTrue(any("карту" in w for w in builder.warnings))

    def test_valid_contact_links(self):
        self.assertEqual(build.tel_href("8 (900) 123-45-67"), "tel:+79001234567")
        self.assertEqual(build.whatsapp_href("+7 900 123-45-67"), "https://wa.me/79001234567")
        self.assertEqual(build.whatsapp_href("wa.me/79001234567"), "https://wa.me/79001234567")
        self.assertEqual(build.telegram_href("@username"), "https://t.me/username")
        self.assertEqual(build.telegram_href("t.me/username"), "https://t.me/username")
        self.assertEqual(build.avito_href("avito.ru/item/123"), "https://avito.ru/item/123")
        self.assertIsNone(build.avito_href("https://example.com/item"))
        self.assertIsNone(build.normalize_http_url("javascript:alert(1)"))
        self.assertIsNone(build.normalize_http_url("data:text/html,<script>alert(1)</script>"))
        self.assertEqual(build.normalize_http_url("https://yandex.ru/maps/?text=Казань"), "https://yandex.ru/maps/?text=%D0%9A%D0%B0%D0%B7%D0%B0%D0%BD%D1%8C")

    def test_exact_address_hidden_until_toggle_enabled(self):
        data = self.base_data()
        data["draft"] = False
        secret = "Казань, Секретная улица, 7"
        data["location"]["address"] = secret
        data["location"]["show_exact_address"] = False
        _, _, page, _ = self.make_site(data)
        self.assertNotIn(secret, page)
        self.assertNotIn("Точный адрес", page)

        data["location"]["show_exact_address"] = True
        _, _, page, _ = self.make_site(data)
        self.assertIn(secret, page)
        self.assertIn("Точный адрес", page)

    def test_draft_hides_heavy_indexing(self):
        data = self.base_data()
        data["draft"] = True
        _, _, page, out = self.make_site(data, site_url="https://example.test/dom/")
        self.assertIn("noindex, nofollow", page)
        self.assertNotIn("sitemap.xml", page)
        self.assertFalse((out / "sitemap.xml").exists())

    def test_published_page_gets_indexing_and_sitemap(self):
        data = self.base_data()
        data["draft"] = False
        _, _, page, out = self.make_site(data, site_url="https://example.test/dom/")
        self.assertIn('<meta name="robots" content="index, follow">', page)
        self.assertNotIn("Демо-режим.", page)
        robots = (out / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("Allow: /", robots)
        self.assertIn("Sitemap: https://example.test/dom/sitemap.xml", robots)
        self.assertTrue((out / "sitemap.xml").is_file())

    def test_site_url_is_derived_from_github_repository_in_ci(self):
        env = {"GITHUB_REPOSITORY": "username/dom", "SITE_URL": ""}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(build.resolve_site_url(), "https://username.github.io/dom/")
        env = {"GITHUB_REPOSITORY": "username/username.github.io", "SITE_URL": ""}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(build.resolve_site_url(), "https://username.github.io/")
        env = {"GITHUB_REPOSITORY": "username/dom", "SITE_URL": "https://example.ru/"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(build.resolve_site_url(), "https://example.ru/")


class StatusTests(BuilderCase):
    def test_sold_hides_all_contacts_and_buttons(self):
        data = self.base_data()
        data["draft"] = False
        data["status"] = "sold"
        data["seo"]["title"] = ""
        data["seo"]["description"] = ""
        _, _, page, _ = self.make_site(data)
        self.assertIn("Этот дом уже продан", page)
        self.assertNotIn("tel:", page)
        self.assertNotIn("wa.me", page)
        self.assertNotIn("mobile-cta", page)
        self.assertNotIn("+7 900 000-00-00", page)
        self.assertNotIn("id=\"contacts-title\"", page)
        self.assertIn("status-chip--sold", page)
        # Остальные разделы и цена остаются на месте.
        self.assertIn("8\u202f900\u202f000\u00a0₽", page)

    def test_reserved_keeps_contacts_and_shows_status(self):
        data = self.base_data()
        data["status"] = "reserved"
        _, _, page, _ = self.make_site(data)
        self.assertIn("Забронирован", page)
        self.assertIn("status-chip--reserved", page)
        self.assertIn("tel:+79000000000", page)

    def test_unknown_status_falls_back_to_for_sale(self):
        data = self.base_data()
        data["status"] = "something-else"
        builder, result, page, _ = self.make_site(data)
        self.assertEqual(result["status"], "for_sale")
        self.assertIn("Продаётся", page)
        self.assertTrue(any("статус" in w.lower() for w in builder.warnings))


class ContentVariationTests(BuilderCase):
    def test_content_saved_by_pages_cms_without_empty_keys(self):
        # Pages CMS не сохраняет пустые поля (image, gallery, address, telegram и т. д.).
        data = self.base_data()
        data["hero"].pop("image", None)
        data.pop("gallery", None)
        data["location"].pop("address", None)
        data["contacts"].pop("telegram", None)
        data["contacts"].pop("avito_url", None)
        builder, result, page, _ = self.make_site(data)
        self.assertEqual(builder.warnings, [])
        self.assertTrue(result["is_draft"])
        self.assertIn("hero-placeholder", page)
        self.assertIn("gallery-placeholder", page)

    def test_empty_optional_blocks_are_hidden(self):
        data = {
            "draft": False,
            "brand": "Дом",
            "status": "for_sale",
            "hero": {"title": "Продаётся дом", "price": 0},
            "facts": [],
            "about": {"title": "", "text": "", "specs": []},
            "advantages": {"title": "", "items": []},
            "gallery": [],
            "location": {"title": "", "district": "", "text": "", "landmarks": [], "map_url": ""},
            "terms": {"title": "", "tags": [], "text": ""},
            "contacts": {"phone": "", "whatsapp": "", "telegram": "", "avito_url": ""},
            "seo": {},
        }
        _, _, page, _ = self.make_site(data)
        self.assertIn("Продаётся дом", page)
        self.assertIn("Цена по запросу", page)
        self.assertNotIn('id="about"', page)
        self.assertNotIn('id="advantages"', page)
        self.assertNotIn('id="gallery"', page)
        self.assertNotIn('id="location"', page)
        self.assertNotIn('id="terms"', page)
        self.assertNotIn('id="contacts"', page)
        self.assertNotIn("mobile-cta", page)
        self.assertNotIn("Фотографии дома", page)
        self.assertNotIn('class="nav"', page)

    def test_real_photos_gallery_lightbox_and_og(self):
        data = self.base_data()
        data["draft"] = False
        data["hero"]["image"] = "/images/hero.png"
        data["hero"]["image_alt"] = "Фасад дома"
        data["gallery"] = [
            {"image": "/images/one.png", "caption": "Гостиная <b>днём</b>"},
            {"image": "images/two.png", "caption": ""},
            {"image": "/images/missing.png", "caption": "Пропавшее фото"},
        ]
        images = {"hero.png": PNG_1PX, "one.png": PNG_1PX, "two.png": PNG_1PX}
        builder, result, page, out = self.make_site(data, images, site_url="https://example.test/dom/")
        self.assertEqual(result["gallery_count"], 2)
        self.assertEqual(len(builder.warnings), 1)
        self.assertIn("missing.png", builder.warnings[0])
        self.assertIn('src="images/hero.png"', page)
        self.assertNotIn("hero-placeholder", page)
        self.assertNotIn("gallery-placeholder", page)
        self.assertNotIn("gallery-note", page)
        self.assertIn("data-full=\"images/one.png\"", page)
        self.assertIn("data-full=\"images/two.png\"", page)
        self.assertNotIn("data-full=\"images/missing.png\"", page)
        self.assertIn("Гостиная &lt;b&gt;днём&lt;/b&gt;", page)
        self.assertIn('id="lightbox"', page)
        self.assertIn('class="hero-media__link"', page)
        self.assertIn('content="https://example.test/dom/images/hero.png"', page)
        self.assertTrue((out / "images" / "hero.png").is_file())
        self.assertTrue((out / "images" / "one.png").is_file())
        self.assertFalse((out / "images" / "missing.png").exists())

    def test_single_photo_hides_lightbox_arrows(self):
        data = self.base_data()
        data["draft"] = False
        data["gallery"] = [{"image": "/images/one.png", "caption": "Фасад"}]
        _, _, page, _ = self.make_site(data, {"one.png": PNG_1PX})
        self.assertIn('id="lightbox"', page)
        self.assertIn('class="lightbox__nav lightbox__nav--prev" aria-label="Предыдущее фото" hidden', page)
        self.assertIn('class="lightbox__nav lightbox__nav--next" aria-label="Следующее фото" hidden', page)
        # Без site_url OG-картинка не выводится, но relative-путь в галерее корректный.
        self.assertNotIn('property="og:image"', page)
        self.assertIn('data-full="images/one.png"', page)

    def test_avito_only_contact_and_price_note(self):
        data = self.base_data()
        data["draft"] = False
        data["gallery"] = []
        data["hero"]["image"] = ""
        data["hero"]["price"] = 0
        data["hero"]["price_note"] = "Торг уместен"
        data["contacts"].update(
            {"phone": "", "whatsapp": "", "telegram": "", "avito_url": "https://www.avito.ru/user/abc", "name": "", "role": ""}
        )
        _, _, page, _ = self.make_site(data)
        self.assertIn("Цена по запросу", page)
        self.assertNotIn("price-note", page)
        self.assertIn("https://www.avito.ru/user/abc", page)
        self.assertIn("Смотреть на Авито", page)
        self.assertNotIn("contact-panel", page)
        self.assertIn("contact-card contact-card--single", page)
        self.assertIn("mobile-cta", page)
        self.assertNotIn("tel:", page)

    def test_404_page_and_favicon_copied(self):
        _, _, _, out = self.make_site()
        not_found = (out / "404.html").read_text(encoding="utf-8")
        self.assertIn("Такой страницы нет", not_found)
        self.assertIn("noindex, nofollow", not_found)
        self.assertIn('href="./"', not_found)
        self.assertTrue((out / "assets" / "favicon.svg").is_file())

    def test_404_uses_site_base_path_for_subpath_hosting(self):
        _, _, _, out = self.make_site(site_url="https://username.github.io/dom/")
        not_found = (out / "404.html").read_text(encoding="utf-8")
        self.assertIn('href="/dom/"', not_found)
        self.assertIn('href="/dom/assets/styles.css"', not_found)
        self.assertIn('href="/dom/assets/favicon.svg"', not_found)
        self.assertNotIn('href="./assets', not_found)


if __name__ == "__main__":
    unittest.main()
