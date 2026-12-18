from typing import Any

import httpx

from .config import settings
from .schemas import TrainingRecord


class UpstreamError(RuntimeError):
    pass


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
        return str(body.get("detail") or body.get("message") or body)
    except ValueError:
        return response.text[:300] or f"HTTP {response.status_code}"


class InfoLibraryClient:
    def __init__(self) -> None:
        self.cookie = ""

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}))
        if self.cookie:
            headers["Cookie"] = self.cookie
        async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
            response = await client.request(method, f"{settings.info_base_url}{path}", headers=headers, **kwargs)
        if response.status_code >= 400:
            raise UpstreamError(f"信息库接口 {path} 返回 {response.status_code}：{_detail(response)}")
        return response

    async def login(self, username: str, password: str) -> dict[str, Any]:
        response = await self._request("POST", "/api/login", data={"username": username, "password": password})
        self.cookie = "; ".join(f"{key}={value}" for key, value in response.cookies.items())
        if not self.cookie:
            raise UpstreamError("信息库登录成功但未返回会话 Cookie")
        me = (await self._request("GET", "/api/me")).json()
        if me.get("role") != "admin":
            raise UpstreamError("培训导入仅允许目标目标目标目标信息库管理员账号操作")
        return me

    async def metadata(self) -> dict[str, Any]:
        meta = (await self._request("GET", "/api/meta")).json()
        outlines = (await self._request("GET", "/api/outlines/map")).json()
        meta["outlines_map"] = outlines
        return meta

    async def import_roster(self, filename: str, workbook: bytes, record: TrainingRecord, dry_run: bool) -> dict[str, Any]:
        year = int(record.training_date[:4])
        companies = {item.company for item in record.attendees if item.company}
        positions = {item.position for item in record.attendees if item.position}
        employee_numbers = {item.employee_no for item in record.attendees if item.employee_no}
        data = {
            "year": str(year),
            "batch_label": f"AI培训导入_{record.training_date}_{record.subject}"[:180],
            "company": next(iter(companies)) if len(companies) == 1 else "",
            "position": next(iter(positions)) if len(positions) == 1 else "",
            "subject": record.subject,
            "date": record.training_date,
            "location": record.location,
            "employee_no": next(iter(employee_numbers)) if len(employee_numbers) == 1 else "",
            "note": record.note,
            "header_row": "1",
            "dry_run": "true" if dry_run else "false",
        }
        response = await self._request(
            "POST",
            "/api/import/roster",
            data=data,
            files={"file": (filename, workbook, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        return response.json()

    async def update_project(self, subject_id: int, record: TrainingRecord) -> dict[str, Any]:
        internal = record.training_type == "internal"
        payload = {
            "training_type": record.training_type,
            "training_provider": "" if internal else record.provider_or_lecturers,
            "instructors": (
                [{"name": part.strip(), "unit": "", "sort_order": index + 1}
                 for index, part in enumerate(record.provider_or_lecturers.replace("；", ";").replace("，", ";").split(";"))
                 if part.strip()]
                if internal else []
            ),
            "category": record.business_category,
        }
        response = await self._request("POST", f"/api/admin/training-projects/{subject_id}", json=payload)
        return response.json()

    async def upload_outline(self, subject_id: int, filename: str, content: bytes, username: str) -> dict[str, Any]:
        response = await self._request(
            "POST",
            f"/api/admin/outline/{subject_id}",
            data={"uploader": username, "note": "本地AI培训信息导入"},
            files={"file": (filename, content, "application/octet-stream")},
        )
        return response.json()


def find_subject_id(meta: dict[str, Any], subject: str) -> int | None:
    target = subject.strip().casefold()
    for item in meta.get("subjects", []):
        name = str(item.get("std_name") or item.get("subject") or "").strip().casefold()
        if name == target:
            return int(item["subject_id"])
    return None
