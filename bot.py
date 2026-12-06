import asyncio, re, hashlib, hmac, html, json, os, sqlite3, time
from urllib.parse import parse_qsl
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (Message, CallbackQuery, InlineKeyboardMarkup,
                           InlineKeyboardButton, BufferedInputFile,
                           ReplyKeyboardMarkup, KeyboardButton)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = int(os.environ["CHANNEL_ID"])
PARTNER = "@Twixiwice"
CHANNEL_URL = "https://t.me/new_zvuk"
PARTNER_URL = "https://t.me/Twixiwice"
APP_LINK = os.environ.get("MINIAPP_LINK", "https://t.me/newzvuk_bot/app")

db = sqlite3.connect("bot.db", check_same_thread=False)
db.execute("create table if not exists tracks(id integer primary key autoincrement, author text, title text)")
db.execute("create table if not exists votes(track_id int, user_id int, score int, primary key(track_id, user_id))")
db.execute("create table if not exists playlist(user_id int, track_id int, primary key(user_id, track_id))")
db.execute("create table if not exists artists(user_id integer primary key, name text, tg text, bio text default '', sc text default '')")
for col in ("author_id int", "file_id text", "msg_id int", "created int"):
    try:
        db.execute(f"alter table tracks add column {col}")
    except sqlite3.OperationalError:
        pass
for col in ("photo text", "tgk text", "tiktok text", "ym text", "spotify text", "vk text", "ig text", "card int default 0"):
    try:
        db.execute(f"alter table artists add column {col}")
    except sqlite3.OperationalError:
        pass
# чистим тех, кто не создавал карточку и не публиковал треки
db.execute("delete from artists where coalesce(card, 0)=0 and user_id not in "
           "(select author_id from tracks where author_id is not null)")
db.commit()

bot = Bot(BOT_TOKEN)
dp = Dispatcher()
pending = {}  # user_id -> трек, который ждёт обложку


def rating_kb(tid: int) -> InlineKeyboardMarkup:
    btns = [InlineKeyboardButton(text=str(n), callback_data=f"r:{tid}:{n}") for n in range(1, 11)]
    aid = (db.execute("select author_id from tracks where id=?", (tid,)).fetchone() or [0])[0] or 0
    link = lambda t, p: InlineKeyboardButton(text=t, url=f"{APP_LINK}?startapp={p}")
    return InlineKeyboardMarkup(inline_keyboard=[btns[:5], btns[5:], [
        link("⭐ Оценить", f"rate_{tid}"), link("👤 Музыкант", f"artist_{aid}"), link("➕ Плейлист", f"playlist_{tid}")]])


def conditions_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Подписаться на «Новый звук»", url=CHANNEL_URL)],
        [InlineKeyboardButton(text="🤝 Подписаться на канал-партнёр", url=PARTNER_URL)],
        [InlineKeyboardButton(text="🔍 Проверить условия", callback_data="check")],
    ])


UPLOAD_BTN = "🎵 Загрузить трек"
CARD_BTN = "🎤 Карточка артиста"
main_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=UPLOAD_BTN), KeyboardButton(text=CARD_BTN)]], resize_keyboard=True)

skip_kb = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="⏭ ПРОПУСТИТЬ", callback_data="skip")]])


def caption(tid: int) -> str:
    title, author = db.execute("select title, author from tracks where id=?", (tid,)).fetchone()
    avg, cnt = db.execute("select avg(score), count(*) from votes where track_id=?", (tid,)).fetchone()
    rating = f"⭐ {avg:.1f} ({cnt})" if cnt else "⭐ пока нет оценок"
    return f"<b>🎵 {html.escape(title)}\n👤 {html.escape(author)}\n{rating}\n\nОцени трек от 1 до 10 👇</b>"


async def missing_subs(user_id: int) -> list:
    missing = []
    for chat, name in ((CHANNEL_ID, "«Новый звук»"), (PARTNER, "канал-партнёр")):
        try:
            member = await bot.get_chat_member(chat, user_id)
            ok = member.status in ("member", "administrator", "creator")
        except Exception as e:
            print("Ошибка проверки подписки:", chat, e)
            ok = False
        if not ok:
            missing.append(name)
    return missing


START_TEXT = (
    "🎧 <b>Привет! Добро пожаловать в «Новый звук».</b>\n\n"
    "🎤 Пишешь музыку? Отправь мне трек, и слушатели оценят его от 1 до 10.\n\n"
    "⚠️ <b>Что нужно сделать перед отправкой:</b>\n\n"
    "1️⃣ Подписаться на <b>«Новый звук»</b>\n"
    "2️⃣ Подписаться на <b>канал-партнёр</b>\n\n"
    "После этого нажми <b>«Проверить условия»</b> 👇"
)


@dp.message(CommandStart())
async def start(m: Message):
    await m.answer(START_TEXT, parse_mode="HTML", reply_markup=conditions_kb())
    await m.answer("Когда будешь готов, жми кнопку «Загрузить трек» внизу 👇", reply_markup=main_kb)


@dp.callback_query(F.data == "check")
async def on_check(cb: CallbackQuery):
    missing = await missing_subs(cb.from_user.id)
    if missing:
        await cb.answer("❌ Ты ещё не подписан на: " + ", ".join(missing), show_alert=True)
    else:
        await cb.answer("Всё в порядке!")
        await cb.message.answer(
            "🎉 <b>Условия выполнены!</b>\n\n🎵 Теперь отправь мне свой трек аудиофайлом.",
            parse_mode="HTML", reply_markup=main_kb,
        )


@dp.message(F.text == UPLOAD_BTN)
async def on_upload(m: Message):
    missing = await missing_subs(m.from_user.id)
    if missing:
        await m.answer(
            "🔒 Сначала подпишись на: <b>" + ", ".join(missing) + "</b>\nПотом нажми «Проверить условия» 👇",
            parse_mode="HTML", reply_markup=conditions_kb(),
        )
    else:
        await m.answer("🎧 <b>Отправь мне свой трек аудиофайлом</b>", parse_mode="HTML", reply_markup=main_kb)


@dp.message(F.audio)
async def on_audio(m: Message):
    missing = await missing_subs(m.from_user.id)
    if missing:
        await m.answer(
            "🔒 <b>Трек не опубликован.</b>\n\nСначала подпишись на: <b>" + ", ".join(missing) + "</b>\n"
            "Потом нажми «Проверить условия» и отправь трек ещё раз 👇",
            parse_mode="HTML", reply_markup=conditions_kb(),
        )
        return
    a = m.audio
    pending[m.from_user.id] = {
        "file_id": a.file_id,
        "filename": a.file_name or "track.mp3",
        "title": a.title or a.file_name or "Без названия",
        "performer": a.performer,
        "raw_title": a.title,
    }
    await m.answer(
        "🖼 <b>Добавь обложку к треку</b>\n\n"
        "Отправь картинку сообщением (как фото).\n"
        "Если обложки нет, нажми кнопку снизу 👇",
        parse_mode="HTML", reply_markup=skip_kb,
    )


async def publish(user, msg: Message, photo=None):
    p = pending.pop(user.id, None)
    if not p:
        await msg.answer("Сначала отправь трек 🎵")
        return
    author = f"@{user.username}" if user.username else user.full_name
    tid = db.execute("insert into tracks(author, title, author_id, file_id, created) values(?, ?, ?, ?, ?)",
                     (author, p["title"], user.id, p["file_id"], int(time.time()))).lastrowid
    db.execute("insert or ignore into artists(user_id, name, tg) values(?, ?, ?)",
               (user.id, user.full_name, user.username or ""))
    db.commit()

    if photo:
        post = await bot.send_photo(CHANNEL_ID, photo[-1].file_id,
                                    caption=caption(tid), parse_mode="HTML", reply_markup=rating_kb(tid))
        await bot.send_audio(CHANNEL_ID, p["file_id"], reply_to_message_id=post.message_id)
        mid = post.message_id
    else:
        sent = await bot.send_audio(CHANNEL_ID, p["file_id"],
                                    caption=caption(tid), parse_mode="HTML", reply_markup=rating_kb(tid))
        mid = sent.message_id
    db.execute("update tracks set msg_id=? where id=?", (mid, tid))
    db.commit()
    await msg.answer(
        "✅ <b>Готово! Твой трек опубликован</b>\n\n"
        f"🎵 <b>{html.escape(p['title'])}</b>\n"
        "⭐ Слушатели уже могут поставить ему оценку от 1 до 10\n\n"
        "🎧 Смотри в канале: t.me/new_zvuk\n"
        "🔥 Хочешь выложить ещё? Жми «Загрузить трек» внизу 👇",
        parse_mode="HTML", reply_markup=main_kb,
    )


@dp.message(F.photo)
async def on_photo(m: Message):
    if m.from_user.id in card_state:
        if CARD_STEPS[card_state[m.from_user.id]["i"]][0] == "photo":
            await card_next(m, m.from_user, m.photo[-1].file_id)
        return
    await publish(m.from_user, m, m.photo)


@dp.callback_query(F.data == "skip")
async def on_skip(cb: CallbackQuery):
    await cb.answer()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await publish(cb.from_user, cb.message, None)


@dp.callback_query(F.data.startswith("r:"))
async def on_rate(cb: CallbackQuery):
    _, tid, score = cb.data.split(":")
    tid, score = int(tid), int(score)
    db.execute("insert or replace into votes values(?, ?, ?)", (tid, cb.from_user.id, score))
    db.commit()
    try:
        await cb.message.edit_caption(caption=caption(tid), parse_mode="HTML", reply_markup=rating_kb(tid))
    except TelegramBadRequest:
        pass
    await cb.answer(f"Твоя оценка: {score}")


@dp.message(Command("bio", "sc"))
async def profile_cmd(m: Message, command: CommandObject):
    if not command.args:
        await m.answer(f"Напиши так: /{command.command} твой текст")
        return
    db.execute("insert or ignore into artists(user_id, name, tg) values(?, ?, ?)",
               (m.from_user.id, m.from_user.full_name, m.from_user.username or ""))
    col = "bio" if command.command == "bio" else "sc"
    db.execute(f"update artists set {col}=? where user_id=?", (command.args[:300], m.from_user.id))
    db.commit()
    await m.answer("Сохранено ✅")


# ---------- Карточка артиста: диалог в боте ----------
CARD_STEPS = [
    ("name", "💎 <b>Как тебя называть?</b>\nИмя артиста или название проекта."),
    ("photo", "📷 <b>Пришли фото для карточки.</b>\nНеобязательно твоё, главное чтобы была."),
    ("bio", "🤪 <b>О себе:</b> пара предложений."),
    ("tgk", "📲 <b>Ссылка на твой тгк.</b>\nБесплатная реклама, если выложишь пост про «Новый звук»."),
    ("sc", "🌟 <b>Ссылка на SoundCloud.</b>\nБесплатная реклама, если подпишешься: https://on.soundcloud.com/1AncI07y5ufod0bxp6"),
    ("tiktok", "1️⃣ <b>Ссылка на TikTok.</b>\nБесплатная реклама, если подписан: http://tiktok.com/@youngage11111"),
    ("ym", "🎼 <b>Яндекс Музыка:</b> ссылка, если есть."),
    ("spotify", "🎧 <b>Spotify:</b> ссылка, если есть."),
    ("vk", "💜 <b>VK:</b> ссылка, если есть."),
    ("ig", "🌐 <b>Instagram:</b> ссылка, если есть."),
]
LINKS = {"tgk", "sc", "tiktok", "ym", "spotify", "vk", "ig"}
db.execute("create table if not exists cstate(user_id integer primary key, i int, d text)")
db.commit()


class CardState:
    """Шаги диалога хранятся в базе, чтобы переживать перезапуск бота."""
    def __contains__(self, uid):
        return db.execute("select 1 from cstate where user_id=?", (uid,)).fetchone() is not None

    def __getitem__(self, uid):
        i, d = db.execute("select i, d from cstate where user_id=?", (uid,)).fetchone()
        return {"i": i, "d": json.loads(d)}

    def __setitem__(self, uid, st):
        db.execute("insert or replace into cstate values(?, ?, ?)", (uid, st["i"], json.dumps(st["d"])))
        db.commit()

    def pop(self, uid):
        st = self[uid]
        db.execute("delete from cstate where user_id=?", (uid,))
        db.commit()
        return st


card_state = CardState()
skip_card_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⏭ Пропустить", callback_data="cskip")]])


async def card_ask(msg, uid):
    text = CARD_STEPS[card_state[uid]["i"]][1]
    try:
        await msg.answer(text, parse_mode="HTML", reply_markup=skip_card_kb)
    except Exception as e:
        print("Ошибка вопроса карточки:", repr(e))
        await msg.answer(re.sub(r"<.*?>", "", text), reply_markup=skip_card_kb)


async def card_next(msg, user, value=None):
    st = card_state[user.id]
    key = CARD_STEPS[st["i"]][0]
    if value:
        if key in LINKS:
            value = value.strip()[:300]
            if value.startswith("@") and key == "tgk":
                value = "https://t.me/" + value[1:]
            elif not value.startswith(("http://", "https://")):
                value = "https://" + value
        st["d"][key] = value[:300] if key != "photo" else value
    st["i"] += 1
    card_state[user.id] = st
    if st["i"] < len(CARD_STEPS):
        await card_ask(msg, user.id)
        return
    d = card_state.pop(user.id)["d"]
    db.execute("insert or ignore into artists(user_id, name, tg) values(?, ?, ?)",
               (user.id, user.full_name, user.username or ""))
    db.execute("""update artists set name=?, tg=?, bio=?, tgk=?, sc=?, tiktok=?, ym=?, spotify=?, vk=?, ig=?, card=1
                  where user_id=?""", (d.get("name") or user.full_name, user.username or "", d.get("bio", ""),
                                       d.get("tgk", ""), d.get("sc", ""), d.get("tiktok", ""), d.get("ym", ""),
                                       d.get("spotify", ""), d.get("vk", ""), d.get("ig", ""), user.id))
    if d.get("photo"):
        db.execute("update artists set photo=? where user_id=?", (d["photo"], user.id))
    db.commit()
    await msg.answer("✅ <b>Карточка готова!</b> Она появилась в приложении «Новый звук».\n"
                     "Твои треки подтянутся сами: все, что ты публикуешь через бота.",
                     parse_mode="HTML", reply_markup=main_kb)


@dp.errors()
async def on_error(event):
    print("Ошибка в обработчике:", repr(event.exception))
    return True


@dp.message(F.text == CARD_BTN)
async def card_start(m: Message):
    card_state[m.from_user.id] = {"i": 0, "d": {}}
    await m.answer("Создаём карточку музыканта. Любой шаг можно пропустить 👇")
    await card_ask(m, m.from_user.id)


@dp.message(F.text, lambda m: m.from_user.id in card_state)
async def card_text(m: Message):
    if CARD_STEPS[card_state[m.from_user.id]["i"]][0] == "photo":
        await m.answer("Пришли именно картинку или нажми «Пропустить».")
        return
    await card_next(m, m.from_user, m.text)


@dp.callback_query(F.data == "cskip")
async def card_skip(cb: CallbackQuery):
    if cb.from_user.id not in card_state:
        await cb.answer("Сессия сбросилась. Нажми «🎤 Карточка артиста» и начни заново.", show_alert=True)
        return
    await cb.answer()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await card_next(cb.message, cb.from_user, None)


async def photo_route(req):
    r = db.execute("select photo from artists where user_id=? and card=1", (int(req.match_info["uid"]),)).fetchone()
    if not r or not r[0]:
        return web.Response(status=404)
    buf = await bot.download(r[0])
    return web.Response(body=buf.read(), content_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


# ---------- Mini App: сервер и API ----------
def user_from_init(data: str):
    d = dict(parse_qsl(data, keep_blank_values=True))
    h = d.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not h or not hmac.compare_digest(hmac.new(key, check.encode(), hashlib.sha256).hexdigest(), h):
        return None
    if time.time() - int(d.get("auth_date", 0)) > 86400 or "user" not in d:
        return None
    return json.loads(d["user"])


def err(msg, status):
    return web.json_response({"error": msg}, status=status)


async def api_bootstrap(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    tracks = [{"id": r[0], "title": r[1], "aid": r[2], "d": r[3] or 0, "avg": round(r[4] or 0, 2), "n": r[5]}
              for r in db.execute("""select t.id, t.title, t.author_id, t.created,
                (select avg(score) from votes where track_id=t.id), (select count(*) from votes where track_id=t.id)
                from tracks t join artists a on a.user_id=t.author_id order by t.id desc limit 300""")]
    keys = ("id", "name", "tg", "bio", "tgk", "sc", "tiktok", "ym", "spotify", "vk", "ig")
    artists = [{**{k: (v or "") for k, v in zip(keys, r)}, "ph": bool(r[11]), "card": bool(r[12])}
               for r in db.execute("select user_id, name, tg, bio, tgk, sc, tiktok, ym, spotify, vk, ig, photo, card from artists")]
    pl = [r[0] for r in db.execute("select track_id from playlist where user_id=?", (u["id"],))]
    votes = {str(a): b for a, b in db.execute("select track_id, score from votes where user_id=?", (u["id"],))}
    return web.json_response({"me": {"aid": u["id"]}, "tracks": tracks, "artists": artists, "playlist": pl, "votes": votes})


async def api_rate(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    b = await req.json()
    tid, score = int(b.get("track", 0)), int(b.get("score", 0))
    row = db.execute("select author_id, msg_id from tracks where id=?", (tid,)).fetchone()
    if not row:
        return err("Трек не найден", 404)
    if row[0] == u["id"]:
        return err("Свои треки оценивать нельзя", 403)
    if not 1 <= score <= 10:
        return err("Оценка должна быть от 1 до 10", 400)
    db.execute("insert or replace into votes values(?, ?, ?)", (tid, u["id"], score))
    db.commit()
    avg, n = db.execute("select avg(score), count(*) from votes where track_id=?", (tid,)).fetchone()
    if row[1]:
        try:
            await bot.edit_message_caption(chat_id=CHANNEL_ID, message_id=row[1], caption=caption(tid),
                                           parse_mode="HTML", reply_markup=rating_kb(tid))
        except Exception as e:
            print("Не обновилась подпись:", e)
    return web.json_response({"avg": round(avg, 2), "n": n})


async def api_playlist(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    b = await req.json()
    tid = int(b.get("track", 0))
    if not db.execute("select 1 from tracks where id=?", (tid,)).fetchone():
        return err("Трек не найден", 404)
    if b.get("on"):
        db.execute("insert or ignore into playlist values(?, ?)", (u["id"], tid))
    else:
        db.execute("delete from playlist where user_id=? and track_id=?", (u["id"], tid))
    db.commit()
    return web.json_response({"ok": True})


async def index(req):
    return web.FileResponse(os.path.join(os.path.dirname(os.path.abspath(__file__)), "miniapp", "index.html"),
                            headers={"Cache-Control": "no-store"})


async def main():
    app = web.Application()
    app.add_routes([web.get("/", index), web.get("/photo/{uid}", photo_route), web.get("/api/bootstrap", api_bootstrap),
                    web.post("/api/rate", api_rate), web.post("/api/playlist", api_playlist)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 3000))).start()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
