from datetime import timedelta
from math import ceil
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import ChatMessage, ChatSession, ChatTask


ACTIVE = (ChatTask.Status.PENDING, ChatTask.Status.PROCESSING)
HISTORY_LIMIT = 16
TIMEOUT_MESSAGE = "Ассистент не успел ответить. Отправьте сообщение ещё раз."


class ChatLimit(Exception):
    pass


def open_session(http_session, user):
    if user:
        owner_key = f"user:{user.pk}"
    else:
        guest_id = http_session.get("ai_guest_id") or uuid4().hex
        http_session["ai_guest_id"] = guest_id
        owner_key = f"guest:{guest_id}"
    session, _ = ChatSession.objects.get_or_create(owner_key=owner_key, defaults={"user": user})
    http_session["ai_chat_id"] = str(session.pk)
    return session


def group_name(session_id):
    return f"chat_{session_id}"


def _serialize_message(message):
    return {"id": message.pk, "role": message.role, "text": message.text, "route_params": message.route_params}


def _history(session):
    messages = session.messages.order_by("-pk")[:HISTORY_LIMIT]
    return [_serialize_message(message) for message in reversed(messages)]


def _serialize_task(task):
    remaining = settings.AI_CHAT_TIMEOUT - (timezone.now() - task.created_at).total_seconds()
    return {"id": str(task.pk), "status": task.status, "error": task.error,
            "remaining": max(0, ceil(remaining)) if task.status in ACTIVE else 0}


def _expire(task):
    if task.status in ACTIVE and task.created_at + timedelta(seconds=settings.AI_CHAT_TIMEOUT) <= timezone.now():
        task.status = ChatTask.Status.FAILED
        task.error = TIMEOUT_MESSAGE
        task.save(update_fields=["status", "error"])
        return True
    return False


@transaction.atomic
def snapshot(session_id):
    session = ChatSession.objects.select_for_update().get(pk=session_id)
    task = session.tasks.filter(pk=session.active_task_id).first()
    if task:
        _expire(task)
    return {"messages": _history(session), "task": _serialize_task(task) if task else None}


@transaction.atomic
def enqueue_message(session_id, text, channel_name, today):
    session = ChatSession.objects.select_for_update().get(pk=session_id)
    if session.tasks.filter(created_at__gte=timezone.now() - timedelta(minutes=1)).count() >= 10:
        raise ChatLimit("Слишком много сообщений. Попробуйте через минуту.")

    cancelled = session.active_task_id
    if cancelled and not session.tasks.filter(pk=cancelled, status__in=ACTIVE).update(status=ChatTask.Status.CANCELLED):
        cancelled = None

    message = session.messages.create(role=ChatMessage.Role.USER, text=text)
    task = session.tasks.create(last_message=message)
    session.active_task_id = task.pk
    session.save(update_fields=["active_task_id"])
    job = {
        "task_id": str(task.pk), "session_id": str(session.pk), "channel_name": channel_name,
        "message": text, "history": [{"role": row["role"], "content": row["text"][:2000]} for row in _history(session)],
        "last_message_id": message.pk, "user_id": session.user_id, "created_at": task.created_at.isoformat(),
        "today": today,
    }
    return str(cancelled) if cancelled else None, job, _serialize_message(message)


def _lock_task(task_id):
    session_id = ChatTask.objects.filter(pk=task_id).values_list("session_id", flat=True).first()
    if session_id is None:
        return None, None
    session = ChatSession.objects.select_for_update().get(pk=session_id)
    return session, session.tasks.get(pk=task_id)


@transaction.atomic
def claim(task_id, attempt_id, redelivered):
    session, task = _lock_task(task_id)
    if not task or session.active_task_id != task.pk or _expire(task) or task.status not in ACTIVE:
        return False
    if task.status == ChatTask.Status.PROCESSING and task.attempt_id != attempt_id and not redelivered:
        return False
    task.status = ChatTask.Status.PROCESSING
    task.attempt_id = attempt_id
    task.save(update_fields=["status", "attempt_id"])
    return True


@transaction.atomic
def finish(task_id, *, attempt_id=None, text=None, route_params=None, error=""):
    session, task = _lock_task(task_id)
    if not task or session.active_task_id != task.pk:
        return None
    if attempt_id != task.attempt_id:
        return None
    if task.status in (ChatTask.Status.COMPLETED, ChatTask.Status.FAILED):
        return {"task": _serialize_task(task), "message": _serialize_message(task.reply) if task.reply else None}
    if task.status not in ACTIVE:
        return None
    if _expire(task):
        return {"task": _serialize_task(task), "message": None} if error else None
    message = None
    if error:
        task.status = ChatTask.Status.FAILED
        task.error = error
    else:
        task.status = ChatTask.Status.COMPLETED
        message = session.messages.create(role=ChatMessage.Role.ASSISTANT, text=text, route_params=route_params)
        task.reply = message
    task.save(update_fields=["status", "error", "reply"])
    return {"task": _serialize_task(task), "message": _serialize_message(message) if message else None}
