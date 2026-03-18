import asyncio
import html
from typing import List

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message
from aiogram.types import ReplyKeyboardMarkup
from aiogram.enums import ParseMode

from config import load_settings
from d2pt_meta import Dota2ProTrackerMetaService, HeroMeta


router = Router()
_meta_service: Dota2ProTrackerMetaService | None = None


class MetaCb(CallbackData, prefix="meta"):
    kind: str
    limit: int


class HeroPickCb(CallbackData, prefix="hero_pick"):
    action: str
    page: int
    hero: str


def _help_text() -> str:
    return (
        "Я могу показывать актуальную мету по данным dota2protracker.\n\n"
        "Доступные команды:\n"
        "/meta [win|score|delta_win|delta_pick] [N] — топ героев (N по умолчанию 10)\n"
        "/hero <название> — карточка героя (pick/win + дельты + место в рейтинге)\n"
        "/meta refresh — обновить данные прямо сейчас\n\n"
        "Также можно пользоваться кнопками внизу."
    )


def _keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Pick top 5",
                    callback_data=MetaCb(kind="pick", limit=5).pack(),
                ),
                InlineKeyboardButton(
                    text="Pick top 10",
                    callback_data=MetaCb(kind="pick", limit=10).pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Win top 5",
                    callback_data=MetaCb(kind="win", limit=5).pack(),
                )
            ],
            [
                InlineKeyboardButton(
                    text="Win top 10",
                    callback_data=MetaCb(kind="win", limit=10).pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Рост win",
                    callback_data=MetaCb(kind="delta_win", limit=10).pack(),
                ),
                InlineKeyboardButton(
                    text="Рост pick",
                    callback_data=MetaCb(kind="delta_pick", limit=10).pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Сила (win*pick)",
                    callback_data=MetaCb(kind="score", limit=10).pack(),
                ),
                InlineKeyboardButton(
                    text="Обновить кеш",
                    callback_data=MetaCb(kind="refresh", limit=10).pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Выбрать героя",
                    callback_data=HeroPickCb(action="list", page=0, hero="").pack(),
                )
            ],
        ]
    )


def _reply_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Pick top 10"), KeyboardButton(text="Win top 10")],
            [KeyboardButton(text="Рост pick"), KeyboardButton(text="Рост win")],
            [KeyboardButton(text="Сила (win*pick)"), KeyboardButton(text="Выбрать героя")],
            [KeyboardButton(text="Обновить кеш")],
        ],
        resize_keyboard=True,
        one_time_keyboard=False,
    )


def _parse_meta_command(tokens: list[str]) -> tuple[str, int]:
    kind = "pick"
    limit = 10

    for t in tokens[1:]:
        tl = t.lower()
        if tl in {"win", "w"}:
            kind = "win"
        elif tl in {"score", "best", "power"}:
            kind = "score"
        elif tl in {"delta_win", "growth_win", "win_delta"}:
            kind = "delta_win"
        elif tl in {"delta_pick", "growth_pick", "pick_delta"}:
            kind = "delta_pick"
        else:
            try:
                limit = int(tl)
            except ValueError:
                pass

    return kind, max(1, min(limit, 50))


def _format_top_html(title: str, top: List[HeroMeta]) -> str:
    lines: List[str] = [f"<b>{html.escape(title)}</b>"]
    for i, hero in enumerate(top, start=1):
        hero_name = html.escape(hero.hero)
        pick_delta = (
            f" ({hero.pick_delta:+.1f}%)" if hero.pick_delta is not None else ""
        )
        win_delta = (
            f" ({hero.win_delta:+.1f}%)" if hero.win_delta is not None else ""
        )
        lines.append(
            f"{i}) <b>{hero_name}</b> — "
            f"<i>pick</i>: {hero.pick_rate:.1f}%{pick_delta}, "
            f"<i>win</i>: {hero.win_rate:.1f}%{win_delta}"
        )
    return "\n".join(lines)


@router.message(Command("start"))
async def start_handler(message: Message) -> None:
    await message.answer(_help_text(), reply_markup=_reply_keyboard())


@router.message(Command("meta"))
async def meta_handler(message: Message) -> None:
    text = (message.text or "").strip()
    tokens = text.split()

    if len(tokens) >= 2 and tokens[1].lower() == "refresh":
        assert _meta_service is not None
        service = _meta_service
        await message.answer("Обновляю мету...")
        await service.force_refresh()

    assert _meta_service is not None
    service = _meta_service
    kind, limit = _parse_meta_command(tokens)
    top: List[HeroMeta] = await service.get_top(kind=kind, limit=limit)

    if not top:
        await message.answer("Не удалось получить мету. Попробуй позже.")
        return

    title_map = {
        "pick": "Топ по pick rate",
        "win": "Топ по win rate",
        "score": "Топ по силе (win*pick)",
        "delta_pick": "Топ по росту pick",
        "delta_win": "Топ по росту win",
    }
    title = title_map.get(kind, "Топ")
    caption = f"{title} (dota2protracker)\n\nВыбери вариант кнопками ниже:"
    text_html = _format_top_html(caption, top)

    top1 = top[0]
    if top1.image_url:
        await message.answer_photo(
            photo=top1.image_url,
            caption=text_html,
            reply_markup=_reply_keyboard(),
            parse_mode=ParseMode.HTML,
        )
    else:
        await message.answer(text_html, reply_markup=_reply_keyboard(), parse_mode=ParseMode.HTML)


@router.callback_query(MetaCb.filter())
async def meta_callback_handler(call: CallbackQuery, callback_data: MetaCb) -> None:
    assert _meta_service is not None
    service = _meta_service

    kind = callback_data.kind
    limit = callback_data.limit
    await call.answer()

    if kind == "refresh":
        await service.force_refresh()
        top = await service.get_top(kind="pick", limit=10)
        title = "Обновленная мета: топ по pick rate"
    else:
        top = await service.get_top(kind=kind, limit=limit)
        title = (
            "Топ по pick rate"
            if kind == "pick"
            else "Топ по win rate"
            if kind == "win"
            else "Топ по росту win"
            if kind == "delta_win"
            else "Топ по росту pick"
            if kind == "delta_pick"
            else "Топ по силе (win*pick)"
        )

    if not top:
        await call.message.answer("Не удалось получить мету. Попробуй позже.", reply_markup=_reply_keyboard())
        return

    caption = f"{title} (dota2protracker)"
    text_html = _format_top_html(caption, top)

    top1 = top[0]
    if top1.image_url:
        await call.message.answer_photo(
            photo=top1.image_url,
            caption=text_html,
            reply_markup=_reply_keyboard(),
            parse_mode=ParseMode.HTML,
        )
    else:
        await call.message.answer(text_html, reply_markup=_reply_keyboard(), parse_mode=ParseMode.HTML)


def _hero_list_keyboard(heroes: List[str], page: int, page_size: int = 8) -> InlineKeyboardMarkup:
    total_pages = max(1, (len(heroes) + page_size - 1) // page_size)
    page = max(0, min(page, total_pages - 1))
    start = page * page_size
    items = heroes[start : start + page_size]

    inline_keyboard: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for i, hero in enumerate(items, start=1):
        row.append(
            InlineKeyboardButton(
                text=hero,
                callback_data=HeroPickCb(action="show", page=page, hero=hero).pack(),
            )
        )
        if i % 2 == 0:
            inline_keyboard.append(row)
            row = []
    if row:
        inline_keyboard.append(row)

    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(
            InlineKeyboardButton(
                text="Назад",
                callback_data=HeroPickCb(action="list", page=page - 1, hero="").pack(),
            )
        )
    if page + 1 < total_pages:
        nav.append(
            InlineKeyboardButton(
                text="Дальше",
                callback_data=HeroPickCb(action="list", page=page + 1, hero="").pack(),
            )
        )
    if nav:
        inline_keyboard.append(nav)

    inline_keyboard.append(
        [
            InlineKeyboardButton(
                text="В меню",
                callback_data=HeroPickCb(action="list", page=0, hero="").pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=inline_keyboard)


@router.callback_query(HeroPickCb.filter())
async def hero_pick_callback_handler(call: CallbackQuery, callback_data: HeroPickCb) -> None:
    assert _meta_service is not None
    service = _meta_service
    await call.answer()

    if callback_data.action == "list":
        heroes = await service.list_heroes()
        kb = _hero_list_keyboard(heroes, page=callback_data.page)
        await call.message.answer(
            f"<b>Выберите героя</b> (страница {callback_data.page + 1})",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return

    if callback_data.action == "show":
        hero = callback_data.hero.strip()
        hero_meta = await service.get_hero(hero)
        if hero_meta is None:
            await call.message.answer("Не нашёл героя.")
            return

        rank_pick = await service.get_rank("pick", hero_meta.hero)
        rank_win = await service.get_rank("win", hero_meta.hero)
        rank_score = await service.get_rank("score", hero_meta.hero)

        caption_lines = [
            f"<b>{html.escape(hero_meta.hero)}</b>",
            "",
            f"<i>pick</i>: {hero_meta.pick_rate:.1f}%"
            + (f" ({hero_meta.pick_delta:+.1f}%)" if hero_meta.pick_delta is not None else ""),
            f"<i>win</i>: {hero_meta.win_rate:.1f}%"
            + (f" ({hero_meta.win_delta:+.1f}%)" if hero_meta.win_delta is not None else ""),
            "",
            f"Места: pick #{rank_pick or '-'}, win #{rank_win or '-'}, сила #{rank_score or '-'}",
        ]
        await call.message.answer_photo(
            photo=hero_meta.image_url,
            caption="\n".join(caption_lines),
            parse_mode=ParseMode.HTML,
            reply_markup=_reply_keyboard(),
        )

@router.message(Command("hero"))
async def hero_handler(message: Message) -> None:
    assert _meta_service is not None
    service = _meta_service

    query = (message.text or "").strip()
    tokens = query.split(maxsplit=1)
    if len(tokens) < 2:
        await message.answer("Пример: /hero Razor или /hero Shadow Fiend")
        return

    hero_query = tokens[1].strip()
    hero = await service.get_hero(hero_query)
    if hero is None:
        await message.answer("Не нашёл героя в текущей мета-таблице.")
        return

    rank_pick = await service.get_rank("pick", hero.hero)
    rank_win = await service.get_rank("win", hero.hero)
    rank_score = await service.get_rank("score", hero.hero)

    caption_lines = [
        f"<b>{html.escape(hero.hero)}</b>",
        "",
        f"<i>pick</i>: {hero.pick_rate:.1f}%"
        + (f" ({hero.pick_delta:+.1f}%)" if hero.pick_delta is not None else ""),
        f"<i>win</i>: {hero.win_rate:.1f}%"
        + (f" ({hero.win_delta:+.1f}%)" if hero.win_delta is not None else ""),
        "",
        f"Места: pick #{rank_pick or '-'}, win #{rank_win or '-'}, сила #{rank_score or '-'}",
        "",
        "Выбери топ-кнопками ниже:",
    ]
    caption = "\n".join(caption_lines)

    if hero.image_url:
        await message.answer_photo(
            photo=hero.image_url,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=_reply_keyboard(),
        )
    else:
        await message.answer(caption, parse_mode=ParseMode.HTML, reply_markup=_reply_keyboard())


async def _send_meta_by_kind(message: Message, service: Dota2ProTrackerMetaService, kind: str, limit: int) -> None:
    top = await service.get_top(kind=kind, limit=limit)
    if not top:
        await message.answer("Не удалось получить мету. Попробуй позже.", reply_markup=_reply_keyboard())
        return

    title_map = {
        "pick": "Топ по pick rate",
        "win": "Топ по win rate",
        "score": "Топ по силе (win*pick)",
        "delta_pick": "Топ по росту pick",
        "delta_win": "Топ по росту win",
    }
    title = title_map.get(kind, "Топ")
    caption = f"{title} (dota2protracker)"
    text_html = _format_top_html(caption, top)

    top1 = top[0]
    if top1.image_url:
        await message.answer_photo(
            photo=top1.image_url,
            caption=text_html,
            parse_mode=ParseMode.HTML,
            reply_markup=_reply_keyboard(),
        )
    else:
        await message.answer(text_html, parse_mode=ParseMode.HTML, reply_markup=_reply_keyboard())


@router.message(lambda m: (m.text or "").strip() == "Pick top 10")
async def reply_pick_top_10(message: Message) -> None:
    assert _meta_service is not None
    await _send_meta_by_kind(message, _meta_service, kind="pick", limit=10)


@router.message(lambda m: (m.text or "").strip() == "Win top 10")
async def reply_win_top_10(message: Message) -> None:
    assert _meta_service is not None
    await _send_meta_by_kind(message, _meta_service, kind="win", limit=10)


@router.message(lambda m: (m.text or "").strip() == "Рост pick")
async def reply_delta_pick(message: Message) -> None:
    assert _meta_service is not None
    await _send_meta_by_kind(message, _meta_service, kind="delta_pick", limit=10)


@router.message(lambda m: (m.text or "").strip() == "Рост win")
async def reply_delta_win(message: Message) -> None:
    assert _meta_service is not None
    await _send_meta_by_kind(message, _meta_service, kind="delta_win", limit=10)


@router.message(lambda m: (m.text or "").strip() == "Сила (win*pick)")
async def reply_score(message: Message) -> None:
    assert _meta_service is not None
    await _send_meta_by_kind(message, _meta_service, kind="score", limit=10)


@router.message(lambda m: (m.text or "").strip() == "Обновить кеш")
async def reply_refresh(message: Message) -> None:
    assert _meta_service is not None
    await message.answer("Обновляю мету...")
    await _meta_service.force_refresh()
    await _send_meta_by_kind(message, _meta_service, kind="pick", limit=10)


@router.message(lambda m: (m.text or "").strip() == "Выбрать героя")
async def reply_pick_hero(message: Message) -> None:
    assert _meta_service is not None
    heroes = await _meta_service.list_heroes()
    kb = _hero_list_keyboard(heroes, page=0)
    await message.answer(
        "<b>Выберите героя</b> (страница 1)",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )


async def run_bot() -> None:
    settings = load_settings()
    bot = Bot(token=settings.bot_token)
    dp = Dispatcher()

    meta_service = Dota2ProTrackerMetaService(settings)
    global _meta_service
    _meta_service = meta_service

    dp.include_router(router)
    try:
        await meta_service.get_top(kind="pick", limit=1)
    except Exception:
        pass

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(run_bot())

