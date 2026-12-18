import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .core import extract_outline_text, extract_roster, make_roster_workbook, merge_manual, normalize_record, validate_record
from .llm import extract_training
from .schemas import DraftUpdate, ImportInput, LoginInput, TrainingRecord
from .upstream import InfoLibraryClient, UpstreamError, find_subject_id


SESSION_COOKIE = "training_import_session"
BASE_DIR = Path(__file__).resolve().parent


@dataclass
class Session:
    client: InfoLibraryClient
    username: str
    expires_at: float


@dataclass
class Draft:
    owner: str
    source_text: str
    record: TrainingRecord
    model_used: str
    roster_name: str
    outline_name: str = ""
    outline_content: bytes = b""
    expires_at: float = 0
    importing: bool = False
    result: dict[str, Any] | None = None
    steps: list[dict[str, Any]] = field(default_factory=list)


SESSIONS: dict[str, Session] = {}
DRAFTS: dict[str, Draft] = {}

app = FastAPI(title="本地AI培训信息导入", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def _cleanup() -> None:
    now = time.time()
    for token, session in list(SESSIONS.items()):
        if session.expires_at <= now:
            SESSIONS.pop(token, None)
    for draft_id, draft in list(DRAFTS.items()):
        if draft.expires_at <= now or draft.owner not in SESSIONS:
            DRAFTS.pop(draft_id, None)


def _session(request: Request) -> tuple[str, Session]:
    _cleanup()
    token = request.cookies.get(SESSION_COOKIE, "")
    session = SESSIONS.get(token)
    if not session:
        raise HTTPException(status_code=401, detail="请使用目标目标目标目标信息库管理员账号登录")
    return token, session


def _draft(draft_id: str, owner: str) -> Draft:
    draft = DRAFTS.get(draft_id)
    if not draft or draft.owner != owner:
        raise HTTPException(status_code=404, detail="导入草稿不存在或已过期，请重新解析资料")
    return draft


async def _read_upload(upload: UploadFile | None) -> tuple[str, bytes]:
    if upload is None or not upload.filename:
        return "", b""
    content = await upload.read(settings.max_upload_bytes + 1)
    await upload.close()
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail=f"单个文件不能超过 {settings.max_upload_bytes // 1024 // 1024} MB")
    return Path(upload.filename).name, content


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
    return response


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/health")
async def health():
    return {"ok": True, "service": "local-ai-training-import", "port": 8100}


@app.post("/api/login")
async def login(payload: LoginInput, response: Response):
    client = InfoLibraryClient()
    try:
        user = await client.login(payload.username, payload.password)
    except UpstreamError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    token = secrets.token_urlsafe(32)
    SESSIONS[token] = Session(client=client, username=user.get("username") or payload.username, expires_at=time.time() + settings.session_hours * 3600)
    response.set_cookie(SESSION_COOKIE, token, max_age=settings.session_hours * 3600, httponly=True, secure=settings.cookie_secure, samesite="strict", path="/")
    return {"username": SESSIONS[token].username, "role": "admin"}


@app.post("/api/logout")
async def logout(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE, "")
    SESSIONS.pop(token, None)
    for draft_id, draft in list(DRAFTS.items()):
        if draft.owner == token:
            DRAFTS.pop(draft_id, None)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/meta")
async def metadata(request: Request):
    _, session = _session(request)
    try:
        meta = await session.client.metadata()
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "username": session.username,
        "writes_enabled": settings.enable_writes,
        "subjects": meta.get("subjects", []),
        "companies": meta.get("companies", []),
        "models": [{"base_url": url, "name": name} for url, name in settings.model_pairs()],
    }


@app.post("/api/parse")
async def parse(
    request: Request,
    description: str = Form(default="", max_length=30000),
    manual: str = Form(default="{}"),
    roster: UploadFile | None = File(default=None),
    outline: UploadFile | None = File(default=None),
):
    token, session = _session(request)
    try:
        manual_record = TrainingRecord.model_validate(json.loads(manual or "{}"))
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"手填字段格式错误：{exc}") from exc
    roster_name, roster_content = await _read_upload(roster)
    outline_name, outline_content = await _read_upload(outline)
    try:
        roster_data = extract_roster(roster_name, roster_content) if roster_content else None
        outline_text = extract_outline_text(outline_name, outline_content) if outline_content else ""
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    manual_text = json.dumps(manual_record.model_dump(exclude={"attendees"}), ensure_ascii=False)
    source_parts = [f"手填字段：{manual_text}"]
    if description.strip():
        source_parts.append(f"补充说明：{description.strip()}")
    if roster_data:
        source_parts.append(f"培训名单：\n{roster_data.text}")
    if outline_text:
        source_parts.append(f"课程大纲：\n{outline_text}")
    source_text = "\n\n".join(source_parts)
    if not description.strip() and not roster_data and not any(manual_record.model_dump(exclude={"attendees"}).values()):
        raise HTTPException(status_code=422, detail="请提供培训说明、培训名单或手填培训字段")

    model_parts = [source_parts[0]]
    if description.strip():
        model_parts.append(source_parts[1])
    if roster_data and roster_data.attendees is None:
        model_parts.append(f"培训名单：\n{roster_data.text[:9000]}")
    if outline_text:
        model_parts.append(f"课程大纲：\n{outline_text[:4000]}")
    model_source = "\n\n".join(model_parts)[:14000]
    try:
        record, model_used = await extract_training(model_source, deterministic_roster=bool(roster_data and roster_data.attendees is not None))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    record = merge_manual(record, manual_record)
    if roster_data and roster_data.attendees is not None:
        record.attendees = roster_data.attendees
    record = normalize_record(record)
    try:
        meta = await session.client.metadata()
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    validation = validate_record(record, source_text=source_text, enforce_evidence=True, meta=meta, has_outline=bool(outline_content))
    draft_id = secrets.token_urlsafe(24)
    DRAFTS[draft_id] = Draft(
        owner=token,
        source_text=source_text[:200000],
        record=record,
        model_used=model_used,
        roster_name=roster_name,
        outline_name=outline_name,
        outline_content=outline_content,
        expires_at=time.time() + settings.draft_hours * 3600,
    )
    return {"draft_id": draft_id, "record": record, "validation": validation, "model_used": model_used, "source_text": source_text[:200000]}


@app.put("/api/drafts/{draft_id}")
async def update_draft(draft_id: str, payload: DraftUpdate, request: Request):
    token, session = _session(request)
    draft = _draft(draft_id, token)
    if draft.importing or draft.result:
        raise HTTPException(status_code=409, detail="该草稿已提交，不能再修改")
    record = normalize_record(payload.record)
    try:
        meta = await session.client.metadata()
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    validation = validate_record(record, meta=meta, has_outline=bool(draft.outline_content))
    draft.record = record
    return {"record": record, "validation": validation}


@app.post("/api/import")
async def confirm_import(payload: ImportInput, request: Request):
    token, session = _session(request)
    draft = _draft(payload.draft_id, token)
    if draft.result:
        return {**draft.result, "idempotent": True}
    if draft.importing:
        raise HTTPException(status_code=409, detail="该批次正在导入，请勿重复提交")
    if payload.confirmation != "确认导入":
        raise HTTPException(status_code=400, detail="缺少用户二次确认，未写入数据库")
    if not settings.enable_writes:
        raise HTTPException(status_code=403, detail="当前为只读预览模式，未写入数据库")
    record = normalize_record(payload.record)
    try:
        meta = await session.client.metadata()
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    validation = validate_record(record, meta=meta, has_outline=bool(draft.outline_content))
    if validation.errors:
        raise HTTPException(status_code=422, detail={"message": "校验未通过，未写入数据库", "errors": validation.errors})
    draft.importing = True
    draft.record = record
    draft.steps = []
    dry_run: dict[str, Any] = {}
    imported: dict[str, Any] = {}
    committed = False
    try:
        filename, workbook = make_roster_workbook(record)
        dry_run = await session.client.import_roster(filename, workbook, record, dry_run=True)
        draft.steps.append({"step": "roster_dry_run", "ok": True})
        imported = await session.client.import_roster(filename, workbook, record, dry_run=False)
        committed = True
        draft.steps.append({"step": "roster_import", "ok": True})
        latest_meta = await session.client.metadata()
        subject_id = find_subject_id(latest_meta, record.subject)
        if subject_id is None:
            draft.steps.append({"step": "project_metadata", "ok": False, "error": "名单已导入，但未找到新科目 ID，请人工设置业务归口、培训类型及讲师/机构"})
        else:
            try:
                await session.client.update_project(subject_id, record)
                draft.steps.append({"step": "project_metadata", "ok": True})
            except UpstreamError as exc:
                draft.steps.append({"step": "project_metadata", "ok": False, "error": str(exc)})
            if draft.outline_content:
                try:
                    await session.client.upload_outline(subject_id, draft.outline_name, draft.outline_content, session.username)
                    draft.steps.append({"step": "outline", "ok": True})
                except UpstreamError as exc:
                    draft.steps.append({"step": "outline", "ok": False, "error": str(exc)})
        draft.result = {
            "ok": True,
            "partial": any(not step["ok"] for step in draft.steps),
            "attendee_count": len(record.attendees),
            "subject": record.subject,
            "model_used": draft.model_used,
            "dry_run": dry_run,
            "import_result": imported,
            "steps": draft.steps,
        }
        return draft.result
    except (UpstreamError, ValueError) as exc:
        draft.steps.append({"step": "import", "ok": False, "error": str(exc)})
        if committed:
            draft.result = {
                "ok": True,
                "partial": True,
                "attendee_count": len(record.attendees),
                "subject": record.subject,
                "model_used": draft.model_used,
                "dry_run": dry_run,
                "import_result": imported,
                "steps": draft.steps,
            }
            return draft.result
        raise HTTPException(status_code=502, detail={"message": "导入未完成，请先核对是否已生成批次，再决定后续操作", "steps": draft.steps}) from exc
    finally:
        draft.importing = False
