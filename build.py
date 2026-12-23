#!/usr/bin/env python3
"""Сборка статического сайта о продаже дома.

Скрипт читает content/site.json, изображения из images/ и статические файлы
из assets/, а затем собирает готовый сайт в _site/. Используется только
стандартная библиотека Python — никаких зависимостей и npm не нужно.

Запуск:
    python build.py
    python build.py --site-url https://username.github.io/dom/
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent
DEFAULT_CONTENT = ROOT / "content" / "site.json"
DEFAULT_OUT = ROOT / "_site"
DEFAULT_ASSETS = ROOT / "assets"
DEFAULT_IMAGES = ROOT / "images"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
STATUSES = {
    "for_sale": {"label": "Продаётся", "class": "sale", "availability": "https://schema.org/InStock"},
    "reserved": {"label": "Забронирован", "class": "reserved", "availability": "https://schema.org/LimitedAvailability"},
    "sold": {"label": "Продан", "class": "sold", "availability": "https://schema.org/SoldOut"},
}

MAP_HOSTS = (
    "yandex.ru", "yandex.com", "yandex.by", "yandex.kz", "yandex.ua",
    "maps.app.goo.gl", "goo.gl", "google.com", "maps.google.com",
    "2gis.ru", "2gis.com", "2gis.kz", "openstreetmap.org", "osm.org",
)
AVITO_HOSTS = ("avito.ru",)
WHATSAPP_HOSTS = ("wa.me", "whatsapp.com", "api.whatsapp.com")
TELEGRAM_HOSTS = ("t.me", "telegram.me", "telegram.dog")

# ---------------------------------------------------------------------------
# Небольшие текстовые утилиты
# ---------------------------------------------------------------------------


def text(value: object) -> str:
    """Безопасно привести значение к обрезанной строке."""
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value).strip()


def e(value: object) -> str:
    """Экранировать значение для HTML."""
    return html.escape(text(value), quote=True)


def as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: object) -> list:
    return value if isinstance(value, list) else []


def clean_list(value: object) -> list[str]:
    result: list[str] = []
    for item in as_list(value):
        s = text(item)
        if s:
            result.append(s)
    return result


def paragraphs(value: object) -> list[str]:
    raw = text(value).replace("\r\n", "\n").replace("\r", "\n")
    if not raw:
        return []
    parts = re.split(r"\n\s*\n+", raw)
    return [re.sub(r"[ \t]*\n[ \t]*", " ", p).strip() for p in parts if p.strip()]


def shorten(value: str, limit: int) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) <= limit:
        return value
    cut = value[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,.;:—-")
    return (cut or value[: limit - 1]).rstrip() + "…"


def format_price(value: float | None) -> str | None:
    if value is None:
        return None
    number = int(round(value))
    groups = f"{number:,}".replace(",", "\u202f")
    return f"{groups}\u00a0₽"


def photos_label(n: int) -> str:
    return f"{n} фото"


# ---------------------------------------------------------------------------
# Ссылки, телефоны и изображения
# ---------------------------------------------------------------------------


def normalize_http_url(raw: object, allowed_hosts: tuple[str, ...] | None = None) -> str | None:
    """Вернуть безопасный http(s)-URL или None.

    Разрешены только http/https, без логина/пароля в адресе. При необходимости
    разрешается добавить https:// к ссылке без схемы.
    """
    s = text(raw)
    if not s:
        return None
    if s.startswith("//"):
        s = "https:" + s
    elif not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", s):
        s = "https://" + s.lstrip("/")
    try:
        parts = urlsplit(s)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or parts.username is not None or parts.password is not None:
        return None
    if allowed_hosts and not any(host == h or host.endswith("." + h) for h in allowed_hosts):
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    path = quote(parts.path or "/", safe="/:@!$&'()*+,;=-._~%")
    query = quote(parts.query, safe="=&?/:;+,%@!$'()*[]-._~")
    return urlunsplit((scheme, netloc, path, query, ""))


def normalize_phone_digits(raw: object) -> str | None:
    digits = re.sub(r"\D", "", text(raw))
    if not digits:
        return None
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    if not (10 <= len(digits) <= 15):
        return None
    return digits


def tel_href(raw: object) -> str | None:
    digits = normalize_phone_digits(raw)
    return f"tel:+{digits}" if digits else None


def whatsapp_href(raw: object) -> str | None:
    s = text(raw)
    if not s:
        return None
    if re.search(r"(wa\.me|whatsapp\.com|^https?://|^//)", s, re.I) or re.match(r"^[\w.-]+\.[a-z]{2,}/", s, re.I):
        return normalize_http_url(s, WHATSAPP_HOSTS)
    digits = normalize_phone_digits(s)
    return f"https://wa.me/{digits}" if digits else None


def telegram_href(raw: object) -> str | None:
    s = text(raw)
    if not s:
        return None
    if re.search(r"(t\.me|telegram\.me|telegram\.dog|^https?://|^//)", s, re.I) or re.match(r"^[\w.-]+\.[a-z]{2,}/", s, re.I):
        return normalize_http_url(s, TELEGRAM_HOSTS)
    username = s.lstrip("@").strip("/")
    if re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
        return f"https://t.me/{username}"
    return None


def avito_href(raw: object) -> str | None:
    return normalize_http_url(raw, AVITO_HOSTS)


def initials(name: str) -> str:
    parts = [p for p in re.split(r"\s+", name.strip()) if p]
    if not parts:
        return "•"
    first = parts[0][0]
    return first.upper() if first.isalpha() else "•"


def resolve_site_url(explicit: str | None = None) -> str | None:
    """Определить публичный адрес сайта для canonical и Open Graph."""
    raw = text(explicit or os.environ.get("SITE_URL") or "")
    if raw:
        normalized = normalize_http_url(raw)
        if normalized:
            return normalized if normalized.endswith("/") else normalized + "/"
    repo = text(os.environ.get("GITHUB_REPOSITORY"))
    if "/" in repo:
        owner, name = repo.split("/", 1)
        if name.lower() == f"{owner}.github.io".lower():
            return f"https://{owner}.github.io/"
        return f"https://{owner}.github.io/{name}/"
    return None


# ---------------------------------------------------------------------------
# Иконки и декоративные SVG
# ---------------------------------------------------------------------------

ICONS = {
    "house": '<g fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.7 12 3l9 7.7"/><path d="M5.6 9.6V21h12.8V9.6"/><path d="M9.6 21v-6.2h4.8V21"/></g>',
    "phone": '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.79 19.79 0 0 1 2.12 4.18 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92z"/></g>',
    "whatsapp": '<path fill="currentColor" d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 0 1-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 0 1-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 0 1 2.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0 0 12.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 0 0 5.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 0 0-3.48-8.413z"/>',
    "telegram": '<path fill="currentColor" d="M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z"/>',
    "arrow": '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></g>',
    "arrow-up-right": '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M7 17 17 7"/><path d="M8 7h9v9"/></g>',
    "pin": '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></g>',
    "check": '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m20 6-11 11-5-5"/></g>',
    "close": '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></g>',
    "chevron-left": '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6"/></g>',
    "chevron-right": '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></g>',
    "expand": '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M16 3h3a2 2 0 0 1 2 2v3"/><path d="M21 16v3a2 2 0 0 1-2 2h-3"/><path d="M8 21H5a2 2 0 0 1-2-2v-3"/></g>',
    "gallery": '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></g>',
    "clock": '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></g>',
}


def icon(name: str, cls: str = "icon") -> str:
    return f'<svg class="{cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">{ICONS[name]}</svg>'


def hero_placeholder_svg(draft: bool) -> str:
    hint = (
        '<text x="36" y="148" font-family="Arial, Helvetica, sans-serif" font-size="14" fill="#5f6d65">Загрузите в админке</text>'
        if draft
        else ""
    )
    return f'''<svg class="hero-placeholder__art" viewBox="0 0 480 560" preserveAspectRatio="xMidYMid slice" role="img" aria-label="Иллюстрация дома — место для главного фото">
  <defs>
    <linearGradient id="hero-ph-bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#ede4d6"/>
      <stop offset="1" stop-color="#dfd2be"/>
    </linearGradient>
  </defs>
  <rect width="480" height="560" fill="url(#hero-ph-bg)"/>
  <circle cx="386" cy="102" r="70" fill="#d98a63"/>
  <circle cx="386" cy="102" r="92" fill="none" stroke="#d98a63" stroke-opacity=".35" stroke-width="1.5"/>
  <path d="M0 436 C 80 396 168 422 258 404 C 350 386 428 402 480 382 L480 560 L0 560Z" fill="#c8d3c6"/>
  <path d="M0 486 C 120 452 232 480 336 462 C 396 452 446 454 480 448 L480 560 L0 560Z" fill="#b3c2b4"/>
  <g>
    <rect x="54" y="372" width="10" height="86" rx="4" fill="#7a6652"/>
    <circle cx="59" cy="348" r="38" fill="#7f9a86"/>
    <circle cx="34" cy="374" r="24" fill="#90a994"/>
    <circle cx="84" cy="376" r="22" fill="#738f7b"/>
    <rect x="424" y="384" width="9" height="72" rx="4" fill="#7a6652"/>
    <circle cx="428" cy="360" r="34" fill="#86a18d"/>
    <circle cx="450" cy="386" r="20" fill="#76927e"/>
  </g>
  <rect x="318" y="206" width="28" height="72" fill="#b96242"/>
  <rect x="312" y="200" width="40" height="10" rx="2" fill="#8f4c35"/>
  <polygon points="66,304 240,180 414,304" fill="#2f5b4e"/>
  <polygon points="66,304 240,180 414,304" fill="none" stroke="#23453b" stroke-width="3" stroke-linejoin="round"/>
  <rect x="104" y="300" width="272" height="172" fill="#f8f3e8"/>
  <rect x="104" y="300" width="272" height="172" fill="none" stroke="#d8cdbd" stroke-width="1.5"/>
  <circle cx="240" cy="268" r="15" fill="#ede4d6" stroke="#23453b" stroke-width="3"/>
  <rect x="128" y="332" width="56" height="58" rx="2" fill="#284a40"/>
  <rect x="128" y="332" width="56" height="58" rx="2" fill="none" stroke="#f8f3e8" stroke-width="4"/>
  <path d="M156 332v58M128 361h56" stroke="#f8f3e8" stroke-width="3"/>
  <rect x="296" y="332" width="56" height="58" rx="2" fill="#284a40"/>
  <rect x="296" y="332" width="56" height="58" rx="2" fill="none" stroke="#f8f3e8" stroke-width="4"/>
  <path d="M324 332v58M296 361h56" stroke="#f8f3e8" stroke-width="3"/>
  <rect x="206" y="376" width="60" height="96" rx="3" fill="#c86f4b"/>
  <rect x="214" y="384" width="44" height="38" rx="2" fill="#284a40" opacity=".72"/>
  <circle cx="256" cy="430" r="3" fill="#f3e2c8"/>
  <rect x="196" y="472" width="80" height="8" rx="2" fill="#23453b"/>
  <rect x="186" y="480" width="100" height="7" rx="2" fill="#2f5b4e"/>
  <g fill="none" stroke="#23453b" stroke-width="1.6" stroke-linecap="round" opacity=".55">
    <path d="M32 506h34M386 500h44M358 516h22"/>
  </g>
  <text x="36" y="78" font-family="Arial, Helvetica, sans-serif" font-size="12" font-weight="700" letter-spacing="2.6" fill="#2f5b4e">ГЛАВНОЕ ФОТО</text>
  <text x="36" y="118" font-family="Georgia, 'Times New Roman', serif" font-size="32" fill="#1c2923">Фото фасада</text>
  {hint}
</svg>'''


PLACEHOLDER_LABELS = [
    ("Фасад", "wide"),
    ("Гостиная", "tall"),
    ("Кухня", "square"),
    ("Спальня", "tall"),
    ("Терраса", "wide"),
    ("Участок", "square"),
]


# ---------------------------------------------------------------------------
# Сборщик сайта
# ---------------------------------------------------------------------------


class SiteBuilder:
    def __init__(
        self,
        content_path: Path | str = DEFAULT_CONTENT,
        out_dir: Path | str = DEFAULT_OUT,
        assets_dir: Path | str = DEFAULT_ASSETS,
        images_dir: Path | str = DEFAULT_IMAGES,
        site_url: str | None = None,
        year: int | None = None,
    ) -> None:
        self.content_path = Path(content_path)
        self.out_dir = Path(out_dir)
        self.assets_dir = Path(assets_dir)
        self.images_dir = Path(images_dir)
        self.site_url = resolve_site_url(site_url)
        self.year = year or datetime.now(timezone.utc).year
        self.warnings: list[str] = []
        self.data: dict = {}
        self._prepare()

    # -- подготовка данных -------------------------------------------------

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def _load(self) -> dict:
        try:
            raw = self.content_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise SystemExit(f"Не удалось прочитать {self.content_path}: {exc}") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SystemExit(
                f"Ошибка в JSON-файле {self.content_path}: строка {exc.lineno}, столбец {exc.colno} — {exc.msg}"
            ) from exc
        if not isinstance(data, dict):
            raise SystemExit(f"Файл {self.content_path} должен содержать JSON-объект.")
        return data

    def _resolve_image(self, raw: object) -> dict | None:
        if isinstance(raw, dict):
            raw = raw.get("image")
        s = text(raw)
        if not s:
            return None
        cleaned = s.split("#", 1)[0].split("?", 1)[0].replace("\\", "/").rstrip("/")
        name = unquote(cleaned.rsplit("/", 1)[-1])
        if not name:
            return None
        if Path(name).suffix.lower() not in IMAGE_EXTS:
            self.warn(f"Файл «{name}» пропущен: разрешены только JPG, PNG и WebP.")
            return None
        path = self.images_dir / Path(name).name
        if not path.is_file():
            self.warn(f"Изображение «{name}» не найдено в папке images/ — оно не будет показано.")
            return None
        return {"path": path, "rel": "images/" + quote(Path(name).name), "name": Path(name).name}

    def _parse_price(self, raw: object) -> float | None:
        if raw is None or raw == "" or isinstance(raw, bool):
            return None
        if isinstance(raw, (int, float)):
            value = float(raw)
        else:
            s = text(raw).replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace(",", ".")
            try:
                value = float(s)
            except ValueError:
                self.warn(f"Цена «{raw}» не распознана — на сайте будет «Цена по запросу».")
                return None
        if value <= 0:
            return None
        return value

    def _prepare(self) -> None:
        self.data = self._load()
        d = self.data

        self.is_draft = bool(d.get("draft", False))
        raw_status = text(d.get("status")) or "for_sale"
        if raw_status not in STATUSES:
            self.warn(f"Неизвестный статус «{raw_status}» — используется «Продаётся».")
            raw_status = "for_sale"
        self.status_key = raw_status
        self.status = STATUSES[raw_status]
        self.sold_mode = raw_status == "sold"
        self.brand = text(d.get("brand")) or "Дом на продажу"

        # Первый экран
        hero = as_dict(d.get("hero"))
        price_value = self._parse_price(hero.get("price"))
        hero_image = self._resolve_image(hero.get("image"))
        hero_title = text(hero.get("title")) or "Продаётся дом"
        self.hero = {
            "badge": text(hero.get("badge")),
            "title": hero_title,
            "lead": text(hero.get("lead")),
            "price": price_value,
            "price_text": format_price(price_value) or "Цена по запросу",
            "price_note": text(hero.get("price_note")),
            "image": hero_image,
            "image_alt": text(hero.get("image_alt")) or "Фото дома",
        }

        # Главные факты
        facts: list[dict] = []
        for item in as_list(d.get("facts")):
            if not isinstance(item, dict):
                continue
            value, label = text(item.get("value")), text(item.get("label"))
            if value and label:
                facts.append({"value": value, "label": label})
        self.facts = facts[:4]

        # О доме
        about_raw = as_dict(d.get("about"))
        about_paras = paragraphs(about_raw.get("text"))
        specs: list[dict] = []
        for item in as_list(about_raw.get("specs")):
            if not isinstance(item, dict):
                continue
            name, value = text(item.get("name")), text(item.get("value"))
            if name and value:
                specs.append({"name": name, "value": value})
        self.about = None
        if about_paras or specs:
            self.about = {
                "title": text(about_raw.get("title")) or "О доме",
                "paragraphs": about_paras,
                "specs": specs,
            }

        # Преимущества
        adv_raw = as_dict(d.get("advantages"))
        adv_items: list[dict] = []
        for item in as_list(adv_raw.get("items")):
            if not isinstance(item, dict):
                continue
            title, body = text(item.get("title")), text(item.get("text"))
            if title or body:
                adv_items.append({"title": title, "text": body})
        self.advantages = None
        if adv_items:
            self.advantages = {
                "title": text(adv_raw.get("title")) or "Почему этот дом стоит посмотреть",
                "items": adv_items,
            }

        # Галерея
        gallery_items: list[dict] = []
        for raw_item in as_list(d.get("gallery")):
            raw_image = raw_item.get("image") if isinstance(raw_item, dict) else raw_item
            caption = text(raw_item.get("caption")) if isinstance(raw_item, dict) else ""
            image = self._resolve_image(raw_image)
            if not image:
                continue
            gallery_items.append(
                {
                    "rel": image["rel"],
                    "caption": caption,
                    "alt": caption or f"Фото дома — {len(gallery_items) + 1}",
                }
            )
        placeholders: list[dict] = []
        if not gallery_items and self.is_draft:
            placeholders = [
                {"label": label, "shape": shape, "tone": idx % 4}
                for idx, (label, shape) in enumerate(PLACEHOLDER_LABELS)
            ]
        self.gallery_items = gallery_items
        self.gallery_placeholders = placeholders
        self.gallery = None
        if gallery_items or placeholders:
            self.gallery = {"items": gallery_items, "placeholders": placeholders}

        # Расположение
        loc_raw = as_dict(d.get("location"))
        loc_paras = paragraphs(loc_raw.get("text"))
        landmarks = clean_list(loc_raw.get("landmarks"))
        show_address = loc_raw.get("show_exact_address") is True
        # Приватность: адрес не используется вовсе, если переключатель выключен.
        address = text(loc_raw.get("address")) if show_address else ""
        raw_map = loc_raw.get("map_url")
        map_url = normalize_http_url(raw_map, MAP_HOSTS)
        if text(raw_map) and not map_url:
            self.warn("Ссылка на карту не распознана или ведёт не на картографический сервис — кнопка скрыта.")
        loc_district = text(loc_raw.get("district"))
        self.location = None
        if loc_district or loc_paras or landmarks or address or map_url:
            self.location = {
                "title": text(loc_raw.get("title")) or "Расположение",
                "district": loc_district,
                "paragraphs": loc_paras,
                "landmarks": landmarks,
                "address": address,
                "map_url": map_url,
            }

        # Условия
        terms_raw = as_dict(d.get("terms"))
        terms_tags = clean_list(terms_raw.get("tags"))
        terms_paras = paragraphs(terms_raw.get("text"))
        self.terms = None
        if terms_tags or terms_paras:
            self.terms = {
                "title": text(terms_raw.get("title")) or "Условия продажи",
                "tags": terms_tags,
                "paragraphs": terms_paras,
            }

        # Контакты
        c = as_dict(d.get("contacts"))
        raw_phone = text(c.get("phone"))
        phone_h = tel_href(raw_phone)
        if raw_phone and not phone_h:
            self.warn("Телефон не распознан — кнопка звонка скрыта.")
        raw_wa = text(c.get("whatsapp"))
        wa_h = whatsapp_href(raw_wa)
        if raw_wa and not wa_h:
            self.warn("WhatsApp не распознан — кнопка WhatsApp скрыта.")
        raw_tg = text(c.get("telegram"))
        tg_h = telegram_href(raw_tg)
        if raw_tg and not tg_h:
            self.warn("Telegram не распознан — кнопка Telegram скрыта.")
        raw_avito = text(c.get("avito_url"))
        avito_h = avito_href(raw_avito)
        if raw_avito and not avito_h:
            self.warn("Ссылка на Авито не распознана или ведёт не на avito.ru — кнопка скрыта.")
        self.contacts = {
            "heading": text(c.get("heading")) or "Готовы посмотреть дом?",
            "text": text(c.get("text")),
            "name": text(c.get("name")),
            "role": text(c.get("role")),
            "phone_display": raw_phone if phone_h else "",
            "phone_href": phone_h,
            "wa_href": wa_h,
            "tg_href": tg_h,
            "avito_href": avito_h,
            "initial": initials(text(c.get("name"))),
        }
        self.has_channels = any([phone_h, wa_h, tg_h, avito_h])
        self.contacts_visible = self.sold_mode or self.has_channels

        # Нумерация разделов и навигация
        self.section_ids: list[str] = []
        for sid in ("about", "advantages", "gallery", "location", "terms"):
            if getattr(self, sid):
                self.section_ids.append(sid)
        if self.contacts_visible:
            self.section_ids.append("contacts")
        self.numbers = {sid: idx + 1 for idx, sid in enumerate(self.section_ids)}
        nav_defs = [
            ("about", "О доме"),
            ("gallery", "Фото"),
            ("location", "Расположение"),
            ("terms", "Условия"),
            ("contacts", "Контакты"),
        ]
        self.nav_links = [
            (sid, label)
            for sid, label in nav_defs
            if sid in self.numbers and not (sid == "contacts" and self.sold_mode)
        ]

        # SEO
        seo = as_dict(d.get("seo"))
        seo_title = text(seo.get("title"))
        if seo_title:
            self.page_title = seo_title
        elif self.brand.lower() in self.hero["title"].lower():
            self.page_title = self.hero["title"]
        else:
            self.page_title = f"{self.hero['title']} — {self.brand}"
        seo_desc = text(seo.get("description"))
        if not seo_desc:
            seo_desc = self.hero["lead"]
        if not seo_desc and self.about and self.about["paragraphs"]:
            seo_desc = self.about["paragraphs"][0]
        if not seo_desc:
            seo_desc = "Объявление о продаже дома."
        self.meta_description = shorten(seo_desc, 180)

        self.og_image = None
        if self.site_url:
            if hero_image:
                self.og_image = self.site_url + hero_image["rel"]
            elif gallery_items:
                self.og_image = self.site_url + gallery_items[0]["rel"]

        # Каналы связи для кнопок
        self.channels: list[dict] = []
        if phone_h:
            self.channels.append(
                {"key": "phone", "href": phone_h, "label": "Позвонить", "short": "Позвонить", "icon": "phone", "external": False}
            )
        if wa_h:
            self.channels.append(
                {"key": "whatsapp", "href": wa_h, "label": "WhatsApp", "short": "WhatsApp", "icon": "whatsapp", "external": True}
            )
        if tg_h:
            self.channels.append(
                {"key": "telegram", "href": tg_h, "label": "Telegram", "short": "Telegram", "icon": "telegram", "external": True}
            )
        if avito_h:
            self.channels.append(
                {"key": "avito", "href": avito_h, "label": "Смотреть на Авито", "short": "Авито", "icon": "arrow-up-right", "external": True}
            )

    # -- вспомогательные фрагменты ----------------------------------------

    def kicker(self, section_id: str, label: str, light: bool = False) -> str:
        number = self.numbers.get(section_id, 0)
        cls = "kicker kicker--light" if light else "kicker"
        return (
            f'<p class="{cls}"><span class="kicker__num">{number:02d}</span>'
            f'<span class="kicker__line" aria-hidden="true"></span>{e(label)}</p>'
        )

    def _channel_attrs(self, channel: dict) -> str:
        extra = ' target="_blank" rel="noopener noreferrer"' if channel["external"] else ""
        return f'href="{e(channel["href"])}"{extra}'

    def _anchor_btn(self, channel: dict, cls: str, label: str | None = None, icon_cls: str = "icon") -> str:
        return (
            f'<a class="btn {cls}" {self._channel_attrs(channel)}>'
            f'{icon(channel["icon"], icon_cls)}<span>{e(label or channel["label"])}</span></a>'
        )

    def _hero_actions(self) -> str:
        if self.sold_mode:
            return ""
        primary_keys = [c for c in self.channels if c["key"] in ("phone", "whatsapp", "telegram")]
        if not primary_keys:
            primary_keys = [c for c in self.channels if c["key"] == "avito"]
        if not primary_keys:
            return ""
        buttons: list[str] = []
        for idx, channel in enumerate(primary_keys[:3]):
            cls = "btn--primary" if idx == 0 else "btn--ghost"
            label = channel["label"]
            if channel["key"] == "whatsapp" and idx == 0:
                label = "Написать в WhatsApp"
            elif channel["key"] == "telegram" and idx == 0:
                label = "Написать в Telegram"
            buttons.append(self._anchor_btn(channel, f"btn--lg {cls}", label))
        return f'<div class="hero-actions">{"".join(buttons)}</div>'

    def _contact_actions(self) -> str:
        if not self.channels:
            return ""
        buttons: list[str] = []
        for idx, channel in enumerate(self.channels):
            cls = "btn--light" if idx == 0 else "btn--outline-light"
            buttons.append(self._anchor_btn(channel, cls))
        return f'<div class="contact-actions">{"".join(buttons)}</div>'

    def _mobile_cta(self) -> str:
        if self.sold_mode or not self.channels:
            return ""
        chosen = self.channels[:2]
        buttons: list[str] = []
        for idx, channel in enumerate(chosen):
            cls = "btn--primary" if idx == 0 else "btn--ghost"
            buttons.append(self._anchor_btn(channel, f"btn--mobile {cls}", channel["short"]))
        return (
            '<div class="mobile-cta" aria-label="Быстрая связь">'
            f'<div class="mobile-cta__inner">{"".join(buttons)}</div>'
            "</div>"
        )

    # -- рендер страницы ---------------------------------------------------

    def _render_head(self) -> str:
        robots = "noindex, nofollow" if self.is_draft else "index, follow"
        head: list[str] = [
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{e(self.page_title)}</title>",
            f'<meta name="description" content="{e(self.meta_description)}">',
            f'<meta name="robots" content="{robots}">',
            '<meta name="theme-color" content="#f5f1e8">',
            '<meta property="og:type" content="website">',
            '<meta property="og:locale" content="ru_RU">',
            f'<meta property="og:site_name" content="{e(self.brand)}">',
            f'<meta property="og:title" content="{e(self.page_title)}">',
            f'<meta property="og:description" content="{e(self.meta_description)}">',
        ]
        if self.site_url:
            head.append(f'<link rel="canonical" href="{e(self.site_url)}">')
            head.append(f'<meta property="og:url" content="{e(self.site_url)}">')
        if self.og_image:
            head.append(f'<meta property="og:image" content="{e(self.og_image)}">')
            head.append('<meta name="twitter:card" content="summary_large_image">')
            head.append(f'<meta name="twitter:image" content="{e(self.og_image)}">')
        else:
            head.append('<meta name="twitter:card" content="summary">')
        head.extend(
            [
                '<link rel="icon" href="assets/favicon.svg" type="image/svg+xml">',
                '<link rel="stylesheet" href="assets/styles.css">',
            ]
        )

        # Микроразметка для поисковиков
        ld: dict = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": self.page_title,
            "description": self.meta_description,
            "category": "Дом на продажу",
        }
        if self.site_url:
            ld["url"] = self.site_url
            images: list[str] = []
            if self.hero["image"]:
                images.append(self.site_url + self.hero["image"]["rel"])
            for item in self.gallery_items:
                url = self.site_url + item["rel"]
                if url not in images:
                    images.append(url)
            if images:
                ld["image"] = images[:6]
        if self.hero["price"] is not None:
            offer: dict = {
                "@type": "Offer",
                "price": int(round(self.hero["price"])),
                "priceCurrency": "RUB",
                "availability": self.status["availability"],
            }
            if self.site_url:
                offer["url"] = self.site_url
            ld["offers"] = offer
        ld_json = json.dumps(ld, ensure_ascii=False, indent=2).replace("</", "<\\/")
        head.append(f'<script type="application/ld+json">\n{ld_json}\n</script>')
        return "\n  ".join(head)

    def _render_demo_bar(self) -> str:
        if not self.is_draft:
            return ""
        return (
            '<div class="demo-bar" role="status">'
            '<div class="container demo-bar__inner">'
            "<strong>Демо-режим.</strong>"
            " Тексты и цена на странице — пример. Замените их в админке и снимите галочку «Черновик»."
            "</div></div>"
        )

    def _render_header(self) -> str:
        nav_html = "".join(f'<a href="#{sid}">{e(label)}</a>' for sid, label in self.nav_links)
        if self.sold_mode:
            header_extra = (
                f'<span class="status-chip status-chip--{self.status["class"]} header-status">'
                f'<span class="status-dot"></span>{e(self.status["label"])}</span>'
            )
        elif self.contacts["phone_href"]:
            header_extra = (
                f'<a class="btn btn--primary btn--small header-phone" href="{e(self.contacts["phone_href"])}">'
                f'{icon("phone")}<span>Позвонить</span></a>'
            )
        elif self.contacts_visible and self.channels:
            header_extra = (
                '<a class="btn btn--primary btn--small header-phone" href="#contacts">'
                f'{icon("phone")}<span>Связаться</span></a>'
            )
        else:
            header_extra = ""

        toggle = ""
        mobile_nav = ""
        if self.nav_links:
            toggle = (
                '<button type="button" class="nav-toggle" aria-expanded="false" '
                'aria-controls="mobile-nav" aria-label="Открыть меню">'
                "<span></span><span></span><span></span></button>"
            )
            links = "".join(
                f'<a class="mobile-nav__link" href="#{sid}">{e(label)}</a>' for sid, label in self.nav_links
            )
            mobile_action = ""
            if not self.sold_mode and self.channels:
                first = self.channels[0]
                mobile_action = self._anchor_btn(first, "btn--primary mobile-nav__cta", first["short"])
            mobile_nav = (
                '<nav class="mobile-nav" id="mobile-nav" aria-label="Мобильная навигация" hidden>'
                f'<div class="container mobile-nav__inner">{links}{mobile_action}</div>'
                "</nav>"
            )

        nav_block = f'<nav class="nav" aria-label="Основная навигация">{nav_html}</nav>' if self.nav_links else ""
        return f'''<header class="site-header" id="top">
    <div class="container header-inner">
      <a class="brand" href="#top" aria-label="{e(self.brand)} — в начало страницы">
        <span class="brand__mark" aria-hidden="true">{icon("house", "icon brand__icon")}</span>
        <span class="brand__text"><span class="brand__name">{e(self.brand)}</span><span class="brand__note">продажа дома</span></span>
      </a>
      {nav_block}
      <div class="header-actions">{header_extra}{toggle}</div>
    </div>
    {mobile_nav}
  </header>'''

    def _render_hero(self) -> str:
        h = self.hero
        badge_html = (
            f'<p class="hero-eyebrow"><span class="hero-eyebrow__dot" aria-hidden="true"></span>{e(h["badge"])}</p>'
            if h["badge"]
            else '<p class="hero-eyebrow"><span class="hero-eyebrow__dot" aria-hidden="true"></span>Частное объявление</p>'
        )
        top_badge = (
            '<div class="hero-topline">'
            f'{badge_html}'
            f'<span class="status-chip status-chip--{self.status["class"]}"><span class="status-dot"></span>{e(self.status["label"])}</span>'
            "</div>"
        )

        lead_html = f'<p class="hero-lead">{e(h["lead"])}</p>' if h["lead"] else ""
        price_note = ""
        if h["price"] is not None and h["price_note"]:
            price_note = f'<span class="price-note">{e(h["price_note"])}</span>'
        price_block = (
            '<div class="price-block">'
            '<span class="price-block__label">Цена</span>'
            f'<div class="price-row"><strong class="price">{e(h["price_text"])}</strong>{price_note}</div>'
            "</div>"
        )

        seller_inline = ""
        if not self.sold_mode and self.contacts["name"]:
            role = self.contacts["role"] or "Продавец"
            seller_inline = (
                '<div class="seller-inline">'
                f'<span class="avatar" aria-hidden="true">{e(self.contacts["initial"])}</span>'
                f'<span class="seller-inline__text"><strong>{e(self.contacts["name"])}</strong><span>{e(role)}</span></span>'
                "</div>"
            )

        if h["image"]:
            media = (
                f'<img class="hero-media__img" src="{e(h["image"]["rel"])}" alt="{e(h["image_alt"])}" '
                'fetchpriority="high" decoding="async">'
            )
        else:
            media = f'<div class="hero-placeholder">{hero_placeholder_svg(self.is_draft)}</div>'

        gallery_link = ""
        if self.gallery_items:
            gallery_link = (
                f'<a class="hero-media__link" href="#gallery">{icon("gallery")}'
                f'<span>{photos_label(len(self.gallery_items))}</span></a>'
            )

        facts_html = self._render_facts()

        return f'''<section class="hero" aria-labelledby="hero-title">
    <div class="container">
      <div class="hero-grid">
        <div class="hero-copy">
          {top_badge}
          <h1 id="hero-title">{e(h["title"])}</h1>
          {lead_html}
          {price_block}
          {self._hero_actions()}
          {seller_inline}
        </div>
        <div class="hero-visual" data-reveal>
          <div class="hero-media">
            {media}
            {gallery_link}
          </div>
        </div>
      </div>
      {facts_html}
    </div>
  </section>'''

    def _render_facts(self) -> str:
        if not self.facts:
            return ""
        # DOM-порядок dt → dd; визуально значение стоит над подписью благодаря column-reverse в CSS.
        cells = "".join(
            f'<div class="fact"><dt class="fact__label">{e(item["label"])}</dt><dd class="fact__value">{e(item["value"])}</dd></div>'
            for item in self.facts
        )
        return f'<dl class="facts" data-reveal>{cells}</dl>'

    def _render_about(self) -> str:
        if not self.about:
            return ""
        info = self.about
        text_html = "".join(f"<p>{e(p)}</p>" for p in info["paragraphs"])
        head_text = f'<div class="section-head__aside">{text_html}</div>' if text_html else ""
        specs_html = ""
        if info["specs"]:
            rows = "".join(
                f'<div class="spec"><dt>{e(item["name"])}</dt><dd>{e(item["value"])}</dd></div>'
                for item in info["specs"]
            )
            specs_html = f'<dl class="specs" data-reveal>{rows}</dl>'
        grid_cls = "section-head" if head_text else "section-head section-head--single"
        return f'''<section class="section section--alt" id="about" aria-labelledby="about-title">
    <div class="container">
      <div class="{grid_cls}">
        <div class="section-head__main">
          {self.kicker("about", "О доме")}
          <h2 id="about-title">{e(info["title"])}</h2>
        </div>
        {head_text}
      </div>
      {specs_html}
    </div>
  </section>'''

    def _render_advantages(self) -> str:
        if not self.advantages:
            return ""
        info = self.advantages
        count = len(info["items"])
        cards = []
        for idx, item in enumerate(info["items"], start=1):
            body = f'<p>{e(item["text"])}</p>' if item["text"] else ""
            title = f'<h3>{e(item["title"])}</h3>' if item["title"] else ""
            cards.append(
                f'<article class="advantage" data-reveal><span class="advantage__num" aria-hidden="true">{idx:02d}</span>'
                f"{title}{body}</article>"
            )
        return f'''<section class="section advantages" id="advantages" aria-labelledby="advantages-title">
    <div class="container">
      <div class="section-head section-head--single">
        <div class="section-head__main">
          {self.kicker("advantages", "Преимущества")}
          <h2 id="advantages-title">{e(info["title"])}</h2>
        </div>
      </div>
      <div class="advantages-grid" data-count="{count}">
        {"".join(cards)}
      </div>
    </div>
  </section>'''

    def _render_gallery(self) -> str:
        if not self.gallery:
            return ""
        items = self.gallery["items"]
        placeholders = self.gallery["placeholders"]
        parts: list[str] = []
        if items:
            for idx, item in enumerate(items, start=1):
                caption = item["caption"]
                figcaption = f"<figcaption>{e(caption)}</figcaption>" if caption else ""
                parts.append(
                    '<figure class="gallery-card">'
                    f'<button type="button" class="gallery-item" data-lightbox data-full="{e(item["rel"])}" '
                    f'data-caption="{e(caption)}" data-alt="{e(item["alt"])}" '
                    f'aria-label="Открыть фото {idx}: {e(caption or "Фото дома")}">'
                    f'<img src="{e(item["rel"])}" alt="{e(item["alt"])}" loading="lazy" decoding="async">'
                    f'<span class="gallery-item__zoom" aria-hidden="true">{icon("expand")}</span>'
                    "</button>"
                    f"{figcaption}</figure>"
                )
        else:
            for idx, item in enumerate(placeholders):
                hint = '<span class="gallery-placeholder__hint">добавьте в админке</span>' if self.is_draft else ""
                parts.append(
                    '<figure class="gallery-card gallery-card--placeholder">'
                    f'<div class="gallery-placeholder gallery-placeholder--tone-{item["tone"]} gallery-placeholder--{item["shape"]}" '
                    f'role="img" aria-label="Здесь появится фото: {e(item["label"])}">'
                    '<span class="gallery-placeholder__kicker">Фото</span>'
                    f'<span class="gallery-placeholder__label">{e(item["label"])}</span>{hint}</div>'
                    "</figure>"
                )
        note = ""
        if placeholders:
            note = (
                '<p class="gallery-note">Пока здесь стоят заглушки. Загрузите фотографии в админке — '
                "они появятся в этом блоке и в просмотре по клику.</p>"
            )
        return f'''<section class="section section--alt gallery" id="gallery" aria-labelledby="gallery-title">
    <div class="container">
      <div class="section-head section-head--single">
        <div class="section-head__main">
          {self.kicker("gallery", "Фотографии")}
          <h2 id="gallery-title">Фотографии дома</h2>
        </div>
      </div>
      <div class="gallery-grid" data-count="{len(items) or len(placeholders)}">
        {"".join(parts)}
      </div>
      {note}
    </div>
  </section>'''

    def _render_location(self) -> str:
        if not self.location:
            return ""
        info = self.location
        paras = "".join(f"<p>{e(p)}</p>" for p in info["paragraphs"])
        address_html = ""
        if info["address"]:
            address_html = (
                '<div class="location-address"><span class="location-address__label">Точный адрес</span>'
                f'<strong>{e(info["address"])}</strong></div>'
            )
        map_btn = ""
        if info["map_url"]:
            map_btn = (
                f'<a class="btn btn--ghost location-map" href="{e(info["map_url"])}" target="_blank" rel="noopener noreferrer">'
                f'{icon("pin")}<span>Открыть на карте</span>{icon("arrow-up-right")}</a>'
            )
        landmark_items = "".join(
            f'<li><span class="nearby-dot" aria-hidden="true"></span><span>{e(item)}</span></li>'
            for item in info["landmarks"]
        )
        nearby = ""
        if landmark_items:
            nearby = (
                '<div class="nearby-card"><p class="nearby-card__title">Рядом с домом</p>'
                f'<ul class="nearby-list">{landmark_items}</ul></div>'
            )
        pin_html = ""
        if info["district"] or info["title"]:
            pin_html = (
                '<div class="location-pin">'
                f'<span class="location-pin__icon" aria-hidden="true">{icon("pin")}</span>'
                f'<span class="location-pin__text"><span class="location-pin__label">Расположение</span>'
                f'<strong>{e(info["district"] or info["title"])}</strong></span></div>'
            )
        return f'''<section class="section location" id="location" aria-labelledby="location-title">
    <div class="container">
      <div class="location-grid">
        <div class="location-copy" data-reveal>
          {self.kicker("location", "Расположение")}
          <h2 id="location-title">{e(info["title"])}</h2>
          <div class="location-copy__text">{paras}</div>
          {address_html}
          {map_btn}
        </div>
        <div class="location-visual" data-reveal>
          <svg class="location-art" viewBox="0 0 620 560" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
            <g fill="none" stroke="#8ea99b" stroke-width="1.5" opacity=".65">
              <path d="M-40 470 C 80 400 170 484 274 420 S 484 336 680 414"/>
              <path d="M-50 520 C 90 450 190 536 316 470 S 520 390 690 462"/>
              <path d="M-30 570 C 100 500 210 590 350 520 S 560 450 700 520"/>
              <path d="M-20 140 C 120 86 238 196 380 136 S 560 76 670 150"/>
              <path d="M-40 86 C 112 28 240 146 396 82 S 574 20 690 98"/>
              <path d="M120 570 C 180 452 292 404 352 300 S 420 140 546 56" stroke-dasharray="5 11"/>
            </g>
            <g fill="none" stroke="#6f8f7f" stroke-width="1.5" opacity=".6">
              <circle cx="474" cy="226" r="44"/>
              <circle cx="474" cy="226" r="74"/>
              <circle cx="474" cy="226" r="112"/>
            </g>
            <circle cx="474" cy="226" r="9" fill="#c86f4b"/>
            <circle cx="474" cy="226" r="19" fill="none" stroke="#c86f4b" stroke-width="2" opacity=".7"/>
          </svg>
          {pin_html}
          {nearby}
        </div>
      </div>
    </div>
  </section>'''

    def _render_terms(self) -> str:
        if not self.terms:
            return ""
        info = self.terms
        tags_html = ""
        if info["tags"]:
            items = "".join(f'<li>{icon("check", "icon tag-list__icon")}<span>{e(tag)}</span></li>' for tag in info["tags"])
            tags_html = f'<ul class="tag-list" aria-label="Коротко об условиях">{items}</ul>'
        copy_html = "".join(f"<p>{e(p)}</p>" for p in info["paragraphs"])
        copy_block = f'<div class="terms-copy" data-reveal>{copy_html}</div>' if copy_html else ""
        return f'''<section class="section section--alt terms" id="terms" aria-labelledby="terms-title">
    <div class="container">
      <div class="terms-grid{'' if copy_block else ' terms-grid--single'}">
        <div class="terms-head" data-reveal>
          {self.kicker("terms", "Условия")}
          <h2 id="terms-title">{e(info["title"])}</h2>
          {tags_html}
        </div>
        {copy_block}
      </div>
    </div>
  </section>'''

    def _render_contacts(self) -> str:
        if not self.contacts_visible:
            return ""
        if self.sold_mode:
            return f'''<section class="contact-section" id="contacts" aria-labelledby="sold-title">
    <div class="container">
      <div class="sold-card" data-reveal>
        <span class="status-chip status-chip--{self.status["class"]}"><span class="status-dot"></span>{e(self.status["label"])}</span>
        <h2 id="sold-title">Этот дом уже продан</h2>
        <p>Спасибо всем, кто интересовался этим домом. Объявление больше не активно.</p>
      </div>
    </div>
  </section>'''

        c = self.contacts
        lead = f'<p class="contact-copy">{e(c["text"])}</p>' if c["text"] else ""
        name_html = ""
        if c["name"]:
            role = c["role"] or "Продавец"
            name_html = (
                '<div class="contact-person">'
                f'<span class="avatar avatar--light" aria-hidden="true">{e(c["initial"])}</span>'
                f'<span class="contact-person__text"><strong>{e(c["name"])}</strong><span>{e(role)}</span></span>'
                "</div>"
            )
        phone_html = ""
        if c["phone_href"]:
            phone_html = (
                f'<a class="contact-phone" href="{e(c["phone_href"])}">{e(c["phone_display"])}</a>'
            )
        panel_inner = f"{name_html}{phone_html}"
        panel = ""
        if panel_inner:
            panel = f'<aside class="contact-panel" aria-label="Контактное лицо">{panel_inner}</aside>'
        card_cls = "contact-card" if panel else "contact-card contact-card--single"
        return f'''<section class="contact-section" id="contacts" aria-labelledby="contacts-title">
    <div class="container">
      <div class="{card_cls}" data-reveal>
        <div class="contact-glow" aria-hidden="true"></div>
        <div class="contact-copy-wrap">
          {self.kicker("contacts", "Контакты", light=True)}
          <h2 id="contacts-title">{e(c["heading"])}</h2>
          {lead}
          {self._contact_actions()}
        </div>
        {panel}
      </div>
    </div>
  </section>'''

    def _render_footer(self) -> str:
        return f'''<footer class="site-footer">
    <div class="container site-footer__inner">
      <div class="site-footer__brand">
        <span class="brand__mark brand__mark--small" aria-hidden="true">{icon("house", "icon brand__icon")}</span>
        <span>{e(self.brand)}</span>
      </div>
      <p class="site-footer__note">Информация на странице не является публичной офертой.</p>
      <p class="site-footer__copy">© {self.year} {e(self.brand)}</p>
    </div>
  </footer>'''

    def _render_lightbox(self) -> str:
        if not self.gallery_items:
            return ""
        multiple = len(self.gallery_items) > 1
        hidden = "" if multiple else " hidden"
        return f'''<dialog class="lightbox" id="lightbox" aria-label="Просмотр фотографий">
    <div class="lightbox__inner">
      <button type="button" class="lightbox__close" aria-label="Закрыть просмотр">{icon("close", "icon lightbox__icon")}</button>
      <button type="button" class="lightbox__nav lightbox__nav--prev" aria-label="Предыдущее фото"{hidden}>{icon("chevron-left", "icon lightbox__icon")}</button>
      <div class="lightbox__stage">
        <img class="lightbox__img" src="" alt="">
        <div class="lightbox__bar">
          <p class="lightbox__caption" id="lightbox-caption"></p>
          <span class="lightbox__counter" aria-live="polite"></span>
        </div>
      </div>
      <button type="button" class="lightbox__nav lightbox__nav--next" aria-label="Следующее фото"{hidden}>{icon("chevron-right", "icon lightbox__icon")}</button>
    </div>
  </dialog>'''

    def _render_page(self) -> str:
        body_classes = []
        if self.sold_mode:
            body_classes.append("is-sold")
        if not self.sold_mode and self.channels:
            body_classes.append("has-mobile-cta")
        body_class = f' class="{" ".join(body_classes)}"' if body_classes else ""
        main_sections = [
            self._render_hero(),
            self._render_about(),
            self._render_advantages(),
            self._render_gallery(),
            self._render_location(),
            self._render_terms(),
            self._render_contacts(),
        ]
        main_html = "\n".join(s for s in main_sections if s)
        return f'''<!doctype html>
<html lang="ru">
<head>
  {self._render_head()}
</head>
<body{body_class}>
  <a class="skip-link" href="#main">Перейти к содержанию</a>
  {self._render_demo_bar()}
  {self._render_header()}
  <main id="main">
    {main_html}
  </main>
  {self._render_footer()}
  {self._mobile_cta()}
  {self._render_lightbox()}
  <script src="assets/app.js" defer></script>
</body>
</html>
'''

    def _render_404(self) -> str:
        # На GitHub Pages 404.html открывается по любому несуществующему адресу,
        # поэтому пути к стилям и главной должны быть от корня сайта, а не от текущей «папки».
        base = "./"
        if self.site_url:
            base = urlsplit(self.site_url).path or "/"
            if not base.endswith("/"):
                base += "/"
        return f'''<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Страница не найдена — {e(self.brand)}</title>
  <meta name="robots" content="noindex, nofollow">
  <link rel="icon" href="{e(base)}assets/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="{e(base)}assets/styles.css">
</head>
<body class="not-found-page">
  <main class="not-found">
    <span class="brand__mark" aria-hidden="true">{icon("house", "icon brand__icon")}</span>
    <p class="kicker">Ошибка 404</p>
    <h1>Такой страницы нет</h1>
    <p>Возможно, ссылка устарела. Вернитесь на главную страницу — там всё об этом доме.</p>
    <a class="btn btn--primary" href="{e(base)}">На главную {icon("arrow")}</a>
  </main>
</body>
</html>
'''

    # -- запись результата -------------------------------------------------

    def build(self) -> dict:
        if not self.assets_dir.is_dir():
            raise SystemExit(f"Не найдена папка со стилями и скриптами: {self.assets_dir}")

        if self.out_dir.exists():
            shutil.rmtree(self.out_dir)
        self.out_dir.mkdir(parents=True)
        shutil.copytree(self.assets_dir, self.out_dir / "assets")

        # Копируем только разрешённые изображения — без служебных файлов.
        copied_images = 0
        if self.images_dir.is_dir():
            for file in sorted(self.images_dir.iterdir()):
                if file.is_file() and file.suffix.lower() in IMAGE_EXTS:
                    target_dir = self.out_dir / "images"
                    target_dir.mkdir(exist_ok=True)
                    shutil.copy2(file, target_dir / file.name)
                    copied_images += 1

        (self.out_dir / "index.html").write_text(self._render_page(), encoding="utf-8")
        (self.out_dir / "404.html").write_text(self._render_404(), encoding="utf-8")

        if self.is_draft:
            robots = "User-agent: *\nDisallow: /\n"
        else:
            robots = "User-agent: *\nAllow: /\n"
            if self.site_url:
                robots += f"Sitemap: {self.site_url}sitemap.xml\n"
        (self.out_dir / "robots.txt").write_text(robots, encoding="utf-8")

        if self.site_url and not self.is_draft:
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            sitemap = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                f"  <url><loc>{html.escape(self.site_url)}</loc><lastmod>{today}</lastmod></url>\n"
                "</urlset>\n"
            )
            (self.out_dir / "sitemap.xml").write_text(sitemap, encoding="utf-8")

        return {
            "out_dir": str(self.out_dir),
            "warnings": list(self.warnings),
            "is_draft": self.is_draft,
            "status": self.status_key,
            "gallery_count": len(self.gallery_items),
            "images_copied": copied_images,
            "page_title": self.page_title,
        }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Собрать статический сайт продажи дома в папку _site.")
    parser.add_argument("--content", default=str(DEFAULT_CONTENT), help="Путь к content/site.json")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Папка для готового сайта")
    parser.add_argument("--assets", default=str(DEFAULT_ASSETS), help="Папка со стилями, скриптами и иконкой")
    parser.add_argument("--images", default=str(DEFAULT_IMAGES), help="Папка с фотографиями")
    parser.add_argument("--site-url", default=None, help="Публичный адрес сайта (или переменная окружения SITE_URL)")
    args = parser.parse_args(argv)

    builder = SiteBuilder(
        content_path=args.content,
        out_dir=args.out,
        assets_dir=args.assets,
        images_dir=args.images,
        site_url=args.site_url,
    )
    result = builder.build()
    for warning in result["warnings"]:
        print(f"Предупреждение: {warning}", file=sys.stderr)
    print(
        f"Готово: {result['out_dir']} | черновик: {'да' if result['is_draft'] else 'нет'} | "
        f"статус: {result['status']} | фото в галерее: {result['gallery_count']} | "
        f"скопировано файлов: {result['images_copied']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
