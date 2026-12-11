from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import logging
import os
import random
import threading
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple
import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TimedOut
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters
from telegram.request import HTTPXRequest

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

BASE_URL = "https://cdn.changes.tg/gifts"
MONO_WORDS = (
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
)

TEXTS: Dict[str, Dict[str, str]] = {
    "ru": {
        "start": (
            "Отправь название или ID подарка для поиска.\n"
            "Команды:\n"
            "/list — список всех подарков\n"
            "/random — случайный подарок и модель\n"
            "/patterns — общий каталог паттернов\n"
            "/mono — монохромные фоны\n"
            "/stats — статистика базы\n"
            "/refresh — обновить кеш CDN\n"
            "/lang — сменить язык (RU / EN)"
        ),
        "choose_lang": "🌐 Выбери язык / Choose language:",
        "lang_set": "✅ Язык переключён на *Русский*.",
        "gifts_title": "📚 Подарки ({count}):",
        "no_gifts": "Подарки не найдены.",
        "random_model": "🎲 *{gift}* — *{model}*",
        "random_orig": "🎲 *{gift}* (Оригинал)",
        "not_found": "Подарок не найден.",
        "nothing_found": "Ничего не найдено.",
        "choose_gift": "Выберите подарок:",
        "no_patterns": "В базе паттернов пока нет.",
        "patterns_title": "🎨 Все паттерны ({count}):",
        "no_mono": "Монохромные фоны не найдены.",
        "mono_title": "⚫️ Монохромные фоны ({count}):\n{lines}",
        "stats": "Подарков: {gifts}\nПаттернов: {patterns}\nМонохромных фонов: {mono}",
        "refreshed": "Кеш обновлён. Подарков: {gifts}, паттернов: {patterns}",
        "gift_menu": "🎁 *{gift}* (`{gid}`) — моделей: {count}",
        "btn_original": "📦 Оригинал",
        "btn_patterns": "🎨 Паттерны ({count})",
        "btn_tgs_orig": "🎞 Стикер Оригинал (.tgs)",
        "btn_lang": "🌐 Язык",
        "orig_label": "📦 *{gift}* (Оригинал)",
        "model_label": "🎁 *{gift}* — *{model}*",
        "pattern_label": "🎨 Паттерн: *{pattern}*",
        "tgs_missing": "🎞 Анимация (.tgs) не найдена на CDN:\n`{url}`",
        "img_missing": "_(Картинка на CDN не найдена, проверьте ссылку выше)_",
        "alert_not_found": "Не найдено",
        "alert_no_patterns": "Паттернов в базе нет",
        "alert_error": "Ошибка",
        "err_prefix": "Ошибка: {err}",
    },
    "en": {
        "start": (
            "Send a gift name or ID to search.\n"
            "Commands:\n"
            "/list — all gifts\n"
            "/random — random gift & model\n"
            "/patterns — all patterns catalog\n"
            "/mono — monochrome backdrops\n"
            "/stats — index counts\n"
            "/refresh — reload CDN cache\n"
            "/lang — switch language (RU / EN)"
        ),
        "choose_lang": "🌐 Choose language / Выбери язык:",
        "lang_set": "✅ Language switched to *English*.",
        "gifts_title": "📚 Gifts ({count}):",
        "no_gifts": "No gifts found.",
        "random_model": "🎲 *{gift}* — *{model}*",
        "random_orig": "🎲 *{gift}* (Original)",
        "not_found": "Gift not found.",
        "nothing_found": "Nothing found.",
        "choose_gift": "Choose a gift:",
        "no_patterns": "No patterns found in database.",
        "patterns_title": "🎨 All patterns ({count}):",
        "no_mono": "No monochrome backdrops found.",
        "mono_title": "⚫️ Monochrome backdrops ({count}):\n{lines}",
        "stats": "Gifts: {gifts}\nPatterns: {patterns}\nMono backdrops: {mono}",
        "refreshed": "Cache refreshed. Gifts: {gifts}, patterns: {patterns}",
        "gift_menu": "🎁 *{gift}* (`{gid}`) — {count} models",
        "btn_original": "📦 Original",
        "btn_patterns": "🎨 Patterns ({count})",
        "btn_tgs_orig": "🎞 Sticker Original (.tgs)",
        "btn_lang": "🌐 Language",
        "orig_label": "📦 *{gift}* (Original)",
        "model_label": "🎁 *{gift}* — *{model}*",
        "pattern_label": "🎨 Pattern: *{pattern}*",
        "tgs_missing": "🎞 .tgs animation not found on CDN:\n`{url}`",
        "img_missing": "_(Direct image unavailable, check link above)_",
        "alert_not_found": "Not found",
        "alert_no_patterns": "No patterns in database",
        "alert_error": "Error",
        "err_prefix": "Error: {err}",
    },
}


def get_lang(context: ContextTypes.DEFAULT_TYPE) -> str:
  lang = (
      context.user_data.get("lang", "ru")
      if context and context.user_data
      else "ru"
  )
  return lang if lang in TEXTS else "ru"


def tr(context: ContextTypes.DEFAULT_TYPE, key: str, **kwargs: Any) -> str:
  lang = get_lang(context)
  template = TEXTS[lang].get(key, TEXTS["ru"].get(key, key))
  return template.format(**kwargs) if kwargs else template


def is_valid_tgs(data: Optional[bytes]) -> bool:
  if not data or len(data) < 16:
    return False
  stripped = data.lstrip()
  if stripped.startswith(b"<") or stripped.startswith(b"{"):
    return False
  return data[:2] == b"\x1f\x8b"


class HealthHandler(BaseHTTPRequestHandler):

  def do_GET(self) -> None:
    self.send_response(200)
    self.end_headers()
    self.wfile.write(b"OK")

  def log_message(self, format: str, *args: Any) -> None:
    pass


def start_health_server() -> None:
  port = int(os.environ.get("PORT", "10000"))
  server = HTTPServer(("0.0.0.0", port), HealthHandler)
  server.serve_forever()


class GiftsCDN:

  def __init__(self) -> None:
    self.session = requests.Session()
    self.session.headers.update({"User-Agent": "Mozilla/5.0"})
    self.cache: Dict[str, Any] = {}

  def clear(self) -> None:
    self.cache.clear()

  def get_json(self, path: str, optional: bool = False) -> Any:
    if path not in self.cache:
      try:
        resp = self.session.get(f"{BASE_URL}/{path}", timeout=15)
        if optional and resp.status_code == 404:
          self.cache[path] = None
          return None
        resp.raise_for_status()
        self.cache[path] = resp.json()
      except Exception as e:
        if optional:
          logger.debug("Optional JSON %s unavailable: %s", path, e)
          self.cache[path] = None
          return None
        raise
    return self.cache[path]

  def gifts(self) -> Dict[str, str]:
    data = self.get_json("id-to-name.json")
    return data if isinstance(data, dict) else {}

  def _extract_names(self, entry: Any) -> List[str]:
    if isinstance(entry, dict):
      return [str(k) for k in entry.keys()]
    if isinstance(entry, list):
      names: List[str] = []
      for item in entry:
        if isinstance(item, dict):
          val = (
              item.get("name")
              or item.get("model")
              or item.get("title")
              or item.get("pattern")
          )
          if val:
            names.append(str(val))
        elif item:
          names.append(str(item))
      return names
    return []

  def models(self, gift_name: str, gift_id: str = "") -> List[str]:
    cache_key = f"models_list::{gift_name}"
    if cache_key in self.cache:
      return self.cache[cache_key]

    enc = urllib.parse.quote(gift_name)
    for fname in ("models.json", "sorted.json"):
      data = self.get_json(f"models/{enc}/{fname}", optional=True)
      names = self._extract_names(data)
      if names:
        self.cache[cache_key] = names
        return names

    docs = self.get_json("documents.json", optional=True)
    if isinstance(docs, dict):
      entry = docs.get(gift_name)
      names = self._extract_names(entry)
      if names:
        self.cache[cache_key] = names
        return names

      found: List[str] = []
      seen = set()
      lower_name = gift_name.strip().lower()
      for _, doc in docs.items():
        if not isinstance(doc, dict):
          continue
        d_gift = str(doc.get("gift", "")).strip().lower()
        d_gid = str(doc.get("giftId", "")).strip()
        if (lower_name and d_gift == lower_name) or (
            gift_id and d_gid == gift_id
        ):
          m = doc.get("model")
          if m and str(m) not in seen:
            seen.add(str(m))
            found.append(str(m))
      if found:
        self.cache[cache_key] = found
        return found

    self.cache[cache_key] = []
    return []

  def _collect_pattern_strings(
      self, node: Any, out: List[str], seen: set
  ) -> None:
    if isinstance(node, str):
      val = node.strip()
      if val and val not in seen:
        seen.add(val)
        out.append(val)
    elif isinstance(node, list):
      for item in node:
        self._collect_pattern_strings(item, out, seen)
    elif isinstance(node, dict):
      for key in ("name", "title", "pattern"):
        val = node.get(key)
        if isinstance(val, str) and val.strip() and val.strip() not in seen:
          seen.add(val.strip())
          out.append(val.strip())
      for v in node.values():
        if isinstance(v, (list, dict)):
          self._collect_pattern_strings(v, out, seen)

  def all_patterns(self) -> List[str]:
    cache_key = "all_patterns_list"
    if cache_key in self.cache:
      return self.cache[cache_key]

    data = self.get_json("patterns.json", optional=True)
    out: List[str] = []
    seen = set()
    if data is not None:
      self._collect_pattern_strings(data, out, seen)
    out.sort(key=lambda s: s.lower())
    self.cache[cache_key] = out
    return out

  def mono_backdrops(self) -> List[Dict[str, str]]:
    data = self.get_json("backdrops.json", optional=True)
    if not isinstance(data, list):
      return []
    result: List[Dict[str, str]] = []
    for item in data:
      if not isinstance(item, dict):
        continue
      name = str(item.get("name", "Backdrop"))
      center = str(item.get("centerColor", ""))
      edge = str(item.get("edgeColor", ""))
      if any(w in name.lower() for w in MONO_WORDS):
        result.append({"name": name, "center": center, "edge": edge})
    return result

  def model_url(self, gift_name: str, model_name: str) -> str:
    return (
        f"{BASE_URL}/models/{urllib.parse.quote(gift_name)}"
        f"/png/{urllib.parse.quote(model_name)}.png"
    )

  def model_tgs_url(self, gift_name: str, model_name: str) -> str:
    return (
        f"{BASE_URL}/models/{urllib.parse.quote(gift_name)}"
        f"/{urllib.parse.quote(model_name)}.tgs"
    )

  def pattern_urls(self, pattern_name: str, gift_name: str = "") -> List[str]:
    enc_pat = urllib.parse.quote(pattern_name)
    urls = [f"{BASE_URL}/patterns/png/{enc_pat}.png"]
    if gift_name:
      urls.append(
          f"{BASE_URL}/patterns/{urllib.parse.quote(gift_name)}/png/{enc_pat}.png"
      )
    return urls

  def original_urls(self, gift_id: str, gift_name: str) -> List[str]:
    urls: List[str] = []
    if gift_name:
      urls.append(self.model_url(gift_name, "Original"))
    if gift_id:
      urls.append(f"{BASE_URL}/originals/{gift_id}.png")
    return urls

  def fetch_bytes(self, url: str) -> Optional[bytes]:
    try:
      resp = self.session.get(url, timeout=20)
      if resp.status_code == 200 and resp.content:
        return resp.content
    except Exception as e:
      logger.warning("Ошибка загрузки %s: %s", url, e)
    return None

  def fetch_image(self, url: str) -> Optional[BytesIO]:
    try:
      resp = self.session.get(url, timeout=20)
      ctype = resp.headers.get("Content-Type", "").lower()
      if resp.status_code == 200 and resp.content and "image/" in ctype:
        bio = BytesIO(resp.content)
        bio.name = "gift.png"
        return bio
    except Exception as e:
      logger.warning("Ошибка загрузки картинки %s: %s", url, e)
    return None

  def fetch_first_image(self, urls: List[str]) -> Tuple[Optional[BytesIO], str]:
    for url in urls:
      img = self.fetch_image(url)
      if img is not None:
        return img, url
    return None, urls[0] if urls else ""

  def search(self, query: str, limit: int = 8) -> List[Tuple[str, str]]:
    q = query.strip().lower()
    if not q:
      return []
    found: List[Tuple[str, str]] = []
    for gid, gname in self.gifts().items():
      if gid.lower() == q or q in gname.lower():
        found.append((gid, gname))
      if len(found) >= limit:
        break
    return found


cdn = GiftsCDN()


def lang_keyboard() -> InlineKeyboardMarkup:
  return InlineKeyboardMarkup([
      [
          InlineKeyboardButton("🇷🇺 Русский", callback_data="lang|ru"),
          InlineKeyboardButton("🇬🇧 English", callback_data="lang|en"),
      ]
  ])


async def send_photo_or_link(
    message: Any,
    context: ContextTypes.DEFAULT_TYPE,
    urls: List[str],
    label: str,
) -> None:
  img, used_url = cdn.fetch_first_image(urls)
  caption = f"{label}\n`{used_url}`" if used_url else label
  if img is not None:
    await message.reply_photo(photo=img, caption=caption, parse_mode="Markdown")
  else:
    await message.reply_text(
        f"{caption}\n{tr(context, 'img_missing')}",
        parse_mode="Markdown",
    )


async def send_tgs_sticker(
    message: Any,
    context: ContextTypes.DEFAULT_TYPE,
    url: str,
    filename: str,
    notify_missing: bool = True,
) -> bool:
  data = cdn.fetch_bytes(url)
  if is_valid_tgs(data):
    bio = BytesIO(data)
    bio.name = filename if filename.endswith(".tgs") else f"{filename}.tgs"
    await message.reply_sticker(sticker=bio)
    return True
  if notify_missing:
    await message.reply_text(
        tr(context, "tgs_missing", url=url),
        parse_mode="Markdown",
    )
  return False


def paged_keyboard(
    items: List[Tuple[str, str]], page: int, item_prefix: str, page_prefix: str
) -> InlineKeyboardMarkup:
  per_page = 8
  pages = max(1, (len(items) + per_page - 1) // per_page)
  page = max(0, min(page, pages - 1))
  chunk = items[page * per_page : (page + 1) * per_page]

  rows: List[List[InlineKeyboardButton]] = []
  for i in range(0, len(chunk), 2):
    row = [
        InlineKeyboardButton(
            chunk[i][1][:28], callback_data=f"{item_prefix}|{chunk[i][0]}"
        )
    ]
    if i + 1 < len(chunk):
      row.append(
          InlineKeyboardButton(
              chunk[i + 1][1][:28],
              callback_data=f"{item_prefix}|{chunk[i + 1][0]}",
          )
      )
    rows.append(row)

  if pages > 1:
    nav: List[InlineKeyboardButton] = []
    if page > 0:
      nav.append(
          InlineKeyboardButton("⬅️", callback_data=f"{page_prefix}|{page - 1}")
      )
    nav.append(
        InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="noop")
    )
    if page < pages - 1:
      nav.append(
          InlineKeyboardButton("➡️", callback_data=f"{page_prefix}|{page + 1}")
      )
    rows.append(nav)

  return InlineKeyboardMarkup(rows)


async def send_gift_menu(
    message: Any,
    context: ContextTypes.DEFAULT_TYPE,
    gid: str,
    gname: str,
    page: int = 0,
) -> InlineKeyboardMarkup:
  models = cdn.models(gname, gid)
  pats_count = len(cdn.all_patterns())
  per_page = 8
  pages = max(1, (len(models) + per_page - 1) // per_page)
  page = max(0, min(page, pages - 1))
  chunk = models[page * per_page : (page + 1) * per_page]

  rows: List[List[InlineKeyboardButton]] = [
      [
          InlineKeyboardButton(
              tr(context, "btn_original"), callback_data=f"orig|{gid}"
          ),
          InlineKeyboardButton(
              tr(context, "btn_patterns", count=pats_count),
              callback_data="allpats|0",
          ),
      ],
      [
          InlineKeyboardButton(
              tr(context, "btn_tgs_orig"), callback_data=f"tgs_orig|{gid}"
          )
      ],
  ]
  for i in range(0, len(chunk), 2):
    idx1 = page * per_page + i
    row = [
        InlineKeyboardButton(
            chunk[i][:28], callback_data=f"mdl|{gid}|{idx1}"
        )
    ]
    if i + 1 < len(chunk):
      idx2 = page * per_page + i + 1
      row.append(
          InlineKeyboardButton(
              chunk[i + 1][:28], callback_data=f"mdl|{gid}|{idx2}"
          )
      )
    rows.append(row)

  if pages > 1:
    nav: List[InlineKeyboardButton] = []
    if page > 0:
      nav.append(
          InlineKeyboardButton("⬅️", callback_data=f"mpg|{gid}|{page - 1}")
      )
    nav.append(
        InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="noop")
    )
    if page < pages - 1:
      nav.append(
          InlineKeyboardButton("➡️", callback_data=f"mpg|{gid}|{page + 1}")
      )
    rows.append(nav)

  kb = InlineKeyboardMarkup(rows)
  if message is not None:
    await message.reply_text(
        tr(context, "gift_menu", gift=gname, gid=gid, count=len(models)),
        reply_markup=kb,
        parse_mode="Markdown",
    )
  return kb


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  kb = InlineKeyboardMarkup(
      [[InlineKeyboardButton(tr(context, "btn_lang"), callback_data="lang_menu")]]
  )
  await update.message.reply_text(tr(context, "start"), reply_markup=kb)


async def lang_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  await update.message.reply_text(
      tr(context, "choose_lang"), reply_markup=lang_keyboard()
  )


async def list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  items = sorted(cdn.gifts().items(), key=lambda x: x[1].lower())
  await update.message.reply_text(
      tr(context, "gifts_title", count=len(items)),
      reply_markup=paged_keyboard(items, 0, "sel", "lpg"),
  )


async def random_cmd(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  items = list(cdn.gifts().items())
  if not items:
    await update.message.reply_text(tr(context, "no_gifts"))
    return
  gid, gname = random.choice(items)
  models = cdn.models(gname, gid)
  if models:
    m = random.choice(models)
    await send_photo_or_link(
        update.message,
        context,
        [cdn.model_url(gname, m)],
        tr(context, "random_model", gift=gname, model=m),
    )
  else:
    await send_photo_or_link(
        update.message,
        context,
        cdn.original_urls(gid, gname),
        tr(context, "random_orig", gift=gname),
    )


async def patterns_cmd(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  pats = cdn.all_patterns()
  if not pats:
    await update.message.reply_text(tr(context, "no_patterns"))
    return
  items = [(str(i), p) for i, p in enumerate(pats)]
  await update.message.reply_text(
      tr(context, "patterns_title", count=len(pats)),
      reply_markup=paged_keyboard(items, 0, "allpat", "allppg"),
      parse_mode="Markdown",
  )


async def mono_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  bds = cdn.mono_backdrops()
  if not bds:
    await update.message.reply_text(tr(context, "no_mono"))
    return
  lines = "\n".join(
      f"• *{b['name']}*: `{b['center']}` → `{b['edge']}`" for b in bds[:25]
  )
  await update.message.reply_text(
      tr(context, "mono_title", count=len(bds), lines=lines),
      parse_mode="Markdown",
  )


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  await update.message.reply_text(
      tr(
          context,
          "stats",
          gifts=len(cdn.gifts()),
          patterns=len(cdn.all_patterns()),
          mono=len(cdn.mono_backdrops()),
      )
  )


async def refresh_cmd(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  cdn.clear()
  await update.message.reply_text(
      tr(
          context,
          "refreshed",
          gifts=len(cdn.gifts()),
          patterns=len(cdn.all_patterns()),
      )
  )


async def text_search(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  matches = cdn.search(update.message.text or "")
  if not matches:
    await update.message.reply_text(tr(context, "nothing_found"))
    return
  if len(matches) == 1:
    await send_gift_menu(update.message, context, matches[0][0], matches[0][1])
    return
  rows = [
      [InlineKeyboardButton(f"{gname} ({gid})", callback_data=f"sel|{gid}")]
      for gid, gname in matches
  ]
  await update.message.reply_text(
      tr(context, "choose_gift"), reply_markup=InlineKeyboardMarkup(rows)
  )


async def button_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  q = update.callback_query
  if not q or not q.data:
    return
  if q.data == "noop":
    await q.answer()
    return

  if q.data == "lang_menu":
    await q.answer()
    await q.message.reply_text(
        tr(context, "choose_lang"), reply_markup=lang_keyboard()
    )
    return

  parts = q.data.split("|")
  action = parts[0]

  try:
    if action == "lang":
      chosen = parts[1] if len(parts) > 1 and parts[1] in TEXTS else "ru"
      context.user_data["lang"] = chosen
      await q.answer()
      await q.edit_message_text(
          tr(context, "lang_set"), parse_mode="Markdown"
      )
    elif action == "lpg":
      items = sorted(cdn.gifts().items(), key=lambda x: x[1].lower())
      await q.answer()
      await q.edit_message_reply_markup(
          reply_markup=paged_keyboard(items, int(parts[1]), "sel", "lpg")
      )
    elif action == "sel":
      gid = parts[1]
      gname = cdn.gifts().get(gid)
      if not gname:
        await q.answer(tr(context, "alert_not_found"), show_alert=True)
        return
      await q.answer()
      await send_gift_menu(q.message, context, gid, gname)
    elif action == "mpg":
      gid, page = parts[1], int(parts[2])
      gname = cdn.gifts().get(gid, "")
      kb = await send_gift_menu(None, context, gid, gname, page=page)
      await q.answer()
      await q.edit_message_reply_markup(reply_markup=kb)
    elif action == "orig":
      gid = parts[1]
      gname = cdn.gifts().get(gid, gid)
      await q.answer()
      await send_photo_or_link(
          q.message,
          context,
          cdn.original_urls(gid, gname),
          tr(context, "orig_label", gift=gname),
      )
    elif action == "tgs_orig":
      gid = parts[1]
      gname = cdn.gifts().get(gid, gid)
      url = cdn.model_tgs_url(gname, "Original")
      await q.answer()
      await send_tgs_sticker(
          q.message,
          context,
          url,
          f"{gname}_Original.tgs",
          notify_missing=True,
      )
    elif action == "mdl":
      gid, idx = parts[1], int(parts[2])
      gname = cdn.gifts().get(gid, "")
      models = cdn.models(gname, gid)
      if 0 <= idx < len(models):
        m = models[idx]
        await q.answer()
        tgs_url = cdn.model_tgs_url(gname, m)
        await send_tgs_sticker(
            q.message,
            context,
            tgs_url,
            f"{gname}_{m}.tgs",
            notify_missing=False,
        )
        await send_photo_or_link(
            q.message,
            context,
            [cdn.model_url(gname, m)],
            tr(context, "model_label", gift=gname, model=m),
        )
    elif action == "allpats":
      page = int(parts[1])
      pats = cdn.all_patterns()
      if not pats:
        await q.answer(tr(context, "alert_no_patterns"), show_alert=True)
        return
      items = [(str(i), p) for i, p in enumerate(pats)]
      await q.answer()
      await q.message.reply_text(
          tr(context, "patterns_title", count=len(pats)),
          reply_markup=paged_keyboard(items, page, "allpat", "allppg"),
          parse_mode="Markdown",
      )
    elif action == "allppg":
      page = int(parts[1])
      pats = cdn.all_patterns()
      items = [(str(i), p) for i, p in enumerate(pats)]
      await q.answer()
      await q.edit_message_reply_markup(
          reply_markup=paged_keyboard(items, page, "allpat", "allppg")
      )
    elif action == "allpat":
      idx = int(parts[1])
      pats = cdn.all_patterns()
      if 0 <= idx < len(pats):
        p = pats[idx]
        await q.answer()
        await send_photo_or_link(
            q.message,
            context,
            cdn.pattern_urls(p),
            tr(context, "pattern_label", pattern=p),
        )
  except TimedOut:
    logger.warning("Telegram request timed out on callback %s", q.data)
  except Exception as e:
    logger.exception("Ошибка callback")
    try:
      await q.answer(tr(context, "alert_error"), show_alert=True)
    except Exception:
      pass
    if q.message:
      try:
        await q.message.reply_text(tr(context, "err_prefix", err=e))
      except Exception:
        pass


def main() -> None:
  token = os.environ.get("BOT_TOKEN", "").strip()
  if not token:
    raise RuntimeError("Не задана переменная окружения BOT_TOKEN")

  threading.Thread(target=start_health_server, daemon=True).start()

  request = HTTPXRequest(
      connect_timeout=15.0,
      read_timeout=30.0,
      write_timeout=30.0,
      pool_timeout=15.0,
  )
  app = Application.builder().token(token).request(request).build()
  app.add_handler(CommandHandler("start", start_cmd))
  app.add_handler(CommandHandler("lang", lang_cmd))
  app.add_handler(CommandHandler("list", list_cmd))
  app.add_handler(CommandHandler("random", random_cmd))
  app.add_handler(CommandHandler("patterns", patterns_cmd))
  app.add_handler(CommandHandler("mono", mono_cmd))
  app.add_handler(CommandHandler("stats", stats_cmd))
  app.add_handler(CommandHandler("refresh", refresh_cmd))
  app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_search))
  app.add_handler(CallbackQueryHandler(button_cb))

  logger.info("Бот запущен")
  app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
  main()
