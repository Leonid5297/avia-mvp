import asyncio
import logging
from datetime import date

from aiormq.exceptions import AMQPError
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings
from django.utils import timezone
from redis.exceptions import RedisError

from . import broker, services


logger = logging.getLogger(__name__)


class ChatConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.watchdog = None
        self.current_task_id = None
        self.last_message_id = 0
        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        browser_session = self.scope["session"]
        allowed = await database_sync_to_async(browser_session.get)("ai_chat_id")
        if allowed != str(self.session_id) or not settings.AI_RABBITMQ_URL or not settings.AI_INTERNAL_TOKEN:
            await self.close(code=4403)
            return
        self.chat_group = services.group_name(self.session_id)
        await self.channel_layer.group_add(self.chat_group, self.channel_name)
        await self.accept()
        await self._send_snapshot()

    async def disconnect(self, code):
        if self.watchdog is not None:
            self.watchdog.cancel()
        if getattr(self, "chat_group", None):
            await self.channel_layer.group_discard(self.chat_group, self.channel_name)

    async def _send_snapshot(self):
        state = await database_sync_to_async(services.snapshot)(self.session_id)
        if state["messages"]:
            self.last_message_id = state["messages"][-1]["id"]
        await self.send_json({"type": "snapshot", **state})
        self._watch(state["task"])

    def _watch(self, task):
        if self.watchdog is not None:
            self.watchdog.cancel()
        self.watchdog = None
        self.current_task_id = task["id"] if task else None
        if task and task["status"] in services.ACTIVE:
            self.watchdog = asyncio.create_task(self._timeout(task["remaining"]))

    async def _timeout(self, remaining):
        await asyncio.sleep(remaining + 0.1)
        self.watchdog = None
        await self._send_snapshot()

    async def receive_json(self, content, **kwargs):
        text = content.get("text") if isinstance(content, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > 2000:
            await self.send_json({"type": "error", "error": "Введите сообщение до 2000 символов."})
            return

        today = timezone.localdate()
        try:
            browser_date = date.fromisoformat(content.get("today", ""))
            if abs((today - browser_date).days) <= 1:
                today = browser_date
        except (ValueError, TypeError):
            pass

        try:
            cancelled, job, message = await database_sync_to_async(services.enqueue_message)(
                self.session_id, text.strip(), self.channel_name, today.isoformat(),
            )
        except services.ChatLimit as error:
            await self.send_json({"type": "error", "error": str(error)})
            return

        if cancelled:
            try:
                await broker.cancel(cancelled)
            except RedisError:
                logger.warning("Не удалось записать флаг отмены задачи чата")

        task = {"id": job["task_id"], "status": "pending", "remaining": settings.AI_CHAT_TIMEOUT}
        try:
            await self.channel_layer.group_send(self.chat_group, {"type": "ai.started", "task": task, "message": message})
            await broker.publish(job)
        except (AMQPError, TimeoutError, OSError, RedisError) as error:
            logger.warning("Не удалось поставить задачу чата в очередь (%s)", type(error).__name__)
            state = await database_sync_to_async(services.finish)(
                job["task_id"], error="Чат временно недоступен. Попробуйте ещё раз.",
            )
            if state:
                try:
                    await self.channel_layer.group_send(self.chat_group, {"type": "ai.result", **state})
                except RedisError:
                    await self.send_json({"type": "result", **state})

    async def ai_started(self, event):
        if event["message"]["id"] <= self.last_message_id:
            return
        self.last_message_id = event["message"]["id"]
        self._watch(event["task"])
        await self.send_json({**event, "type": "started"})

    async def ai_chunk(self, event):
        await self.send_json({**event, "type": "chunk"})

    async def ai_reset(self, event):
        await self.send_json({**event, "type": "reset"})

    async def ai_result(self, event):
        if event["task"]["id"] == self.current_task_id:
            self._watch(event["task"])
        await self.send_json({**event, "type": "result"})
