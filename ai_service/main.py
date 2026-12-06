import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4

import aio_pika
import httpx
from channels_redis.core import RedisChannelLayer
from dotenv import load_dotenv
from fastapi import FastAPI, Response
from openai import AsyncOpenAI, OpenAIError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from .assistant import answer
from .demo import answer_demo


load_dotenv(Path(__file__).with_name(".env"))
logger = logging.getLogger(__name__)
TASK_TIMEOUT = 60
OPENAI_BILLING_ERRORS = {
    "credit_balance_exhausted": "На балансе OpenAI API закончились кредиты.",
    "insufficient_quota": "OpenAI API отклонил запрос из-за баланса или лимита расходов.",
    "billing_hard_limit_reached": "Достигнут лимит расходов OpenAI API.",
    "organization_usage_limit_exceeded": "Достигнут лимит использования OpenAI API.",
    "organization_spend_limit_exceeded": "Достигнут лимит расходов организации OpenAI API.",
    "project_spend_limit_exceeded": "Достигнут лимит расходов проекта OpenAI API.",
    "api_key_spend_limit_exceeded": "Достигнут лимит расходов ключа OpenAI API.",
}


class TaskCancelled(Exception):
    pass


async def announce_worker(redis, rabbit):
    while True:
        try:
            if rabbit.connected.is_set():
                await redis.set("ai:worker:ready", "1", ex=15)
        except RedisError:
            logger.warning("Не удалось обновить статус AI-сервиса")
        await asyncio.sleep(5)


class Worker:
    def __init__(self, http, llm, model, redis, layer, token):
        self.http = http
        self.llm = llm
        self.model = model
        self.redis = redis
        self.layer = layer
        self.headers = {"Authorization": f"Bearer {token}"}

    async def _set_task(self, task_id, action, data):
        for attempt in range(2):
            try:
                response = await self.http.post(
                    f"/api/chat/internal/tasks/{task_id}/{action}/", json=data,
                    headers=self.headers, timeout=3,
                )
                response.raise_for_status()
                return response.json()
            except (httpx.NetworkError, httpx.TimeoutException):
                if attempt:
                    raise
                await asyncio.sleep(0.25)

    async def _emit(self, group, task_id, event_type, **payload):
        try:
            await self.layer.group_send(group, {"type": event_type, "task_id": task_id, **payload})
        except (RedisError, OSError):
            logger.warning("Не удалось передать событие чата через Redis")

    async def consume(self, message):
        try:
            job = json.loads(message.body)
            task_id = job["task_id"]
            group = f"chat_{job['session_id']}"
            created = datetime.fromisoformat(job["created_at"])
            remaining = TASK_TIMEOUT - (datetime.now(timezone.utc) - created).total_seconds()
        except (ValueError, KeyError, TypeError):
            await message.reject(requeue=False)
            return

        attempt = str(uuid4())
        last_check = float("-inf")

        async def check_cancelled():
            nonlocal last_check
            if monotonic() - last_check < 0.2:
                return
            last_check = monotonic()
            try:
                if await self.redis.exists(f"cancelled:{task_id}"):
                    raise TaskCancelled
            except RedisError:
                pass  # Django still checks the active task before saving the reply.

        async def emit(event_type, **payload):
            await self._emit(group, task_id, event_type, **payload)

        claimed = False
        try:
            async with asyncio.timeout(max(0.1, remaining)):
                claim = await self._set_task(task_id, "claim", {
                    "attempt_id": attempt, "redelivered": message.redelivered,
                })
                if not claim["accepted"]:
                    await message.ack()
                    return
                claimed = True
                if self.llm is None:
                    text, params = await answer_demo(job["history"], emit, check_cancelled)
                else:
                    text, params = await answer(self.llm, self.http, self.model, job, emit, check_cancelled)
                await check_cancelled()
                result = {"attempt_id": attempt, "text": text}
                if params is not None:
                    result["route_params"] = params
                saved = await self._set_task(task_id, "finish", result)
            if saved["accepted"]:
                await emit("ai.result", **saved["event"])
            await message.ack()
        except TaskCancelled:
            await message.ack()
        except (TimeoutError, OpenAIError, httpx.HTTPError, KeyError, ValueError, TypeError) as error:
            code = getattr(error, "code", None) if isinstance(error, OpenAIError) else None
            logger.warning("Задача чата %s завершилась ошибкой (%s)", task_id, code or type(error).__name__)
            if claimed:
                detail = ("Ассистент не успел ответить. Отправьте сообщение ещё раз."
                          if isinstance(error, TimeoutError)
                          else OPENAI_BILLING_ERRORS.get(code, "Ассистент временно недоступен. Попробуйте ещё раз."))
                try:
                    saved = await self._set_task(task_id, "finish", {"attempt_id": attempt, "error": detail})
                    if saved["accepted"]:
                        await emit("ai.result", **saved["event"])
                except httpx.HTTPError:
                    logger.warning("Не удалось сохранить статус задачи %s", task_id)
            await message.reject(requeue=False)


@asynccontextmanager
async def lifespan(app):
    demo = os.environ.get("AI_CHAT_DEMO", "").strip().lower() in {"1", "true", "yes", "on"}
    required = ["AI_RABBITMQ_URL", "AI_INTERNAL_TOKEN"]
    if not demo:
        required.append("OPENAI_API_KEY")
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        raise RuntimeError(f"Не заданы переменные: {', '.join(missing)}")
    redis_url = os.environ.get("AI_REDIS_URL") or os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
    layer = RedisChannelLayer(hosts=[redis_url])
    provider = nullcontext() if demo else AsyncOpenAI(timeout=25, max_retries=1)
    try:
        async with (
            httpx.AsyncClient(base_url=os.environ.get("DJANGO_API_URL", "http://127.0.0.1:8000"), timeout=20) as http,
            provider as llm,
            Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1) as redis,
            await aio_pika.connect_robust(os.environ["AI_RABBITMQ_URL"], timeout=8) as rabbit,
        ):
            channel = await rabbit.channel()
            await channel.set_qos(prefetch_count=2)
            exchange = await channel.declare_exchange("ai.dlx", durable=True)
            dead_letters = await channel.declare_queue("ai.dlq", durable=True)
            await dead_letters.bind(exchange, routing_key="ai.failed")
            tasks = await channel.declare_queue("ai.tasks", durable=True, arguments={
                "x-dead-letter-exchange": "ai.dlx", "x-dead-letter-routing-key": "ai.failed",
            })
            worker = Worker(http, llm, os.environ.get("OPENAI_MODEL", "gpt-5.4-mini"), redis, layer,
                            os.environ["AI_INTERNAL_TOKEN"])
            consumer = await tasks.consume(worker.consume)
            app.state.rabbit = rabbit
            app.state.demo = demo
            heartbeat = asyncio.create_task(announce_worker(redis, rabbit))
            try:
                yield
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
                await tasks.cancel(consumer)
    finally:
        await layer.close_pools()


app = FastAPI(title="Авиамаршруты AI", lifespan=lifespan)


@app.get("/health/")
async def health(response: Response):
    healthy = app.state.rabbit.connected.is_set()
    if not healthy:
        response.status_code = 503
    return {"status": "ok" if healthy else "unavailable", "mode": "demo" if app.state.demo else "openai"}
