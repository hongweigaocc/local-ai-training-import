import io

from openpyxl import Workbook, load_workbook

from training_import.core import extract_roster, make_roster_workbook, merge_manual, normalize_date, validate_record
from training_import.schemas import Attendee, TrainingRecord


def sample_record():
    return TrainingRecord(
        subject="仓储先进先出管理", training_date="2026-12-20", business_category="logistics",
        training_type="internal", provider_or_lecturers="总部 王芳", location="培训室",
        attendees=[Attendee(name="张三", employee_no="A001", company="一公司", position="仓管员")],
    )


def xlsx_bytes(rows):
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def test_standard_excel_roster_is_deterministic():
    result = extract_roster("名单.xlsx", xlsx_bytes([
        ["姓名", "工号", "公司", "岗位"], ["张三", "A001", "一公司", "仓管员"], ["李四", "A002", "二公司", "物流专员"],
    ]))
    assert result.attendees is not None
    assert [item.name for item in result.attendees] == ["张三", "李四"]
    assert result.attendees[1].position == "物流专员"


def test_nonstandard_roster_requires_ai_mapping():
    result = extract_roster("名单.xlsx", xlsx_bytes([["序号", "员工"], [1, "张三"]]))
    assert result.attendees is None


def test_manual_values_override_ai_values():
    ai = sample_record()
    manual = TrainingRecord(subject="人工确认科目", training_date="2026-12-21")
    merged = merge_manual(ai, manual)
    assert merged.subject == "人工确认科目"
    assert merged.training_date == "2026-12-21"
    assert merged.business_category == "logistics"


def test_normalize_date_formats():
    assert normalize_date("2026年1月2日") == "2026-01-02"
    assert normalize_date("2026/1/2") == "2026-01-02"
    assert normalize_date("2026-01-02") == "2026-01-02"


def test_model_nulls_and_chinese_enums_are_normalized():
    record = TrainingRecord.model_validate({
        "subject": "测试", "training_date": None, "business_category": "物流培训",
        "training_type": "内训", "provider_or_lecturers": None, "attendees": None,
    })
    assert record.training_date == ""
    assert record.business_category == "logistics"
    assert record.training_type == "internal"
    assert record.attendees == []


def test_validation_blocks_duplicates_and_missing_company():
    record = sample_record()
    record.attendees.append(Attendee(name="张三", employee_no="A001", company="", position=""))
    result = validate_record(record)
    assert any("重复" in error for error in result.errors)
    assert any("缺少公司" in error for error in result.errors)
    assert any("缺少岗位" in error for error in result.errors)


def test_initial_ai_evidence_check_blocks_invented_name():
    result = validate_record(sample_record(), source_text="原始名单：李四", enforce_evidence=True)
    assert any("找不到" in error for error in result.errors)
    corrected = validate_record(sample_record(), source_text="原始名单：李四", enforce_evidence=False)
    assert corrected.errors == []


def test_initial_evidence_check_blocks_provider_addition_and_subject_drift():
    record = sample_record()
    record.provider_or_lecturers = "总部王芳（一公司）"
    record.subject = "仓储先进先出管理培训"
    source = "《仓储先进先出管理》内训，讲师总部王芳。名单：张三 A001 一公司 仓管员"
    result = validate_record(record, source_text=source, enforce_evidence=True)
    assert any("讲师/机构" in error for error in result.errors)
    assert any("书名号" in error for error in result.errors)


def test_new_subject_requires_outline():
    meta = {"subjects": [], "outlines_map": {}}
    assert any("课程大纲" in error for error in validate_record(sample_record(), meta=meta, has_outline=False).errors)
    assert not validate_record(sample_record(), meta=meta, has_outline=True).errors


def test_generated_workbook_round_trip():
    record = sample_record()
    filename, content = make_roster_workbook(record)
    assert filename.endswith(".xlsx")
    restored = extract_roster(filename, content)
    assert restored.attendees is not None
    assert restored.attendees[0].model_dump() == record.attendees[0].model_dump()


def test_workbook_has_expected_headers_and_freeze_pane():
    _, content = make_roster_workbook(sample_record())
    sheet = load_workbook(io.BytesIO(content)).active
    assert [cell.value for cell in sheet[1]] == ["姓名", "工号", "公司", "岗位"]
    assert sheet.freeze_panes == "A2"
