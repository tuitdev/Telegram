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
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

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

  def get_json(self, name: str) -> Any:
    if name not in self.cache:
      resp = self.session.get(f"{BASE_URL}/{name}", timeout=10)
      resp.raise_for_status()
      self.cache[name] = resp.json()
    return self.cache[name]

  def gifts(self) -> Dict[str, str]:
    data = self.get_json("id-to-name.json")
    return data if isinstance(data, dict) else {}

  def models(self, gift_name: str) -> List[str]:
    docs = self.get_json("documents.json")
    if isinstance(docs, dict):
      entry = docs.get(gift_name)
      if isinstance(entry, dict):
        return list(entry.keys())
      if isinstance(entry, list):
        return [str(x) for x in entry]
    return []

  def patterns(self, gift_name: str) -> List[str]:
    data = self.get_json("patterns.json")
    if isinstance(data, dict):
      entry = data.get(gift_name)
      if isinstance(entry, dict):
        return list(entry.keys())
      if isinstance(entry, list):
        return [str(x) for x in entry]
    return []

  def mono_backdrops(self) -> List[Dict[str, str]]:
    data = self.get_json("backdrops.json")
    if not isinstance(data, list):
      return []
    result: List[Dict[str, str]] = []
    for item in data:
      if not isinstance(item, dict):
        continue
      name = str(item.get("name", "Фон"))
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

  def pattern_url(self, gift_name: str, pattern_name: str) -> str:
    return (
        f"{BASE_URL}/patterns/{urllib.parse.quote(gift_name)}"
        f"/png/{urllib.parse.quote(pattern_name)}.png"
    )

  def original_urls(self, gift_id: str, gift_name: str) -> List[str]:
    urls: List[str] = []
    if gift_name:
      urls.append(self.model_url(gift_name, "Original"))
    if gift_id:
      urls.append(f"{BASE_URL}/originals/{gift_id}.png")
    return urls

  def fetch_image(self, url: str) -> Optional[BytesIO]:
    try:
      resp = self.session.get(url, timeout=12)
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


async def send_photo_or_link(
    message: Any, urls: List[str], label: str
) -> None:
  img, used_url = cdn.fetch_first_image(urls)
  caption = f"{label}\n`{used_url}`" if used_url else label
  if img is not None:
    await message.reply_photo(photo=img, caption=caption, parse_mode="Markdown")
  else:
    await message.reply_text(
        f"{caption}\n_(Картинка на CDN не найдена, проверьте ссылку выше)_",
        parse_mode="Markdown",
    )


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
    message: Any, gid: str, gname: str, page: int = 0
) -> InlineKeyboardMarkup:
  models = cdn.models(gname)
  per_page = 8
  pages = max(1, (len(models) + per_page - 1) // per_page)
  page = max(0, min(page, pages - 1))
  chunk = models[page * per_page : (page + 1) * per_page]

  rows: List[List[InlineKeyboardButton]] = [
      [
          InlineKeyboardButton("📦 Оригинал", callback_data=f"orig|{gid}"),
          InlineKeyboardButton("🎨 Паттерны", callback_data=f"pats|{gid}|0"),
      ]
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
        f"🎁 *{gname}* (`{gid}`) — моделей: {len(models)}",
        reply_markup=kb,
        parse_mode="Markdown",
    )
  return kb


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  await update.message.reply_text(
      "Отправь название или ID подарка для поиска.\n"
      "Команды:\n"
      "/list — список всех подарков\n"
      "/random — случайный подарок и модель\n"
      "/patterns <подарок> — паттерны подарка\n"
      "/mono — монохромные фоны\n"
      "/stats — статистика базы\n"
      "/refresh — обновить кеш CDN"
  )


async def list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  items = sorted(cdn.gifts().items(), key=lambda x: x[1].lower())
  await update.message.reply_text(
      f"📚 Подарки ({len(items)}):",
      reply_markup=paged_keyboard(items, 0, "sel", "lpg"),
  )


async def random_cmd(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  items = list(cdn.gifts().items())
  if not items:
    await update.message.reply_text("Подарки не найдены.")
    return
  gid, gname = random.choice(items)
  models = cdn.models(gname)
  if models:
    m = random.choice(models)
    await send_photo_or_link(
        update.message,
        [cdn.model_url(gname, m)],
        f"🎲 *{gname}* — *{m}*",
    )
  else:
    await send_photo_or_link(
        update.message,
        cdn.original_urls(gid, gname),
        f"🎲 *{gname}* (Оригинал)",
    )


async def patterns_cmd(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  query = " ".join(context.args).strip()
  if not query:
    await update.message.reply_text("Использование: /patterns <название подарка>")
    return
  matches = cdn.search(query, limit=1)
  if not matches:
    await update.message.reply_text("Подарок не найден.")
    return
  gid, gname = matches[0]
  pats = cdn.patterns(gname)
  if not pats:
    await update.message.reply_text(f"Для {gname} паттернов нет.")
    return
  items = [(str(i), p) for i, p in enumerate(pats)]
  await update.message.reply_text(
      f"🎨 Паттерны для *{gname}* ({len(pats)}):",
      reply_markup=paged_keyboard(items, 0, f"pat|{gid}", f"ppg|{gid}"),
      parse_mode="Markdown",
  )


async def mono_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  bds = cdn.mono_backdrops()
  if not bds:
    await update.message.reply_text("Монохромные фоны не найдены.")
    return
  lines = [
      f"• *{b['name']}*: `{b['center']}` → `{b['edge']}`" for b in bds[:25]
  ]
  await update.message.reply_text(
      f"⚫️ Монохромные фоны ({len(bds)}):\n" + "\n".join(lines),
      parse_mode="Markdown",
  )


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  await update.message.reply_text(
      f"Подарков: {len(cdn.gifts())}\nМонохромных фонов: {len(cdn.mono_backdrops())}"
  )


async def refresh_cmd(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  cdn.clear()
  await update.message.reply_text(
      f"Кеш обновлён. Подарков: {len(cdn.gifts())}"
  )


async def text_search(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
  matches = cdn.search(update.message.text or "")
  if not matches:
    await update.message.reply_text("Ничего не найдено.")
    return
  if len(matches) == 1:
    await send_gift_menu(update.message, matches[0][0], matches[0][1])
    return
  rows = [
      [InlineKeyboardButton(f"{gname} ({gid})", callback_data=f"sel|{gid}")]
      for gid, gname in matches
  ]
  await update.message.reply_text(
      "Выберите подарок:", reply_markup=InlineKeyboardMarkup(rows)
  )


async def button_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
  q = update.callback_query
  if not q or not q.data:
    return
  if q.data == "noop":
    await q.answer()
    return

  parts = q.data.split("|")
  action = parts[0]

  try:
    if action == "lpg":
      items = sorted(cdn.gifts().items(), key=lambda x: x[1].lower())
      await q.answer()
      await q.edit_message_reply_markup(
          reply_markup=paged_keyboard(items, int(parts[1]), "sel", "lpg")
      )
    elif action == "sel":
      gid = parts[1]
      gname = cdn.gifts().get(gid)
      if not gname:
        await q.answer("Не найдено", show_alert=True)
        return
      await q.answer()
      await send_gift_menu(q.message, gid, gname)
    elif action == "mpg":
      gid, page = parts[1], int(parts[2])
      gname = cdn.gifts().get(gid, "")
      kb = await send_gift_menu(None, gid, gname, page=page)
      await q.answer()
      await q.edit_message_reply_markup(reply_markup=kb)
    elif action == "orig":
      gid = parts[1]
      gname = cdn.gifts().get(gid, gid)
      await q.answer()
      await send_photo_or_link(
          q.message,
          cdn.original_urls(gid, gname),
          f"📦 *{gname}* (Оригинал)",
      )
    elif action == "mdl":
      gid, idx = parts[1], int(parts[2])
      gname = cdn.gifts().get(gid, "")
      models = cdn.models(gname)
      if 0 <= idx < len(models):
        m = models[idx]
        await q.answer()
        await send_photo_or_link(
            q.message,
            [cdn.model_url(gname, m)],
            f"🎁 *{gname}* — *{m}*",
        )
    elif action == "pats":
      gid, page = parts[1], int(parts[2])
      gname = cdn.gifts().get(gid, "")
      pats = cdn.patterns(gname)
      if not pats:
        await q.answer("Паттернов нет", show_alert=True)
        return
      items = [(str(i), p) for i, p in enumerate(pats)]
      await q.answer()
      await q.message.reply_text(
          f"🎨 Паттерны *{gname}*:",
          reply_markup=paged_keyboard(items, page, f"pat|{gid}", f"ppg|{gid}"),
          parse_mode="Markdown",
      )
    elif action == "ppg":
      gid, page = parts[1], int(parts[2])
      gname = cdn.gifts().get(gid, "")
      items = [(str(i), p) for i, p in enumerate(cdn.patterns(gname))]
      await q.answer()
      await q.edit_message_reply_markup(
          reply_markup=paged_keyboard(items, page, f"pat|{gid}", f"ppg|{gid}")
      )
    elif action == "pat":
      gid, idx = parts[1], int(parts[2])
      gname = cdn.gifts().get(gid, "")
      pats = cdn.patterns(gname)
      if 0 <= idx < len(pats):
        p = pats[idx]
        await q.answer()
        await send_photo_or_link(
            q.message,
            [cdn.pattern_url(gname, p)],
            f"🎨 *{gname}* — *{p}*",
        )
  except Exception as e:
    logger.exception("Ошибка callback")
    await q.answer("Ошибка", show_alert=True)
    if q.message:
      await q.message.reply_text(f"Ошибка: {e}")


def main() -> None:
  token = os.environ.get("BOT_TOKEN", "").strip()
  if not token:
    raise RuntimeError("Не задана переменная окружения BOT_TOKEN")

  threading.Thread(target=start_health_server, daemon=True).start()

  app = Application.builder().token(token).build()
  app.add_handler(CommandHandler("start", start_cmd))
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
