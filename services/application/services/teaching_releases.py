"""Release only repository methods. Never load a prompt from the database."""
import asyncio
from dataclasses import asdict

from sqlalchemy import select, text

from agent_runtime import teaching
from application.services.model_config_service import ModelConfigService
from config import get_settings
from infrastructure.persistence.models import AgentVersion
from shared.exceptions import ConflictError, NotFoundError, ValidationError
from shared.logging import report_trace_event
from shared.tutor_context import TutorContext

AGENT = "study_tutor"
BUILTIN = ("guided_math@2", "homework_hint@1", "error_review@1", "review_plan@1")


def _route(model):
    if not model.config_revision or not model.config_id or model.scene_key != "tutor_chat":
        return None
    return teaching.digest([str(model.config_id), model.config_revision, model.temperature,
                            model.max_tokens, model.extra_params])


async def _binding(db):
    try:
        model = await ModelConfigService(db, get_settings()).resolve_model("tutor_chat")
        return _route(model), model.model_name
    except NotFoundError:
        return None, None
    except Exception as exc:
        report_trace_event(level="warn", message="teaching_binding_error",
                           meta={"exceptionType": type(exc).__name__})
        return None, None


def _manifest(skills, route):
    return {"skills": [s.ref for s in skills], "catalog": teaching.fingerprint(skills),
            "model_scene": "tutor_chat", "route": route, "tools": [], "writes": False}


def _review_token(route):
    return teaching.digest([route, teaching.fingerprint(teaching.CATALOG)])


def _validated(row, route):
    if not route:
        return None
    # Only a fresh installation uses the repository defaults. Never override a stop or stale release.
    if row is None:
        return teaching.selection(BUILTIN)
    if row.action not in ("publish", "rollback"):
        return None
    try:
        skills = teaching.selection(row.manifest["skills"])
    except (KeyError, ValueError, TypeError):
        return None
    if row.manifest != _manifest(skills, route) or teaching.digest(row.manifest) != row.checksum:
        return None
    return skills


def _recent():
    return select(AgentVersion).where(AgentVersion.agent_key == AGENT).order_by(AgentVersion.version.desc())


async def overview(db):
    route, name = await _binding(db)
    rows = list(await db.scalars(_recent().limit(50)))
    history = [{
        "version": r.version, "action": r.action, "source_version": r.source_version,
        "skills": _known_refs(r), "compatible": bool(_validated(r, route)),
        "approved_by": r.approved_by, "created_at": r.created_at,
    } for r in rows]
    return {"history": history, "catalog": [asdict(s) for s in teaching.CATALOG],
            "builtin_skills": list(BUILTIN),
            "bound": bool(route), "model_name": name if route else None, "review_token": _review_token(route)}


def _known_refs(row):
    refs = row.manifest.get("skills") if isinstance(row.manifest, dict) else None
    return [s for s in refs if isinstance(s, str) and s in teaching.BY_REF] if isinstance(refs, list) else []


def _selection(refs):
    try:
        return teaching.selection(refs)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None


def preview(data):
    eligible, chosen = teaching.match(_selection(data.skills), data.scene,
                                      data.context.model_dump(exclude_none=True), data.question)
    return {"matched": [s.ref for s in chosen], "guidance": teaching.guidance(eligible, chosen)}


async def release(db, admin, data):
    # Serialize even the initial publication (there is no row to lock yet).
    await db.execute(text("SELECT pg_advisory_xact_lock(609143, 1)"))
    current = await db.scalar(_recent().limit(1))
    version = current.version if current else 0
    if data.expected_version != version:
        raise ConflictError("教学技能已有新版本，请刷新后重新审核")
    if data.action == "disable":
        if (current and current.action == "disable") or data.skills or data.source_version:
            raise ValidationError("当前没有可停用的版本或参数有误")
        manifest = {}
    else:
        route, _ = await _binding(db)
        if not route or data.review_token != _review_token(route):
            raise ConflictError("技能或模型绑定已变化，请检查场景绑定并刷新后重新审核")
        if data.action == "rollback":
            if data.skills or not data.source_version or data.source_version >= version:
                raise ValidationError("请选择历史发布版本")
            source = await db.get(AgentVersion, (AGENT, data.source_version))
            if not source or not _validated(source, route):
                raise ConflictError("历史版本不可用，请重新审核发布")
            manifest = source.manifest
        else:
            if data.source_version:
                raise ValidationError("发布不能指定历史版本")
            manifest = _manifest(_selection(data.skills), route)
    row = AgentVersion(agent_key=AGENT, version=version + 1, action=data.action,
                       source_version=data.source_version, manifest=manifest,
                       checksum=teaching.digest(manifest), approved_by=admin)
    db.add(row)
    await db.flush()
    report_trace_event(level="info", message="teaching_release",
                       meta={"version": row.version, "action": row.action})
    return {"version": row.version}


async def options(db, student):
    if not student:
        return []
    row = await db.scalar(_recent().limit(1))
    if row and row.action == "disable":
        return []
    route, _ = await _binding(db)
    return [{"id": s.ref.split("@")[0], "title": s.title, "subject": s.subject,
             "grades": list(range(s.grades[0], s.grades[1] + 1)) if s.grades != (1, 12) else []}
            for s in _validated(row, route) or []]


async def resolve(db, student, conv, question, model):
    if not student:
        return "", {}
    try:
        async with db.begin_nested():
            async with asyncio.timeout(0.3):
                row = await db.scalar(_recent().limit(1))
        if row and row.action == "disable":
            return "", {}
        skills = _validated(row, _route(model))
        if not skills:
            if row is None:
                return "", {}
            report_trace_event(level="warn", message="teaching_version_stale", meta={"version": row.version})
            return "", {}
        eligible, chosen = teaching.match(skills, conv.scene, TutorContext.from_stored(conv.context), question)
        if not eligible:
            return "", {}
        meta = {"teaching_version": row.version if row else 0, "teaching_skills": [s.ref for s in chosen]}
        report_trace_event(level="info", message="teaching_selected", meta=meta)
        return teaching.guidance(eligible, chosen), meta
    except Exception as exc:
        report_trace_event(level="warn", message="teaching_skipped", meta={"exceptionType": type(exc).__name__})
        return "", {}
