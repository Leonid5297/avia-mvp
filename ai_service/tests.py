import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

import httpx

from .assistant import answer
from .demo import answer_demo


class Stream:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def __aiter__(self):
        if self.response.output_text:
            yield SimpleNamespace(type="response.output_text.delta", delta=self.response.output_text)

    async def get_final_response(self):
        return self.response


class AssistantTests(IsolatedAsyncioTestCase):
    async def test_demo_advances_after_each_reply_regardless_of_user_text(self):
        history = [{"role": "user", "content": "Хочу в Сочи в июле"}]
        emit = AsyncMock()
        check_cancelled = AsyncMock()
        text, params = await answer_demo(history, emit, check_cancelled)
        self.assertIn("Из какого города", text)
        self.assertIsNone(params)
        emit.assert_awaited_once_with("ai.chunk", text=text)

        history.append({"role": "user", "content": "Ещё одно сообщение до ответа"})
        self.assertEqual(await answer_demo(history, AsyncMock(), check_cancelled), (text, None))

        history.extend([{"role": "assistant", "content": text}, {"role": "user", "content": "Привет"}])
        text, params = await answer_demo(history, AsyncMock(), check_cancelled)
        self.assertIn("возвращаемся в Москву?", text)
        self.assertIsNone(params)

        history.extend([{"role": "assistant", "content": text}, {"role": "user", "content": "Что угодно"}])
        text, params = await answer_demo(history, AsyncMock(), check_cancelled)
        self.assertIn("Москва → Санкт-Петербург → Ярославль → Нижний Новгород → Казань → Москва", text)
        self.assertEqual((params["origin"], params["destination"]), ("MOW", "MOW"))
        self.assertEqual((params["start_date"], params["end_date"]), ("2026-12-10", "2026-12-30"))

        history.extend([{"role": "assistant", "content": text}, {"role": "user", "content": "Спасибо"}])
        self.assertEqual(await answer_demo(history, AsyncMock(), check_cancelled), (text, params))

    async def test_tool_flow_uses_existing_endpoints_and_streams_reply(self):
        params = {"origin": "MOW", "destination": "KZN", "start_date": "2027-01-03",
                  "end_date": "2027-01-05", "stops": [], "transport_modes": ["plane"], "direct_only": False}
        calls = [
            SimpleNamespace(type="function_call", name="search_cities", call_id="city", arguments='{"q":"Казань"}'),
            SimpleNamespace(type="function_call", name="calculate_route", call_id="route", arguments=json.dumps(params)),
        ]
        rounds = iter([
            SimpleNamespace(output=[calls[0]], output_text=""),
            SimpleNamespace(output=[calls[1]], output_text=""),
            SimpleNamespace(output=[], output_text="Нашёл маршрут за 5200 ₽."),
        ])
        inputs = []

        def stream(**options):
            inputs.append(list(options["input"]))
            return Stream(next(rounds))

        requested = []

        def transport(request):
            requested.append((request.method, request.url.path))
            if request.method == "GET":
                return httpx.Response(200, json={"results": [{"name": "Казань", "iata": "KZN"}]})
            self.assertEqual(json.loads(request.content), params)
            found = {"order": [{"name": "Москва"}, {"name": "Казань"}], "legs": [],
                     "total_price": 5200, "complete": True}
            return httpx.Response(200, json={"your": found, "optimal": found, "alternatives": [], "meta": {}})

        emit = AsyncMock()
        job = {"today": "2026-12-05", "history": [{"role": "user", "content": "Найди билет в Казань"}]}
        async with httpx.AsyncClient(base_url="http://testserver", transport=httpx.MockTransport(transport)) as api:
            text, route = await answer(SimpleNamespace(responses=SimpleNamespace(stream=stream)),
                                       api, "test-model", job, emit, AsyncMock())
        self.assertEqual(requested, [("GET", "/api/cities/search"), ("POST", "/api/calculate-route/")])
        self.assertEqual(route, params)
        self.assertIn("5200", text)
        self.assertEqual(inputs[2][-1]["call_id"], "route")
        emit.assert_any_await("ai.chunk", text=text)
