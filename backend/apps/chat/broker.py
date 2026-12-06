import asyncio
import json

import aio_pika
from django.conf import settings
from redis.asyncio import Redis


async def setup_queues(channel):
    dead_letters = await channel.declare_exchange("ai.dlx", durable=True)
    dead_queue = await channel.declare_queue("ai.dlq", durable=True)
    await dead_queue.bind(dead_letters, routing_key="ai.failed")
    return await channel.declare_queue("ai.tasks", durable=True, arguments={
        "x-dead-letter-exchange": "ai.dlx", "x-dead-letter-routing-key": "ai.failed",
    })


async def publish(job):
    async with asyncio.timeout(5):
        connection = await aio_pika.connect(settings.AI_RABBITMQ_URL)
        async with connection:
            channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
            await setup_queues(channel)
            await channel.default_exchange.publish(aio_pika.Message(
                json.dumps(job, ensure_ascii=False).encode(),
                content_type="application/json",
                message_id=job["task_id"],
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            ), routing_key="ai.tasks", mandatory=True)


async def cancel(task_id):
    async with Redis.from_url(settings.AI_REDIS_URL, socket_connect_timeout=1, socket_timeout=1) as redis:
        await redis.set(f"cancelled:{task_id}", "1", ex=180)
