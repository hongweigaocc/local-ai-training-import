import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from training_import.schemas import TrainingRecord
from training_import.server import DRAFTS, SESSIONS, app
from training_import.upstream import InfoLibraryClient


@pytest.fixture(autouse=True)
def clear_state():
    SESSIONS.clear()
    DRAFTS.clear()
    yield
    SESSIONS.clear()
    DRAFTS.clear()


@pytest.fixture
def client():
    return TestClient(app)


def roster_file():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["姓名", "工号", "公司", "岗位"])
    sheet.append(["张三", "A001", "一公司", "仓管员"])
    output = io.BytesIO()
    workbook.save(output)
    return ("名单.xlsx", output.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def ai_record():
    return TrainingRecord(
        subject="AI科目", training_date="2026-01-01", business_category="lean", training_type="external",
        provider_or_lecturers="AI机构", location="", attendees=[], note="",
    )


def manual():
    return {
        "subject": "仓储先进先出管理", "training_date": "2026-12-20", "business_category": "logistics",
        "training_type": "internal", "provider_or_lecturers": "总部 王芳", "location": "培训室",
        "note": "测试", "attendees": [],
    }


def mock_login(monkeypatch):
    async def login(self, username, password):
        self.cookie = "session=test"
        return {"username": username, "role": "admin"}
    async def metadata(self):
        return {"subjects": [{"subject_id": 1, "std_name": "仓储先进先出管理"}], "companies": [{"name": "一公司"}], "outlines_map": {"1": {"file_name": "大纲.docx"}}}
    monkeypatch.setattr(InfoLibraryClient, "login", login)
    monkeypatch.setattr(InfoLibraryClient, "metadata", metadata)


def login(client):
    response = client.post("/api/login", json={"username": "admin", "password": "secret"})
    assert response.status_code == 200


def parse(client, monkeypatch):
    async def fake_extract(source_text, deterministic_roster=False):
        assert deterministic_roster is True
        return ai_record(), "fake-local-model"
    monkeypatch.setattr("training_import.server.extract_training", fake_extract)
    import json
    return client.post("/api/parse", data={"manual": json.dumps(manual()), "description": ""}, files={"roster": roster_file()})


def test_first_page_is_login_only(client):
    response = client.get("/")
    assert response.status_code == 200
    assert 'id="login-view"' in response.text
    assert 'id="app-view" hidden' in response.text
    assert 'autocomplete="current-password"' in response.text


def test_non_admin_is_rejected(client, monkeypatch):
    async def reject(self, username, password):
        from training_import.upstream import UpstreamError
        raise UpstreamError("培训导入仅允许目标目标目标目标信息库管理员账号操作")
    monkeypatch.setattr(InfoLibraryClient, "login", reject)
    response = client.post("/api/login", json={"username": "reader", "password": "secret"})
    assert response.status_code == 401


def test_parse_uses_manual_priority_and_deterministic_roster(client, monkeypatch):
    mock_login(monkeypatch)
    login(client)
    response = parse(client, monkeypatch)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["record"]["subject"] == "仓储先进先出管理"
    assert body["record"]["business_category"] == "logistics"
    assert body["record"]["attendees"][0]["name"] == "张三"
    assert body["validation"]["errors"] == []


def test_import_requires_second_confirmation(client, monkeypatch):
    mock_login(monkeypatch)
    calls = []
    async def import_roster(self, *args, **kwargs):
        calls.append(kwargs.get("dry_run"))
        return {"ok": True}
    monkeypatch.setattr(InfoLibraryClient, "import_roster", import_roster)
    login(client)
    draft = parse(client, monkeypatch).json()
    response = client.post("/api/import", json={"draft_id": draft["draft_id"], "record": draft["record"], "confirmation": ""})
    assert response.status_code == 400
    assert calls == []


def test_import_previews_then_commits_and_is_idempotent(client, monkeypatch):
    mock_login(monkeypatch)
    calls = []
    projects = []
    async def import_roster(self, filename, workbook, record, dry_run):
        calls.append(dry_run)
        return {"ok": True, "dry_run": dry_run, "batch_id": 8}
    async def update_project(self, subject_id, record):
        projects.append((subject_id, record.business_category))
        return {"ok": True}
    monkeypatch.setattr(InfoLibraryClient, "import_roster", import_roster)
    monkeypatch.setattr(InfoLibraryClient, "update_project", update_project)
    login(client)
    draft = parse(client, monkeypatch).json()
    payload = {"draft_id": draft["draft_id"], "record": draft["record"], "confirmation": "确认导入"}
    first = client.post("/api/import", json=payload)
    assert first.status_code == 200, first.text
    assert first.json()["ok"] is True
    assert first.json()["partial"] is False
    assert calls == [True, False]
    assert projects == [(1, "logistics")]
    second = client.post("/api/import", json=payload)
    assert second.status_code == 200
    assert second.json()["idempotent"] is True
    assert calls == [True, False]


def test_post_commit_metadata_failure_cannot_duplicate_batch(client, monkeypatch):
    mock_login(monkeypatch)
    calls = []
    metadata_calls = []
    async def metadata(self):
        from training_import.upstream import UpstreamError
        metadata_calls.append(1)
        if len(metadata_calls) == 3:
            raise UpstreamError("模拟：名单写入后元数据读取失败")
        return {"subjects": [{"subject_id": 1, "std_name": "仓储先进先出管理"}], "companies": [], "outlines_map": {"1": {"file_name": "大纲.docx"}}}
    async def import_roster(self, filename, workbook, record, dry_run):
        calls.append(dry_run)
        return {"ok": True, "batch_id": 9}
    monkeypatch.setattr(InfoLibraryClient, "metadata", metadata)
    monkeypatch.setattr(InfoLibraryClient, "import_roster", import_roster)
    login(client)
    draft = parse(client, monkeypatch).json()
    payload = {"draft_id": draft["draft_id"], "record": draft["record"], "confirmation": "确认导入"}
    first = client.post("/api/import", json=payload)
    assert first.status_code == 200
    assert first.json()["partial"] is True
    assert first.json()["import_result"]["batch_id"] == 9
    second = client.post("/api/import", json=payload)
    assert second.json()["idempotent"] is True
    assert calls == [True, False]


def test_new_subject_without_outline_is_blocked(client, monkeypatch):
    async def fake_login(self, username, password):
        self.cookie = "session=test"
        return {"username": username, "role": "admin"}
    async def metadata(self):
        return {"subjects": [], "companies": [], "outlines_map": {}}
    calls = []
    async def import_roster(self, *args, **kwargs):
        calls.append(1)
        return {"ok": True}
    monkeypatch.setattr(InfoLibraryClient, "login", fake_login)
    monkeypatch.setattr(InfoLibraryClient, "metadata", metadata)
    monkeypatch.setattr(InfoLibraryClient, "import_roster", import_roster)
    login(client)
    draft = parse(client, monkeypatch).json()
    assert any("课程大纲" in error for error in draft["validation"]["errors"])
    response = client.post("/api/import", json={"draft_id": draft["draft_id"], "record": draft["record"], "confirmation": "确认导入"})
    assert response.status_code == 422
    assert calls == []


def test_read_only_preview_blocks_writes(client, monkeypatch):
    mock_login(monkeypatch)
    calls = []
    async def import_roster(self, *args, **kwargs):
        calls.append(1)
        return {"ok": True}
    monkeypatch.setattr(InfoLibraryClient, "import_roster", import_roster)
    login(client)
    draft = parse(client, monkeypatch).json()
    from dataclasses import replace
    from training_import.config import settings
    monkeypatch.setattr("training_import.server.settings", replace(settings, enable_writes=False))
    response = client.post("/api/import", json={"draft_id": draft["draft_id"], "record": draft["record"], "confirmation": "确认导入"})
    assert response.status_code == 403
    assert calls == []
