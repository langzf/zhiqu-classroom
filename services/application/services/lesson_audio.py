"""Shared audio cache for immutable lesson versions."""
import asyncio
from hashlib import sha256
from weakref import WeakValueDictionary

from minio.error import S3Error
from sqlalchemy import select

from application.services import lessons
from application.services.textbook_import import event
from application.services.voice_service import VoiceService
from config import get_settings
from infrastructure.external.minio_client import download_file, upload_file
from infrastructure.persistence.database import async_session_factory
from infrastructure.persistence.models import GeneratedResource
from shared.exceptions import ValidationError

# Only coalesce concurrent renders of the same voice/step, not unrelated cache reads.
_slots = WeakValueDictionary()


async def audio(voice, live, index, profile=None):
    steps = live.content_json["lesson"]["steps"]
    if not 0 <= index < len(steps):
        raise ValidationError("无效步骤")
    profile = profile or await voice.default_profile()
    digest = sha256(f"v1:{profile.id}:{profile.updated_at}".encode()).hexdigest()
    name = f"lessons/{live.id}/{index}/{digest}"
    slot = _slots.setdefault(name, asyncio.Lock())
    async with slot:
        try:
            blob = await download_file(name)
            mime, data = blob.split(b"\n", 1)
            return data, mime.decode()
        except S3Error as exc:
            if exc.code != "NoSuchKey":
                raise
        data, mime = await voice.synthesize(text=steps[index]["speech"], profile_id=profile.id)
        await upload_file(name, mime.encode() + b"\n" + data, "application/octet-stream")
        return data, mime


async def prepare():
    async with async_session_factory() as db:
        meta = GeneratedResource.content_json
        live = await db.scalar(lessons.versions().where(meta["state"].astext == "published",
                                                       meta["audio"].astext == "pending").limit(1))
        if not live:
            return False
        status = "ready"
        try:
            voice = VoiceService(db=db, settings=get_settings())
            row = await lessons.point(db, live.knowledge_point_id)
            if not lessons.current(row, [live]):
                status = "stale"
            else:
                for i in range(len(live.content_json["lesson"]["steps"])):
                    await audio(voice, live, i)
        except Exception as exc:
            status = "failed"
            event("lesson_audio_failed", None, exc, version=str(live.id))
        key = live.id
    async with async_session_factory.begin() as db:
        item = await db.scalar(select(GeneratedResource).where(GeneratedResource.id == key).with_for_update())
        if item and item.content_json["state"] == "published":
            item.content_json = {**item.content_json, "audio": status}
    return True


async def run_worker():
    while True:
        try:
            if not await prepare():
                await asyncio.sleep(5)
        except Exception as exc:
            event("lesson_audio_worker_failed", None, exc)
            await asyncio.sleep(10)
