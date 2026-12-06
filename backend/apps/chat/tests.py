import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from asgiref.testing import ApplicationCommunicator
from channels.layers import get_channel_layer
from django.test import TransactionTestCase, override_settings

from config.asgi import application


@override_settings(
    AI_RABBITMQ_URL="amqp://test/",
    AI_INTERNAL_TOKEN="worker-test-token",
    ALLOWED_HOSTS=["testserver"],
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
)
class ChatFlowTests(TransactionTestCase):
    async def open_socket(self):
        with patch("apps.chat.views.Redis.from_url") as redis:
            redis.return_value.__enter__.return_value.exists.return_value = True
            response = await self.async_client.get("/api/chat/session/")
        session_id = response.json()["session_id"]
        session_cookie = response.cookies["sessionid"].value
        socket = ApplicationCommunicator(application, {
            "type": "websocket", "path": f"/ws/chat/{session_id}/", "headers": [
                (b"cookie", f"sessionid={session_cookie}".encode()),
                (b"origin", b"http://testserver"),
            ],
        })
        await socket.send_input({"type": "websocket.connect"})
        self.assertEqual((await socket.receive_output())["type"], "websocket.accept")
        return socket, session_id

    async def next_event(self, socket):
        return json.loads((await socket.receive_output())["text"])

    async def send_text(self, socket, text):
        await socket.send_input({"type": "websocket.receive", "text": json.dumps({"text": text})})
        return await self.next_event(socket)

    async def worker_request(self, task_id, action, payload):
        return await self.async_client.post(f"/api/chat/internal/tasks/{task_id}/{action}/", payload,
                                           content_type="application/json",
                                           headers={"Authorization": "Bearer worker-test-token"})

    async def test_cancel_stream_and_persist_final_once(self):
        with patch("apps.chat.broker.publish", new_callable=AsyncMock) as publish, patch(
                "apps.chat.broker.cancel", new_callable=AsyncMock) as cancel:
            socket, session_id = await self.open_socket()
            self.assertEqual((await self.next_event(socket))["type"], "snapshot")
            first = (await self.send_text(socket, "Москва → Казань"))["task"]["id"]
            second = (await self.send_text(socket, "Добавь Томск"))["task"]["id"]
            cancel.assert_awaited_once_with(first)
            job = publish.await_args.args[0]
            self.assertEqual([row["content"] for row in job["history"]], ["Москва → Казань", "Добавь Томск"])
            attempt = str(uuid4())
            claim = {"attempt_id": attempt}
            self.assertFalse((await self.worker_request(first, "claim", claim)).json()["accepted"])
            self.assertTrue((await self.worker_request(second, "claim", claim)).json()["accepted"])
            self.assertFalse((await self.worker_request(second, "claim", {"attempt_id": str(uuid4())})).json()["accepted"])

            layer = get_channel_layer()
            await layer.group_send(f"chat_{session_id}", {"type": "ai.chunk", "task_id": second, "text": "Рейс"})
            self.assertEqual((await self.next_event(socket))["text"], "Рейс")

            fin = {"attempt_id": attempt, "text": "Рейс найден."}
            first_finish = (await self.worker_request(second, "finish", fin)).json()["event"]
            repeated = (await self.worker_request(second, "finish", fin)).json()["event"]
            self.assertEqual(first_finish, repeated)
            await layer.group_send(f"chat_{session_id}", {"type": "ai.result", **first_finish})
            self.assertEqual((await self.next_event(socket))["message"]["text"], "Рейс найден.")
            await socket.send_input({"type": "websocket.disconnect", "code": 1000})
            await socket.wait()

            reopened, same_session_id = await self.open_socket()
            snapshot = await self.next_event(reopened)
            self.assertEqual(same_session_id, session_id)
            self.assertEqual([row["text"] for row in snapshot["messages"]],
                             ["Москва → Казань", "Добавь Томск", "Рейс найден."])
            await reopened.send_input({"type": "websocket.disconnect", "code": 1000})
            await reopened.wait()

    async def test_worker_callbacks_require_internal_token(self):
        result = await self.async_client.post(
            f"/api/chat/internal/tasks/{uuid4()}/claim/", {"attempt_id": str(uuid4())},
            content_type="application/json",
        )
        self.assertEqual(result.status_code, 403)
