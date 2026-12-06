REPLIES = (
    "Для зимней поездки я бы предложил Санкт-Петербург, Ярославль, "
    "Нижний Новгород и Казань. Из какого города вы выезжаете и на какие даты планируете поездку?",
    "Понял, выезжаем из Москвы 10 декабря и планируем поездку до 30 декабря. "
    "В конце возвращаемся в Москву?",
    "На 10–30 декабря предлагаю кольцевой маршрут.\n\n"
    "Москва → Санкт-Петербург → Ярославль → Нижний Новгород → Казань → Москва.\n\n"
    "В Санкт-Петербурге можно провести 5 дней, в Ярославле и Нижнем Новгороде — по 3 дня, "
    "а в Казани — 4 дня. Остальное время оставим на дорогу.",
)

ROUTE_PARAMS = {
    "origin": "MOW",
    "destination": "MOW",
    "start_date": "2026-12-10",
    "end_date": "2026-12-30",
    "stops": [
        {"city": "LED", "days": 5},
        {"city": "IAR", "days": 3},
        {"city": "GOJ", "days": 3},
        {"city": "KZN", "days": 4},
    ],
    "transport_modes": ["plane", "train", "bus"],
    "direct_only": False,
}


async def answer_demo(history, emit, check_cancelled):
    completed_turns = sum(row["role"] == "assistant" for row in history)
    final_step = len(REPLIES) - 1
    step = min(completed_turns, final_step)
    text = REPLIES[step]
    await check_cancelled()
    await emit("ai.chunk", text=text)
    return text, ROUTE_PARAMS if step == final_step else None
