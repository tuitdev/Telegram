from io import BytesIO
import html
import json
import logging
import os
import random
import re
import urllib.parse
import zipfile
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image, ImageDraw
import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultPhoto, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, InlineQueryHandler, MessageHandler, filters

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

NFT_URL_RE = re.compile(
    r"(?:https?://)?t\.me/nft/([A-Za-z0-9_]+)(?:-(\d+))?", re.IGNORECASE
)
MONO_KEYWORDS = (
    "black",
    "onyx",
    "obsidian",
    "white",
    "ivory",
    "silver",
    "gray",
    "grey",
    "graphite",
    "charcoal",
    "ash",
    "slate",
    "mono",
    "чёрн",
    "черн",
    "бел",
    "сер",
    "графит",
)


def _hex_to_rgb(
    hex_str: str, fallback: Tuple[int, int, int] = (30, 30, 34)
) -> Tuple[int, int, int]:
  if not isinstance(hex_str, str):
    return fallback
  h = hex_str.strip().lstrip("#")
  if len(h) == 3:
    h = "".join(ch * 2 for ch in h)
  if len(h) != 6:
    return fallback
  try:
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
  except ValueError:
    return fallback


def _is_monochrome_rgb(rgb: Tuple[int, int, int], max_delta: int = 24) -> bool:
  return (max(rgb) - min(rgb)) <= max_delta


def _format_rgb(rgb: Tuple[int, int, int]) -> str:
  return f"rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"


class TelegramGiftsCDN:
  BASE_URL = "https://cdn.changes.tg/gifts"

  def __init__(self, timeout: int = 12):
    self.timeout = timeout
    self.session = requests.Session()
    self.session.headers.update({"User-Agent": "TelegramGiftsBot/1.3"})
    self._cache: Dict[str, Any] = {}

  def clear_cache(self) -> None:
    self._cache.clear()

  def _fetch_json(self, filename: str) -> Any:
    if filename not in self._cache:
      url = f"{self.BASE_URL}/{filename}"
      resp = self.session.get(url, timeout=self.timeout)
      resp.raise_for_status()
      self._cache[filename] = resp.json()
    return self._cache[filename]

  @property
  def id_to_name(self) -> Dict[str, str]:
    raw = self._fetch_json("id-to-name.json")
    return raw if isinstance(raw, dict) else {}

  @property
  def documents(self) -> Dict[str, Any]:
    raw = self._fetch_json("documents.json")
    return raw if isinstance(raw, dict) else {}

  @property
  def backdrops_raw(self) -> Any:
    return self._fetch_json("backdrops.json")

  @property
  def patterns_raw(self) -> Any:
    return self._fetch_json("patterns.json")

  @property
  def patterns_emoji_raw(self) -> Any:
    return self._fetch_json("patterns-custom-emoji.json")

  def get_backdrops(self, only_mono: bool = False) -> List[Dict[str, Any]]:
    raw = self.backdrops_raw
    items: List[Dict[str, Any]] = []

    if isinstance(raw, list):
      for idx, entry in enumerate(raw):
        if isinstance(entry, dict):
          name = (
              entry.get("name")
              or entry.get("title")
              or f"Backdrop #{idx + 1}"
          )
          center = (
              entry.get("centerColor")
              or entry.get("center_color")
              or entry.get("center")
              or "#2C2C2E"
          )
          edge = (
              entry.get("edgeColor")
              or entry.get("edge_color")
              or entry.get("edge")
              or "#121214"
          )
          pattern_color = (
              entry.get("patternColor")
              or entry.get("pattern_color")
              or "#FFFFFF"
          )
          items.append({
              "index": idx,
              "name": str(name),
              "center": str(center),
              "edge": str(edge),
              "pattern_color": str(pattern_color),
          })
    elif isinstance(raw, dict):
      for idx, (k, v) in enumerate(raw.items()):
        if isinstance(v, dict):
          items.append({
              "index": idx,
              "name": str(v.get("name") or k),
              "center": str(
                  v.get("centerColor") or v.get("center_color") or "#2C2C2E"
              ),
              "edge": str(
                  v.get("edgeColor") or v.get("edge_color") or "#121214"
              ),
              "pattern_color": str(
                  v.get("patternColor") or v.get("pattern_color") or "#FFFFFF"
              ),
          })

    if not only_mono:
      return items

    mono_list: List[Dict[str, Any]] = []
    for item in items:
      c_rgb = _hex_to_rgb(item["center"])
      e_rgb = _hex_to_rgb(item["edge"])
      name_low = item["name"].lower()
      if (
          _is_monochrome_rgb(c_rgb) and _is_monochrome_rgb(e_rgb)
      ) or any(kw in name_low for kw in MONO_KEYWORDS):
        mono_list.append(item)
    return mono_list

  def find_backdrop_by_name(self, name: Optional[str]) -> Optional[Dict[str, Any]]:
    if not name:
      return None
    q = name.strip().lower()
    for bd in self.get_backdrops(only_mono=False):
      if bd["name"].lower() == q or q in bd["name"].lower():
        return bd
    return None

  def get_model_url(
      self, gift_name: str, model_name: str, fmt: str = "png"
  ) -> str:
    g = urllib.parse.quote(gift_name)
    m = urllib.parse.quote(model_name)
    return f"{self.BASE_URL}/models/{g}/{fmt}/{m}.{fmt}"

  def get_pattern_url(
      self, gift_name: str, pattern_name: str, fmt: str = "png"
  ) -> str:
    g = urllib.parse.quote(gift_name)
    p = urllib.parse.quote(pattern_name)
    return f"{self.BASE_URL}/patterns/{g}/{fmt}/{p}.{fmt}"

  def get_original_url(self, gift_id: str, fmt: str = "png") -> str:
    return f"{self.BASE_URL}/originals/{gift_id}.{fmt}"

  def find_matches(self, query: str, limit: int = 10) -> List[Tuple[str, str]]:
    q = query.strip().lower()
    if not q:
      return []

    id_map = self.id_to_name
    matches: List[Tuple[str, str]] = []

    if q in id_map:
      matches.append((q, id_map[q]))

    q_compact = re.sub(r"[^a-z0-9а-яё]", "", q)

    for gid, gname in id_map.items():
      if gid == q:
        continue
      g_low = gname.lower()
      g_compact = re.sub(r"[^a-z0-9а-яё]", "", g_low)
      if q in g_low or (q_compact and q_compact == g_compact):
        matches.append((gid, gname))
      if len(matches) >= limit:
        break

    return matches

  def get_models(self, gift_name: str) -> List[str]:
    gift_docs = self.documents.get(gift_name, {})
    if isinstance(gift_docs, dict):
      return list(gift_docs.keys())
    return []

  def get_patterns(self, gift_name: str) -> List[str]:
    raw = self.patterns_raw
    if not isinstance(raw, dict):
      return []
    entry = raw.get(gift_name)
    if isinstance(entry, dict):
      return list(entry.keys())
    if isinstance(entry, list):
      return [
          item["name"]
          if isinstance(item, dict) and "name" in item
          else str(item)
          for item in entry
      ]
    return []

  def find_by_custom_emoji_id(self, emoji_id: str) -> List[Tuple[str, str]]:
    raw = self.patterns_emoji_raw
    results: List[Tuple[str, str]] = []
    eid = str(emoji_id).strip()

    def walk(node: Any, path: List[str]) -> None:
      if isinstance(node, dict):
        for k, v in node.items():
          if str(v) == eid or str(k) == eid:
            results.append((" / ".join(path + [str(k)]), str(v)))
          else:
            walk(v, path + [str(k)])
      elif isinstance(node, list):
        for idx, v in enumerate(node):
          if str(v) == eid:
            results.append((" / ".join(path + [str(idx)]), str(v)))
          else:
            walk(v, path + [str(idx)])

    walk(raw, [])
    return results[:15]

  def download_bytes(self, url: str) -> Optional[bytes]:
    try:
      resp = self.session.get(url, timeout=self.timeout)
      if resp.status_code == 200 and resp.content:
        return resp.content
    except Exception as e:
      logger.warning("Не удалось скачать %s: %s", url, e)
    return None

  def parse_nft_page(self, slug: str, num: Optional[str]) -> Dict[str, Optional[str]]:
    """Пытается извлечь Model, Backdrop и Pattern со страницы https://t.me/nft/<slug>-<num>."""
    url = f"https://t.me/nft/{slug}-{num}" if num else f"https://t.me/nft/{slug}"
    attrs: Dict[str, Optional[str]] = {
        "url": url,
        "model": None,
        "backdrop": None,
        "pattern": None,
    }
    try:
      resp = self.session.get(url, timeout=self.timeout)
      if resp.status_code != 200 or not resp.text:
        return attrs
      text_plain = re.sub(r"<[^>]+>", "\n", html.unescape(resp.text))
      lines = [ln.strip() for ln in text_plain.splitlines() if ln.strip()]

      for i, ln in enumerate(lines):
        low = ln.lower()
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        if low in {"model", "модель"} and nxt:
          attrs["model"] = nxt
        elif low in {"backdrop", "фон"} and nxt:
          attrs["backdrop"] = nxt
        elif low in {"pattern", "паттерн", "symbol"} and nxt:
          attrs["pattern"] = nxt
    except Exception as e:
      logger.warning("Не удалось распарсить NFT страницу %s: %s", url, e)
    return attrs


cdn = TelegramGiftsCDN()


# --- Графика (Pillow): карточки, палитры, VS-сравнение и ZIP ---


def render_gift_card(
    model_bytes: bytes,
    center_hex: str = "#2C2C2E",
    edge_hex: str = "#121214",
    pattern_bytes: Optional[bytes] = None,
    size: int = 512,
) -> BytesIO:
  c1 = _hex_to_rgb(center_hex, (44, 44, 46))
  c2 = _hex_to_rgb(edge_hex, (18, 18, 20))

  bg = Image.new("RGBA", (size, size), (0, 0, 0, 255))
  draw = ImageDraw.Draw(bg)
  max_r = int((size / 2) * 1.42)

  for r in range(max_r, 0, -2):
    ratio = r / max_r
    color = (
        int(c1[0] * (1 - ratio) + c2[0] * ratio),
        int(c1[1] * (1 - ratio) + c2[1] * ratio),
        int(c1[2] * (1 - ratio) + c2[2] * ratio),
        255,
    )
    bbox = [size // 2 - r, size // 2 - r, size // 2 + r, size // 2 + r]
    draw.ellipse(bbox, fill=color)

  if pattern_bytes:
    try:
      pat = Image.open(BytesIO(pattern_bytes)).convert("RGBA").resize((64, 64))
      alpha = pat.split()[3].point(lambda p: int(p * 0.16))
      pat.putalpha(alpha)
      for x in range(24, size - 24, 96):
        for y in range(24, size - 24, 96):
          bg.alpha_composite(pat, (x, y))
    except Exception as e:
      logger.warning("Ошибка наложения паттерна: %s", e)

  model = Image.open(BytesIO(model_bytes)).convert("RGBA")
  model_size = int(size * 0.68)
  model = model.resize((model_size, model_size), Image.Resampling.LANCZOS)
  offset = ((size - model_size) // 2, (size - model_size) // 2)
  bg.alpha_composite(model, offset)

  out = BytesIO()
  out.name = "gift_preview.png"
  bg.save(out, format="PNG")
  out.seek(0)
  return out


def render_palette_card(backdrop: Dict[str, Any]) -> BytesIO:
  """Рисует наглядную карточку палитры (center / edge / pattern_color)."""
  w, h = 640, 320
  img = Image.new("RGBA", (w, h), (22, 22, 26, 255))
  draw = ImageDraw.Draw(img)

  c_rgb = _hex_to_rgb(backdrop["center"])
  e_rgb = _hex_to_rgb(backdrop["edge"])
  p_rgb = _hex_to_rgb(backdrop["pattern_color"], (255, 255, 255))
  is_mono = _is_monochrome_rgb(c_rgb) and _is_monochrome_rgb(e_rgb)

  swatches = [
      ("Center", backdrop["center"], c_rgb, 32),
      ("Edge", backdrop["edge"], e_rgb, 236),
      ("Pattern", backdrop["pattern_color"], p_rgb, 440),
  ]

  for label, hex_val, rgb_val, x0 in swatches:
    draw.rounded_rectangle(
        [x0, 48, x0 + 168, 212], radius=20, fill=rgb_val + (255,)
    )
    draw.text((x0 + 8, 224), f"{label}: {hex_val}", fill=(240, 240, 245, 255))
    draw.text((x0 + 8, 244), _format_rgb(rgb_val), fill=(170, 170, 180, 255))

  mode_tag = "MONOCHROME" if is_mono else "COLOR"
  draw.text(
      (32, 16),
      f"{backdrop['name']}  [{mode_tag}]",
      fill=(255, 255, 255, 255),
  )

  out = BytesIO()
  out.name = "palette.png"
  img.save(out, format="PNG")
  out.seek(0)
  return out


def render_vs_card(card_left: BytesIO, card_right: BytesIO) -> BytesIO:
  """Склеивает две карточки 512x512 в единое сравнение 1024x512."""
  left_img = Image.open(card_left).convert("RGBA").resize((512, 512))
  right_img = Image.open(card_right).convert("RGBA").resize((512, 512))
  out_img = Image.new("RGBA", (1024, 512), (18, 18, 20, 255))
  out_img.paste(left_img, (0, 0))
  out_img.paste(right_img, (512, 0))

  draw = ImageDraw.Draw(out_img)
  draw.rectangle([510, 0, 514, 512], fill=(255, 255, 255, 90))

  out = BytesIO()
  out.name = "vs_comparison.png"
  out_img.save(out, format="PNG")
  out.seek(0)
  return out


def build_asset_zip(
    gift_name: str,
    model_name: str,
    model_bytes: bytes,
    pattern_name: Optional[str] = None,
    pattern_bytes: Optional[bytes] = None,
    preview_bytes: Optional[bytes] = None,
) -> BytesIO:
  buf = BytesIO()
  safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{gift_name}_{model_name}").strip("_")
  with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    zf.writestr(f"{safe_prefix}_model.png", model_bytes)
    if pattern_bytes:
      p_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", pattern_name or "pattern").strip("_")
      zf.writestr(f"{safe_prefix}_pattern_{p_slug}.png", pattern_bytes)
    if preview_bytes:
      zf.writestr(f"{safe_prefix}_preview.png", preview_bytes)
  buf.seek(0)
  buf.name = f"{safe_prefix}_pack.zip"
  return buf


# --- Клавиатуры ---


def build_gifts_list_keyboard(
    page: int = 0, page_size: int = 10, prefix: str = "sel"
) -> InlineKeyboardMarkup:
  items = sorted(cdn.id_to_name.items(), key=lambda x: x[1].lower())
  total_pages = max(1, (len(items) + page_size - 1) // page_size)
  page = max(0, min(page, total_pages - 1))

  start = page * page_size
  chunk = items[start : start + page_size]

  rows: List[List[InlineKeyboardButton]] = []
  for i in range(0, len(chunk), 2):
    row = []
    for offset in range(2):
      if i + offset < len(chunk):
        gid, gname = chunk[i + offset]
        row.append(
            InlineKeyboardButton(gname[:28], callback_data=f"{prefix}|{gid}")
        )
    rows.append(row)

  if total_pages > 1:
    nav_row = []
    if page > 0:
      nav_row.append(
          InlineKeyboardButton(
              "⬅️ Назад", callback_data=f"lst|{prefix}|{page - 1}"
          )
      )
    nav_row.append(
        InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop")
    )
    if page < total_pages - 1:
      nav_row.append(
          InlineKeyboardButton(
              "Вперёд ➡️", callback_data=f"lst|{prefix}|{page + 1}"
          )
      )
    rows.append(nav_row)

  return InlineKeyboardMarkup(rows)


def build_models_keyboard(
    gift_id: str, models: List[str], page: int = 0, page_size: int = 8
) -> InlineKeyboardMarkup:
  total_pages = max(1, (len(models) + page_size - 1) // page_size)
  page = max(0, min(page, total_pages - 1))

  start = page * page_size
  chunk = models[start : start + page_size]

  rows: List[List[InlineKeyboardButton]] = [
      [
          InlineKeyboardButton(
              "📦 Оригинал", callback_data=f"orig|{gift_id}|{page}"
          ),
          InlineKeyboardButton(
              "🎨 Паттерны", callback_data=f"patsel|{gift_id}"
          ),
          InlineKeyboardButton(
              "⚫️ Моно-фон", callback_data=f"monopick|{gift_id}|0"
          ),
      ],
      [
          InlineKeyboardButton(
              "📋 Метаданные / JSON", callback_data=f"meta|{gift_id}"
          )
      ],
  ]

  for i in range(0, len(chunk), 2):
    row = []
    for idx_offset in range(2):
      if i + idx_offset < len(chunk):
        model_idx = start + i + idx_offset
        model_title = chunk[idx_offset]
        row.append(
            InlineKeyboardButton(
                model_title[:28],
                callback_data=f"mdl|{gift_id}|{model_idx}|{page}",
            )
        )
    rows.append(row)

  if total_pages > 1:
    nav_row = []
    if page > 0:
      nav_row.append(
          InlineKeyboardButton(
              "⬅️ Назад", callback_data=f"pg|{gift_id}|{page - 1}"
          )
      )
    nav_row.append(
        InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop")
    )
    if page < total_pages - 1:
      nav_row.append(
          InlineKeyboardButton(
              "Вперёд ➡️", callback_data=f"pg|{gift_id}|{page + 1}"
          )
      )
    rows.append(nav_row)

  return InlineKeyboardMarkup(rows)


def build_model_actions_keyboard(
    gift_id: str, model_idx: int, page: int
) -> InlineKeyboardMarkup:
  return InlineKeyboardMarkup([
      [
          InlineKeyboardButton(
              "🎨 Карточка (Монохром)",
              callback_data=f"card|{gift_id}|{model_idx}|mono",
          ),
          InlineKeyboardButton(
              "🌈 Случайный фон",
              callback_data=f"card|{gift_id}|{model_idx}|rnd",
          ),
      ],
      [
          InlineKeyboardButton(
              "⚖️ VS (Моно vs Цвет)",
              callback_data=f"vs|{gift_id}|{model_idx}",
          ),
          InlineKeyboardButton(
              "🗜 Скачать .ZIP",
              callback_data=f"zip|{gift_id}|{model_idx}",
          ),
      ],
      [
          InlineKeyboardButton(
              "🎬 TGS / Документ",
              callback_data=f"tgs|{gift_id}|{model_idx}",
          ),
          InlineKeyboardButton(
              "⬅️ К моделям", callback_data=f"pg|{gift_id}|{page}"
          ),
      ],
  ])


def build_patterns_keyboard(
    gift_id: str, patterns: List[str], page: int = 0, page_size: int = 8
) -> InlineKeyboardMarkup:
  total_pages = max(1, (len(patterns) + page_size - 1) // page_size)
  page = max(0, min(page, total_pages - 1))

  start = page * page_size
  chunk = patterns[start : start + page_size]

  rows: List[List[InlineKeyboardButton]] = [
      [InlineKeyboardButton("⬅️ К моделям", callback_data=f"sel|{gift_id}")]
  ]

  for i in range(0, len(chunk), 2):
    row = []
    for idx_offset in range(2):
      if i + idx_offset < len(chunk):
        pat_idx = start + i + idx_offset
        pat_title = chunk[idx_offset]
        row.append(
            InlineKeyboardButton(
                pat_title[:28],
                callback_data=f"pat|{gift_id}|{pat_idx}|{page}",
            )
        )
    rows.append(row)

  if total_pages > 1:
    nav_row = []
    if page > 0:
      nav_row.append(
          InlineKeyboardButton(
              "⬅️ Назад", callback_data=f"patpg|{gift_id}|{page - 1}"
          )
      )
    nav_row.append(
        InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop")
    )
    if page < total_pages - 1:
      nav_row.append(
          InlineKeyboardButton(
              "Вперёд ➡️", callback_data=f"patpg|{gift_id}|{page + 1}"
          )
      )
    rows.append(nav_row)

  return InlineKeyboardMarkup(rows)


def build_backdrops_keyboard(
    only_mono: bool,
    page: int = 0,
    page_size: int = 8,
    gift_id: Optional[str] = None,
    model_idx: Optional[int] = None,
) -> InlineKeyboardMarkup:
  bds = cdn.get_backdrops(only_mono=only_mono)
  total_pages = max(1, (len(bds) + page_size - 1) // page_size)
  page = max(0, min(page, total_pages - 1))

  start = page * page_size
  chunk = bds[start : start + page_size]

  mode_flag = "1" if only_mono else "0"
  g_part = gift_id or "none"
  m_part = str(model_idx) if model_idx is not None else "none"

  rows: List[List[InlineKeyboardButton]] = [
      [
          InlineKeyboardButton(
              "🌈 Все фоны" if only_mono else "⚫️ Только монохром",
              callback_data=f"bdmode|{'0' if only_mono else '1'}|0|{g_part}|{m_part}",
          )
      ]
  ]

  for i in range(0, len(chunk), 2):
    row = []
    for offset in range(2):
      if i + offset < len(chunk):
        bd = chunk[i + offset]
        b_idx = bd["index"]
        row.append(
            InlineKeyboardButton(
                bd["name"][:28],
                callback_data=f"bdpick|{b_idx}|{g_part}|{m_part}",
            )
        )
    rows.append(row)

  if total_pages > 1:
    nav_row = []
    if page > 0:
      nav_row.append(
          InlineKeyboardButton(
              "⬅️ Назад",
              callback_data=f"bdpg|{mode_flag}|{page - 1}|{g_part}|{m_part}",
          )
      )
    nav_row.append(
        InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop")
    )
    if page < total_pages - 1:
      nav_row.append(
          InlineKeyboardButton(
              "Вперёд ➡️",
              callback_data=f"bdpg|{mode_flag}|{page + 1}|{g_part}|{m_part}",
          )
      )
    rows.append(nav_row)

  return InlineKeyboardMarkup(rows)


# --- Команды ---


async def start_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  text = (
      "Привет! Это расширенный бот для работы с `cdn.changes.tg/gifts/` и подарками Telegram.\n\n"
      "Основные возможности:\n"
      "• Поиск по *названию*, *ID* или ссылке `t.me/nft/...` (с парсингом атрибутов экземпляра)\n"
      "• `/list` — каталог подарков\n"
      "• `/random` — случайный подарок и модель\n"
      "• `/patterns <название>` — паттерны подарка\n"
      "• `/backdrops`, `/mono` и `/palette` — фоны, монохром и карточки палитр\n"
      "• `/info <название или ID>` — метаданные и JSON-срез\n"
      "• `/quiz` — мини-игра «Угадай модель»\n"
      "• Карточки `Pillow`, сравнение `VS (Моно vs Цвет)`, выгрузка `.zip` и `.tgs`\n"
      "• Поиск по *кастомному эмодзи* и *Inline-режим* (`@имя_бота запрос`)\n"
      "• `/stats` и `/refresh` — статистика и ручное обновление кеша (плюс авто-обновление каждые 3 часа)"
  )
  await update.message.reply_text(text, parse_mode="Markdown")


async def list_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  try:
    total = len(cdn.id_to_name)
    keyboard = build_gifts_list_keyboard(page=0, prefix="sel")
    await update.message.reply_text(
        f"📚 *Каталог подарков* (всего: {total}):",
        reply_markup=keyboard,
        parse_mode="Markdown",
    )
  except Exception as e:
    logger.exception("Ошибка в /list")
    await update.message.reply_text(f"Ошибка загрузки списка: {e}")


async def random_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  try:
    items = list(cdn.id_to_name.items())
    if not items:
      await update.message.reply_text("База подарков пуста.")
      return
    gid, gname = random.choice(items)
    models = cdn.get_models(gname)
    if models:
      model_name = random.choice(models)
      model_idx = models.index(model_name)
      url = cdn.get_model_url(gname, model_name, "png")
      caption = f"🎲 *{gname}* — *{model_name}*\n`{url}`"
      kb = InlineKeyboardMarkup([
          [
              InlineKeyboardButton(
                  "🎨 Моно-карточка", callback_data=f"card|{gid}|{model_idx}|mono"
              ),
              InlineKeyboardButton("🎲 Ещё", callback_data="rnd"),
          ],
          [InlineKeyboardButton("🎁 Все модели", callback_data=f"sel|{gid}")],
      ])
    else:
      url = cdn.get_original_url(gid, "png")
      caption = f"🎲 *{gname}* (Оригинал)\n`{url}`"
      kb = InlineKeyboardMarkup(
          [[InlineKeyboardButton("🎲 Ещё", callback_data="rnd")]]
      )

    await update.message.reply_photo(
        photo=url, caption=caption, reply_markup=kb, parse_mode="Markdown"
    )
  except Exception as e:
    logger.exception("Ошибка в /random")
    await update.message.reply_text(f"Ошибка в /random: {e}")


async def patterns_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  query = " ".join(context.args).strip() if context.args else ""
  try:
    if not query:
      keyboard = build_gifts_list_keyboard(page=0, prefix="patsel")
      await update.message.reply_text(
          "🎨 Выбери подарок для просмотра паттернов:", reply_markup=keyboard
      )
      return

    matches = cdn.find_matches(query, limit=8)
    if not matches:
      await update.message.reply_text("Подарок не найден.")
      return

    if len(matches) == 1:
      gid, gname = matches[0]
      pats = cdn.get_patterns(gname)
      if not pats:
        await update.message.reply_text(
            f"Для *{gname}* паттерны не найдены.", parse_mode="Markdown"
        )
        return
      kb = build_patterns_keyboard(gid, pats, page=0)
      await update.message.reply_text(
          f"🎨 Паттерны для *{gname}* (*{len(pats)}*):",
          reply_markup=kb,
          parse_mode="Markdown",
      )
      return

    buttons = [
        [InlineKeyboardButton(f"{gname} ({gid})", callback_data=f"patsel|{gid}")]
        for gid, gname in matches
    ]
    await update.message.reply_text(
        "Найдено несколько подарков:",
        reply_markup=InlineKeyboardMarkup(buttons),
    )
  except Exception as e:
    logger.exception("Ошибка в /patterns")
    await update.message.reply_text(f"Ошибка загрузки паттернов: {e}")


async def backdrops_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, only_mono: bool = False
) -> None:
  try:
    bds = cdn.get_backdrops(only_mono=only_mono)
    if not bds:
      await update.message.reply_text("Подходящие фоны не найдены.")
      return
    title = (
        f"⚫️ *Монохромные фоны* (найдено: *{len(bds)}*):"
        if only_mono
        else f"🌈 *Все фоны* (всего: *{len(bds)}*):"
    )
    kb = build_backdrops_keyboard(only_mono=only_mono, page=0)
    await update.message.reply_text(title, reply_markup=kb, parse_mode="Markdown")
  except Exception as e:
    logger.exception("Ошибка в /backdrops")
    await update.message.reply_text(f"Ошибка загрузки фонов: {e}")


async def mono_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  await backdrops_command(update, context, only_mono=True)


async def palette_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  query = " ".join(context.args).strip() if context.args else ""
  bds = cdn.get_backdrops(only_mono=False)
  if not bds:
    await update.message.reply_text("Список фонов пуст.")
    return

  target = cdn.find_backdrop_by_name(query) if query else random.choice(bds)
  if not target:
    await update.message.reply_text(f"Фон *{query}* не найден.", parse_mode="Markdown")
    return

  pal_io = render_palette_card(target)
  await update.message.reply_photo(
      photo=pal_io,
      caption=(
          f"🎨 Палитра: *{target['name']}*\n"
          f"• Center: `{target['center']}`\n"
          f"• Edge: `{target['edge']}`\n"
          f"• Pattern: `{target['pattern_color']}`"
      ),
      parse_mode="Markdown",
  )


async def info_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  query = " ".join(context.args).strip() if context.args else ""
  if not query:
    await update.message.reply_text(
        "Укажи название или ID подарка, например: `/info Plush Pepe`",
        parse_mode="Markdown",
    )
    return

  matches = cdn.find_matches(query, limit=1)
  if not matches:
    await update.message.reply_text("Подарок не найден.")
    return

  gid, gname = matches[0]
  models = cdn.get_models(gname)
  pats = cdn.get_patterns(gname)
  orig_url = cdn.get_original_url(gid, "png")
  sample_doc = cdn.documents.get(gname, {})
  snippet = json.dumps(sample_doc, ensure_ascii=False)[:600]

  msg = (
      f"📋 *Метаданные подарка*\n"
      f"• Название: *{gname}*\n"
      f"• ID: `{gid}`\n"
      f"• Моделей: *{len(models)}* | Паттернов: *{len(pats)}*\n"
      f"• Оригинал: `{orig_url}`\n\n"
      f"Фрагмент `documents.json`:\n```json\n{snippet}\n```"
  )
  await update.message.reply_text(msg[:4000], parse_mode="Markdown")


async def quiz_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  """Мини-игра: угадай модель подарка по изображению."""
  candidates: List[Tuple[str, str]] = []
  for gname, gdocs in cdn.documents.items():
    if isinstance(gdocs, dict) and len(gdocs) >= 4:
      for m_name in gdocs.keys():
        candidates.append((gname, m_name))

  if len(candidates) < 4:
    await update.message.reply_text(
        "Недостаточно данных о моделях для запуска викторины."
    )
    return

  target_gift, target_model = random.choice(candidates)
  same_gift_models = [
      m for m in cdn.get_models(target_gift) if m != target_model
  ]
  distractors = (
      random.sample(same_gift_models, min(3, len(same_gift_models)))
      if len(same_gift_models) >= 3
      else [
          m
          for _, m in random.sample(candidates, 10)
          if m != target_model
      ][:3]
  )

  options = distractors + [target_model]
  random.shuffle(options)

  context.user_data["quiz_answer"] = target_model
  context.user_data["quiz_gift"] = target_gift

  rows = [
      [
          InlineKeyboardButton(
              opt[:34], callback_data=f"qz|{i}"
          )
      ]
      for i, opt in enumerate(options)
  ]
  context.user_data["quiz_options"] = options

  photo_url = cdn.get_model_url(target_gift, target_model, "png")
  score = context.user_data.get("quiz_score", 0)
  await update.message.reply_photo(
      photo=photo_url,
      caption=(
          f"🧠 *Угадай модель подарка* (коллекция: *{target_gift}*)\n"
          f"Текущий счёт: *{score}*"
      ),
      reply_markup=InlineKeyboardMarkup(rows),
      parse_mode="Markdown",
  )


async def stats_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  try:
    gifts_cnt = len(cdn.id_to_name)
    bds_cnt = len(cdn.get_backdrops(only_mono=False))
    mono_cnt = len(cdn.get_backdrops(only_mono=True))
    await update.message.reply_text(
        f"📊 *Статистика индекса:*\n"
        f"• Подарков: *{gifts_cnt}*\n"
        f"• Фонов всего: *{bds_cnt}* (монохромных: *{mono_cnt}*)",
        parse_mode="Markdown",
    )
  except Exception as e:
    await update.message.reply_text(f"Не удалось получить статистику: {e}")


async def refresh_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  cdn.clear_cache()
  try:
    cnt = len(cdn.id_to_name)
    await update.message.reply_text(
        f"🔄 Кеш обновлён. Подарков в базе: *{cnt}*", parse_mode="Markdown"
    )
  except Exception as e:
    await update.message.reply_text(f"Ошибка обновления кеша: {e}")


async def scheduled_refresh_job(context: ContextTypes.DEFAULT_TYPE) -> None:
  """Фоновое обновление кеша раз в несколько часов."""
  logger.info("Фоновое обновление кеша CDN...")
  cdn.clear_cache()
  try:
    _ = cdn.id_to_name
    _ = cdn.documents
  except Exception as e:
    logger.warning("Ошибка фонового обновления кеша: %s", e)


# --- Обработка текста, ссылок t.me/nft и кастомных эмодзи ---


async def _open_gift_menu(
    update: Update,
    gid: str,
    gname: str,
    extra_note: str = "",
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> None:
  models = cdn.get_models(gname)
  kb = reply_markup or build_models_keyboard(gid, models, page=0)
  header = f"🎁 *{gname}* (`ID: {gid}`)"
  if extra_note:
    header += f"\n{extra_note}"
  header += f"\nМоделей: *{len(models)}*"
  await update.message.reply_text(header, reply_markup=kb, parse_mode="Markdown")


async def message_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  msg = update.message
  if not msg:
    return

  custom_emoji_ids: List[str] = []
  if msg.entities:
    for ent in msg.entities:
      if ent.type == "custom_emoji" and ent.custom_emoji_id:
        custom_emoji_ids.append(ent.custom_emoji_id)

  if custom_emoji_ids:
    lines: List[str] = []
    for eid in custom_emoji_ids:
      found = cdn.find_by_custom_emoji_id(eid)
      if found:
        joined = ", ".join(f"`{p}`" for p, _ in found[:5])
        lines.append(f"• Emoji ID `{eid}` → {joined}")
      else:
        lines.append(f"• Emoji ID `{eid}` → совпадений в базе не найдено")
    await msg.reply_text(
        "✨ *Результат поиска по кастомным эмодзи:*\n" + "\n".join(lines),
        parse_mode="Markdown",
    )
    if not msg.text or msg.text.strip() in {"", " "}:
      return

  text = (msg.text or "").strip()
  if not text:
    return

  # Парсинг ссылки t.me/nft/<Slug>-<Num>
  nft_match = NFT_URL_RE.search(text)
  if nft_match:
    slug = nft_match.group(1)
    num = nft_match.group(2)
    parsed = cdn.parse_nft_page(slug, num)

    spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", slug)
    matches = cdn.find_matches(spaced, limit=6) or cdn.find_matches(slug, limit=6)

    details: List[str] = [
        f"🔗 Ссылка на подарок *#{num}*" if num else "🔗 Ссылка на подарок"
    ]
    if parsed.get("model"):
      details.append(f"• Модель: *{parsed['model']}*")
    if parsed.get("backdrop"):
      details.append(f"• Фон: *{parsed['backdrop']}*")
    if parsed.get("pattern"):
      details.append(f"• Паттерн: *{parsed['pattern']}*")

    if len(matches) == 1:
      gid, gname = matches[0]
      models = cdn.get_models(gname)
      m_idx = 0
      if parsed.get("model"):
        for idx, m in enumerate(models):
          if m.lower() == parsed["model"].lower():
            m_idx = idx
            break

      bd = cdn.find_backdrop_by_name(parsed.get("backdrop"))
      extra_rows: List[List[InlineKeyboardButton]] = []
      if bd and models:
        context.user_data[f"exact_{gid}"] = {
            "model_idx": m_idx,
            "backdrop": bd,
            "pattern": parsed.get("pattern"),
        }
        extra_rows.append([
            InlineKeyboardButton(
                "🔄 Собрать точный сет экземпляра",
                callback_data=f"exact|{gid}",
            )
        ])

      base_kb = build_models_keyboard(gid, models, page=0)
      combined_kb = InlineKeyboardMarkup(extra_rows + list(base_kb.inline_keyboard))
      await _open_gift_menu(
          update,
          gid,
          gname,
          extra_note="\n".join(details),
          reply_markup=combined_kb,
      )
      return

    if len(matches) > 1:
      buttons = [
          [InlineKeyboardButton(f"{gname} ({gid})", callback_data=f"sel|{gid}")]
          for gid, gname in matches
      ]
      await msg.reply_text(
          "\n".join(details) + "\nВыберите коллекцию:",
          reply_markup=InlineKeyboardMarkup(buttons),
          parse_mode="Markdown",
      )
      return

  try:
    matches = cdn.find_matches(text, limit=8)
  except Exception as e:
    logger.exception("Ошибка поиска")
    await msg.reply_text(f"Ошибка при обращении к CDN: {e}")
    return

  if not matches:
    await msg.reply_text(
        "Ничего не найдено. Попробуй другое название, ID, ссылку `t.me/nft/...` или `/list`.",
        parse_mode="Markdown",
    )
    return

  if len(matches) == 1:
    gid, gname = matches[0]
    await _open_gift_menu(update, gid, gname)
    return

  buttons = [
      [InlineKeyboardButton(f"{gname} ({gid})", callback_data=f"sel|{gid}")]
      for gid, gname in matches
  ]
  await msg.reply_text(
      "Найдено несколько совпадений, выбери подарок:",
      reply_markup=InlineKeyboardMarkup(buttons),
  )


# --- Inline-режим ---


async def inline_query_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  iq = update.inline_query
  if not iq:
    return

  q = (iq.query or "").strip()
  results: List[InlineQueryResultPhoto] = []

  try:
    if not q or q.lower() in {"mono", "моно", "монохром"}:
      bds = cdn.get_backdrops(only_mono=True)[:10]
      sample_items = list(cdn.id_to_name.items())
      for idx, bd in enumerate(bds):
        if not sample_items:
          break
        gid, gname = sample_items[idx % len(sample_items)]
        models = cdn.get_models(gname)
        if not models:
          continue
        m_name = models[0]
        photo_url = cdn.get_model_url(gname, m_name, "png")
        results.append(
            InlineQueryResultPhoto(
                id=f"mono_{idx}_{gid}",
                photo_url=photo_url,
                thumbnail_url=photo_url,
                title=f"{bd['name']} — {gname}",
                caption=f"⚫️ Фон: *{bd['name']}* (`{bd['center']}` → `{bd['edge']}`)\n🎁 {gname} — {m_name}",
                parse_mode="Markdown",
            )
        )
    else:
      matches = cdn.find_matches(q, limit=12)
      for gid, gname in matches:
        models = cdn.get_models(gname)
        if models:
          for m_idx, m_name in enumerate(models[:3]):
            url = cdn.get_model_url(gname, m_name, "png")
            results.append(
                InlineQueryResultPhoto(
                    id=f"m_{gid}_{m_idx}",
                    photo_url=url,
                    thumbnail_url=url,
                    title=f"{gname} — {m_name}",
                    caption=f"🎁 *{gname}* — *{m_name}*\n`{url}`",
                    parse_mode="Markdown",
                )
            )
        else:
          url = cdn.get_original_url(gid, "png")
          results.append(
              InlineQueryResultPhoto(
                  id=f"o_{gid}",
                  photo_url=url,
                  thumbnail_url=url,
                  title=f"{gname} (Оригинал)",
                  caption=f"📦 *{gname}* (Оригинал)\n`{url}`",
                  parse_mode="Markdown",
              )
          )

    await iq.answer(results[:20], cache_time=15, is_personal=False)
  except Exception as e:
    logger.exception("Ошибка inline_query_handler")
    await iq.answer([], cache_time=5)


# --- Обработка кнопок ---


async def _send_rendered_card(
    query: Any,
    gid: str,
    model_idx: int,
    backdrop: Dict[str, Any],
    forced_pattern: Optional[str] = None,
) -> Optional[BytesIO]:
  gname = cdn.id_to_name.get(gid, "")
  models = cdn.get_models(gname)
  if model_idx < 0 or model_idx >= len(models):
    await query.answer("Модель не найдена", show_alert=True)
    return None

  model_name = models[model_idx]
  model_url = cdn.get_model_url(gname, model_name, "png")
  model_bytes = cdn.download_bytes(model_url)
  if not model_bytes:
    await query.answer("Не удалось скачать модель", show_alert=True)
    return None

  pats = cdn.get_patterns(gname)
  pat_bytes: Optional[bytes] = None
  pat_title = forced_pattern or "без паттерна"
  if forced_pattern:
    pat_bytes = cdn.download_bytes(
        cdn.get_pattern_url(gname, forced_pattern, "png")
    )
  elif pats:
    pat_title = random.choice(pats)
    pat_bytes = cdn.download_bytes(cdn.get_pattern_url(gname, pat_title, "png"))

  card_io = render_gift_card(
      model_bytes=model_bytes,
      center_hex=backdrop["center"],
      edge_hex=backdrop["edge"],
      pattern_bytes=pat_bytes,
      size=512,
  )

  caption = (
      f"🖼 *Превью карточки*\n"
      f"• Подарок: *{gname}*\n"
      f"• Модель: *{model_name}*\n"
      f"• Фон: *{backdrop['name']}* (`{backdrop['center']}` → `{backdrop['edge']}`)\n"
      f"• Паттерн: *{pat_title}*"
  )
  await query.message.reply_photo(
      photo=card_io, caption=caption, parse_mode="Markdown"
  )
  card_io.seek(0)
  return card_io


async def callback_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  query = update.callback_query
  if not query or not query.data:
    return

  data = query.data
  if data == "noop":
    await query.answer()
    return

  parts = data.split("|")
  action = parts[0]

  try:
    if action == "qz":
      idx = int(parts[1])
      options: List[str] = context.user_data.get("quiz_options", [])
      correct = context.user_data.get("quiz_answer", "")
      if idx < 0 or idx >= len(options):
        await query.answer("Раунд уже завершён", show_alert=True)
        return
      chosen = options[idx]
      if chosen == correct:
        context.user_data["quiz_score"] = context.user_data.get("quiz_score", 0) + 1
        await query.answer("Верно! +1", show_alert=True)
        await query.message.reply_text(
            f"✅ Правильно! Это *{correct}*. Счёт: *{context.user_data['quiz_score']}*.\nНапиши `/quiz`, чтобы сыграть ещё.",
            parse_mode="Markdown",
        )
      else:
        await query.answer(f"Неверно. Ответ: {correct}", show_alert=True)
        await query.message.reply_text(
            f"❌ Выбрано *{chosen}*, но правильный вариант — *{correct}*.\nНапиши `/quiz`, чтобы попробовать снова.",
            parse_mode="Markdown",
        )

    elif action == "exact":
      gid = parts[1]
      spec = context.user_data.get(f"exact_{gid}")
      if not spec:
        await query.answer("Данные экземпляра не найдены", show_alert=True)
        return
      await query.answer("Собираю точный сет...")
      await _send_rendered_card(
          query,
          gid,
          spec["model_idx"],
          spec["backdrop"],
          forced_pattern=spec.get("pattern"),
      )

    elif action == "meta":
      gid = parts[1]
      gname = cdn.id_to_name.get(gid, gid)
      models = cdn.get_models(gname)
      pats = cdn.get_patterns(gname)
      orig_url = cdn.get_original_url(gid, "png")
      snippet = json.dumps(cdn.documents.get(gname, {}), ensure_ascii=False)[:550]
      await query.answer()
      await query.message.reply_text(
          f"📋 *{gname}* (`ID: {gid}`)\n"
          f"• Моделей: *{len(models)}* | Паттернов: *{len(pats)}*\n"
          f"• Оригинал: `{orig_url}`\n"
          f"```json\n{snippet}\n```"[:4000],
          parse_mode="Markdown",
      )

    elif action == "vs":
      gid, model_idx = parts[1], int(parts[2])
      gname = cdn.id_to_name.get(gid, "")
      models = cdn.get_models(gname)
      if model_idx < 0 or model_idx >= len(models):
        await query.answer("Модель не найдена", show_alert=True)
        return
      model_name = models[model_idx]
      m_bytes = cdn.download_bytes(cdn.get_model_url(gname, model_name, "png"))
      if not m_bytes:
        await query.answer("Не удалось скачать модель", show_alert=True)
        return

      mono_pool = cdn.get_backdrops(only_mono=True)
      color_pool = [
          bd
          for bd in cdn.get_backdrops(only_mono=False)
          if bd not in mono_pool
      ] or cdn.get_backdrops(only_mono=False)

      bd_mono = random.choice(mono_pool) if mono_pool else {
          "name": "Graphite",
          "center": "#2C2C2E",
          "edge": "#121214",
      }
      bd_color = random.choice(color_pool) if color_pool else {
          "name": "Vivid",
          "center": "#5E5CE6",
          "edge": "#241E6B",
      }

      await query.answer("Собираю сравнение VS...")
      left_io = render_gift_card(m_bytes, bd_mono["center"], bd_mono["edge"])
      right_io = render_gift_card(m_bytes, bd_color["center"], bd_color["edge"])
      vs_io = render_vs_card(left_io, right_io)

      await query.message.reply_photo(
          photo=vs_io,
          caption=(
              f"⚖️ *VS сравнение:* *{gname}* — *{model_name}*\n"
              f"• Слева (Mono): *{bd_mono['name']}*\n"
              f"• Справа (Color): *{bd_color['name']}*"
          ),
          parse_mode="Markdown",
      )

    elif action == "zip":
      gid, model_idx = parts[1], int(parts[2])
      gname = cdn.id_to_name.get(gid, "")
      models = cdn.get_models(gname)
      if model_idx < 0 or model_idx >= len(models):
        await query.answer("Модель не найдена", show_alert=True)
        return
      model_name = models[model_idx]
      m_bytes = cdn.download_bytes(cdn.get_model_url(gname, model_name, "png"))
      if not m_bytes:
        await query.answer("Не удалось скачать модель", show_alert=True)
        return

      pats = cdn.get_patterns(gname)
      pat_name = random.choice(pats) if pats else None
      p_bytes = (
          cdn.download_bytes(cdn.get_pattern_url(gname, pat_name, "png"))
          if pat_name
          else None
      )
      mono_pool = cdn.get_backdrops(only_mono=True)
      bd = random.choice(mono_pool) if mono_pool else {
          "center": "#2C2C2E",
          "edge": "#121214",
      }
      prev_io = render_gift_card(
          m_bytes, bd["center"], bd["edge"], pattern_bytes=p_bytes
      )

      zip_io = build_asset_zip(
          gift_name=gname,
          model_name=model_name,
          model_bytes=m_bytes,
          pattern_name=pat_name,
          pattern_bytes=p_bytes,
          preview_bytes=prev_io.getvalue(),
      )
      await query.answer("Собираю .ZIP архив...")
      await query.message.reply_document(
          document=zip_io,
          caption=f"🗜 Пак ассетов: *{gname}* — *{model_name}*",
          parse_mode="Markdown",
      )

    elif action == "lst":
      prefix, page = parts[1], int(parts[2])
      kb = build_gifts_list_keyboard(page=page, prefix=prefix)
      await query.answer()
      await query.edit_message_reply_markup(reply_markup=kb)

    elif action == "sel":
      gid = parts[1]
      gname = cdn.id_to_name.get(gid)
      if not gname:
        await query.answer("Подарок не найден", show_alert=True)
        return
      models = cdn.get_models(gname)
      kb = build_models_keyboard(gid, models, page=0)
      await query.answer()
      await query.message.reply_text(
          f"🎁 *{gname}* (`ID: {gid}`)\nМоделей: *{len(models)}*:",
          reply_markup=kb,
          parse_mode="Markdown",
      )

    elif action == "pg":
      gid, page = parts[1], int(parts[2])
      gname = cdn.id_to_name.get(gid, "")
      models = cdn.get_models(gname)
      kb = build_models_keyboard(gid, models, page=page)
      await query.answer()
      await query.edit_message_reply_markup(reply_markup=kb)

    elif action == "orig":
      gid, page = parts[1], int(parts[2])
      gname = cdn.id_to_name.get(gid, gid)
      url = cdn.get_original_url(gid, "png")
      await query.answer("Загружаю оригинал...")
      await query.message.reply_photo(
          photo=url,
          caption=f"📦 *{gname}* (Оригинал)\n`{url}`",
          reply_markup=InlineKeyboardMarkup([
              [
                  InlineKeyboardButton(
                      "⬅️ Назад к моделям", callback_data=f"pg|{gid}|{page}"
                  )
              ]
          ]),
          parse_mode="Markdown",
      )

    elif action == "mdl":
      gid, model_idx, page = parts[1], int(parts[2]), int(parts[3])
      gname = cdn.id_to_name.get(gid, "")
      models = cdn.get_models(gname)
      if model_idx < 0 or model_idx >= len(models):
        await query.answer("Модель не найдена", show_alert=True)
        return
      model_name = models[model_idx]
      url = cdn.get_model_url(gname, model_name, "png")
      kb = build_model_actions_keyboard(gid, model_idx, page)
      await query.answer(f"Загружаю {model_name}...")
      await query.message.reply_photo(
          photo=url,
          caption=f"🎁 *{gname}* — *{model_name}*\n`{url}`",
          reply_markup=kb,
          parse_mode="Markdown",
      )

    elif action == "card":
      gid, model_idx, mode = parts[1], int(parts[2]), parts[3]
      pool = (
          cdn.get_backdrops(only_mono=True)
          if mode == "mono"
          else cdn.get_backdrops(only_mono=False)
      )
      if not pool:
        pool = [
            {
                "index": 0,
                "name": "Graphite Mono",
                "center": "#2C2C2E",
                "edge": "#121214",
                "pattern_color": "#FFFFFF",
            }
        ]
      bd = random.choice(pool)
      await query.answer("Собираю карточку...")
      await _send_rendered_card(query, gid, model_idx, bd)

    elif action == "tgs":
      gid, model_idx = parts[1], int(parts[2])
      gname = cdn.id_to_name.get(gid, "")
      models = cdn.get_models(gname)
      if model_idx < 0 or model_idx >= len(models):
        await query.answer("Модель не найдена", show_alert=True)
        return
      model_name = models[model_idx]
      tgs_url = cdn.get_model_url(gname, model_name, "tgs")
      tgs_bytes = cdn.download_bytes(tgs_url)
      if tgs_bytes:
        bio = BytesIO(tgs_bytes)
        bio.name = f"{gname}_{model_name}.tgs".replace(" ", "_")
        await query.answer("Отправляю .tgs...")
        await query.message.reply_document(
            document=bio,
            caption=f"🎬 *{gname}* — *{model_name}* (`.tgs`)",
            parse_mode="Markdown",
        )
      else:
        await query.answer(
            "Файл .tgs не найден на CDN для этой модели", show_alert=True
        )

    elif action == "monopick":
      gid, page = parts[1], int(parts[2])
      kb = build_backdrops_keyboard(
          only_mono=True, page=page, gift_id=gid, model_idx=0
      )
      await query.answer()
      await query.message.reply_text(
          "⚫️ Выбери монохромный фон для сборки карточки:", reply_markup=kb
      )

    elif action in {"bdmode", "bdpg"}:
      only_mono = parts[1] == "1"
      page = int(parts[2])
      g_part = parts[3] if len(parts) > 3 else "none"
      m_part = parts[4] if len(parts) > 4 else "none"
      gid = None if g_part == "none" else g_part
      m_idx = None if m_part == "none" else int(m_part)
      kb = build_backdrops_keyboard(
          only_mono=only_mono, page=page, gift_id=gid, model_idx=m_idx
      )
      await query.answer()
      await query.edit_message_reply_markup(reply_markup=kb)

    elif action == "bdpick":
      b_idx = int(parts[1])
      g_part = parts[2] if len(parts) > 2 else "none"
      m_part = parts[3] if len(parts) > 3 else "none"
      all_bds = cdn.get_backdrops(only_mono=False)
      bd = next((x for x in all_bds if x["index"] == b_idx), None)
      if not bd:
        await query.answer("Фон не найден", show_alert=True)
        return
      if g_part != "none" and m_part != "none":
        await query.answer("Собираю карточку с фоном...")
        await _send_rendered_card(query, g_part, int(m_part), bd)
      else:
        pal_io = render_palette_card(bd)
        await query.answer()
        await query.message.reply_photo(
            photo=pal_io,
            caption=(
                f"🎨 Палитра: *{bd['name']}*\n"
                f"• Center: `{bd['center']}`\n"
                f"• Edge: `{bd['edge']}`\n"
                f"• Pattern: `{bd['pattern_color']}`"
            ),
            parse_mode="Markdown",
        )

    elif action == "patsel":
      gid = parts[1]
      gname = cdn.id_to_name.get(gid, "")
      pats = cdn.get_patterns(gname)
      if not pats:
        await query.answer("Паттерны не найдены", show_alert=True)
        return
      kb = build_patterns_keyboard(gid, pats, page=0)
      await query.answer()
      await query.message.reply_text(
          f"🎨 Паттерны для *{gname}* (*{len(pats)}*):",
          reply_markup=kb,
          parse_mode="Markdown",
      )

    elif action == "patpg":
      gid, page = parts[1], int(parts[2])
      gname = cdn.id_to_name.get(gid, "")
      pats = cdn.get_patterns(gname)
      kb = build_patterns_keyboard(gid, pats, page=page)
      await query.answer()
      await query.edit_message_reply_markup(reply_markup=kb)

    elif action == "pat":
      gid, pat_idx = parts[1], int(parts[2])
      gname = cdn.id_to_name.get(gid, "")
      pats = cdn.get_patterns(gname)
      if pat_idx < 0 or pat_idx >= len(pats):
        await query.answer("Паттерн не найден", show_alert=True)
        return
      pat_name = pats[pat_idx]
      url = cdn.get_pattern_url(gname, pat_name, "png")
      await query.answer(f"Загружаю {pat_name}...")
      await query.message.reply_photo(
          photo=url,
          caption=f"🎨 *{gname}* — паттерн *{pat_name}*\n`{url}`",
          parse_mode="Markdown",
      )

    elif action == "rnd":
      items = list(cdn.id_to_name.items())
      gid, gname = random.choice(items)
      models = cdn.get_models(gname)
      if models:
        model_name = random.choice(models)
        model_idx = models.index(model_name)
        url = cdn.get_model_url(gname, model_name, "png")
        caption = f"🎲 *{gname}* — *{model_name}*\n`{url}`"
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🎨 Моно-карточка",
                    callback_data=f"card|{gid}|{model_idx}|mono",
                ),
                InlineKeyboardButton("🎲 Ещё", callback_data="rnd"),
            ],
            [InlineKeyboardButton("🎁 Все модели", callback_data=f"sel|{gid}")],
        ])
      else:
        url = cdn.get_original_url(gid, "png")
        caption = f"🎲 *{gname}* (Оригинал)\n`{url}`"
        kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🎲 Ещё", callback_data="rnd")]]
        )
      await query.answer("Выбираю случайный...")
      await query.message.reply_photo(
          photo=url, caption=caption, reply_markup=kb, parse_mode="Markdown"
      )

  except Exception as e:
    logger.exception("Ошибка в callback_handler")
    await query.answer("Ошибка при обработке", show_alert=True)
    if query.message:
      await query.message.reply_text(f"Ошибка: {e}")


def main() -> None:
  token = os.environ.get("BOT_TOKEN", "").strip()
  if not token:
    raise RuntimeError("Не задана переменная окружения BOT_TOKEN")

  app = Application.builder().token(token).build()

  app.add_handler(CommandHandler("start", start_command))
  app.add_handler(CommandHandler("list", list_command))
  app.add_handler(CommandHandler("random", random_command))
  app.add_handler(CommandHandler("patterns", patterns_command))
  app.add_handler(CommandHandler("backdrops", backdrops_command))
  app.add_handler(CommandHandler("mono", mono_command))
  app.add_handler(CommandHandler("palette", palette_command))
  app.add_handler(CommandHandler("info", info_command))
  app.add_handler(CommandHandler("quiz", quiz_command))
  app.add_handler(CommandHandler("stats", stats_command))
  app.add_handler(CommandHandler("refresh", refresh_command))

  app.add_handler(InlineQueryHandler(inline_query_handler))
  app.add_handler(
      MessageHandler(
          (filters.TEXT | filters.Entity("custom_emoji")) & ~filters.COMMAND,
          message_handler,
      )
  )
  app.add_handler(CallbackQueryHandler(callback_handler))

  if app.job_queue:
    app.job_queue.run_repeating(
        scheduled_refresh_job, interval=10800, first=10800
    )

  logger.info("Бот запущен")
  app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
  main()
