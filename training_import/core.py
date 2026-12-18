import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from .schemas import Attendee, TrainingRecord, ValidationResult


NAME_HEADERS = {"姓名", "名字", "参训人", "参训人员", "学员姓名", "name"}
EMPLOYEE_HEADERS = {"工号", "员工工号", "职员编号", "employee_no", "employee no"}
COMPANY_HEADERS = {"公司", "单位", "所属公司", "参训时公司", "company"}
POSITION_HEADERS = {"岗位", "职位", "职务", "参训时岗位", "position"}


@dataclass
class RosterExtraction:
    text: str
    attendees: list[Attendee] | None
    row_count: int


def decode_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError("文本编码无法识别，请另存为 UTF-8 或 GB18030")


def _clean_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    return str(value).strip()


def _table_attendees(rows: list[list[str]]) -> list[Attendee] | None:
    if not rows:
        return None
    headers = [cell.strip().casefold() for cell in rows[0]]
    aliases = {
        "name": {x.casefold() for x in NAME_HEADERS},
        "employee_no": {x.casefold() for x in EMPLOYEE_HEADERS},
        "company": {x.casefold() for x in COMPANY_HEADERS},
        "position": {x.casefold() for x in POSITION_HEADERS},
    }
    columns: dict[str, int] = {}
    for field, names in aliases.items():
        columns[field] = next((i for i, header in enumerate(headers) if header in names), -1)
    if columns["name"] < 0:
        return None
    attendees: list[Attendee] = []
    for row in rows[1:]:
        def value(field: str) -> str:
            index = columns[field]
            return row[index].strip() if 0 <= index < len(row) else ""

        if not any(row):
            continue
        attendees.append(Attendee(
            name=value("name"),
            employee_no=value("employee_no"),
            company=value("company"),
            position=value("position"),
        ))
    return attendees


def extract_roster(filename: str, content: bytes) -> RosterExtraction:
    suffix = Path(filename).suffix.lower()
    rows: list[list[str]] = []
    if suffix == ".xlsx":
        try:
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            sheet = workbook.active
            for raw in sheet.iter_rows(max_row=2001, values_only=True):
                row = [_clean_cell(value) for value in raw]
                if any(row):
                    rows.append(row)
                if len(rows) > 2000:
                    raise ValueError("名单超过 2000 行，请分批导入")
        except (ValueError, TypeError):
            raise
        except Exception as exc:
            raise ValueError(f"Excel 名单读取失败：{exc}") from exc
    elif suffix in {".csv", ".txt"}:
        text = decode_text(content)
        if suffix == ".csv":
            try:
                rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text)) if any(cell.strip() for cell in row)]
            except csv.Error as exc:
                raise ValueError(f"CSV 名单读取失败：{exc}") from exc
        else:
            return RosterExtraction(text=text, attendees=None, row_count=len(text.splitlines()))
    else:
        raise ValueError("培训名单仅支持 .xlsx、.csv、.txt；扫描件请先转为 Excel")
    if len(rows) > 2001:
        raise ValueError("名单超过 2000 行，请分批导入")
    text = "\n".join("\t".join(row) for row in rows)
    attendees = _table_attendees(rows)
    return RosterExtraction(text=text, attendees=attendees, row_count=max(0, len(rows) - 1))


def extract_outline_text(filename: str, content: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".docx":
        try:
            document = Document(io.BytesIO(content))
            parts = [paragraph.text for paragraph in document.paragraphs]
            for table in document.tables:
                for row in table.rows:
                    parts.append("\t".join(cell.text for cell in row.cells))
            return "\n".join(part for part in parts if part.strip())
        except Exception as exc:
            raise ValueError(f"Word 课程大纲读取失败：{exc}") from exc
    if suffix == ".doc":
        raise ValueError("旧版 .doc 请先另存为 .docx 后上传")
    raise ValueError("课程大纲仅支持 .docx，以兼容现有信息库的大纲接口")


def normalize_date(value: str) -> str:
    text = value.strip()
    match = re.fullmatch(r"(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})日?(?:\s+.*)?", text)
    if not match:
        return text
    year, month, day = map(int, match.groups())
    return date(year, month, day).isoformat()


def normalize_record(record: TrainingRecord) -> TrainingRecord:
    data = record.model_dump()
    categories = {
        "精益": "lean", "精益培训": "lean", "lean": "lean",
        "物流": "logistics", "物流培训": "logistics", "logistics": "logistics",
    }
    types = {"内训": "internal", "内部培训": "internal", "外训": "external", "外部培训": "external"}
    data["business_category"] = categories.get(str(data["business_category"]).strip(), data["business_category"])
    data["training_type"] = types.get(str(data["training_type"]).strip(), data["training_type"])
    subject = str(data.get("subject") or "").strip()
    if subject:
        subject = re.sub(r"^(?:培训)?科目[:：]?\s*", "", subject).strip()
        data["subject"] = subject
    try:
        data["training_date"] = normalize_date(str(data["training_date"]))
    except ValueError:
        pass
    return TrainingRecord.model_validate(data)


def merge_manual(record: TrainingRecord, manual: TrainingRecord) -> TrainingRecord:
    data = record.model_dump()
    for field in ("subject", "training_date", "business_category", "training_type", "provider_or_lecturers", "location", "note"):
        value = getattr(manual, field)
        if value:
            data[field] = value
    return normalize_record(TrainingRecord.model_validate(data))


def validate_record(
    record: TrainingRecord,
    *,
    source_text: str = "",
    enforce_evidence: bool = False,
    meta: dict[str, Any] | None = None,
    has_outline: bool = False,
) -> ValidationResult:
    result = ValidationResult()
    required = {
        "subject": "培训科目",
        "training_date": "培训日期",
        "business_category": "业务归口",
        "training_type": "培训类型",
        "provider_or_lecturers": "内训讲师或外训机构",
    }
    for field, label in required.items():
        value = getattr(record, field)
        result.checks[field] = bool(value)
        if not value:
            result.errors.append(f"缺少{label}")
    try:
        training_date = date.fromisoformat(record.training_date)
        result.checks["training_date"] = True
        if training_date > date.today():
            result.warnings.append("培训日期晚于今天，请确认这是已完成的培训而不是计划")
    except ValueError:
        result.checks["training_date"] = False
        if record.training_date:
            result.errors.append("培训日期需为 YYYY-MM-DD；一次只导入一个场次")
    result.checks["attendees"] = bool(record.attendees)
    source_folded = re.sub(r"\s+", "", source_text).casefold()
    if enforce_evidence:
        if record.provider_or_lecturers:
            folded_provider = re.sub(r"\s+", "", record.provider_or_lecturers).casefold()
            if folded_provider not in source_folded:
                result.errors.append("AI 抽取的讲师/机构与原文不完全一致，可能添加了未提供的单位或备注")
        titles = re.findall(r"《([^》]+)》", source_text)
        if len(titles) == 1 and record.subject:
            folded_subject = re.sub(r"\s+", "", record.subject).casefold()
            folded_title = re.sub(r"\s+", "", titles[0]).casefold()
            if folded_subject != folded_title:
                result.errors.append(f"AI 科目与原文书名号中的“{titles[0]}”不一致")
    if not record.attendees:
        result.errors.append("培训名单为空")
    if len(record.attendees) > 2000:
        result.errors.append("单批名单不能超过 2000 人")

    seen: dict[str, int] = {}
    for index, attendee in enumerate(record.attendees, start=1):
        if not attendee.name:
            result.errors.append(f"名单第 {index} 行缺少姓名")
        if not attendee.company:
            result.errors.append(f"名单第 {index} 行（{attendee.name or '未命名'}）缺少公司")
        if not attendee.position:
            result.errors.append(f"名单第 {index} 行（{attendee.name or '未命名'}）缺少岗位")
        key = attendee.employee_no.casefold() if attendee.employee_no else f"{attendee.name}|{attendee.company}".casefold()
        if key in seen:
            result.errors.append(f"名单第 {seen[key]} 行与第 {index} 行重复")
        else:
            seen[key] = index
        if enforce_evidence and attendee.name:
            folded_name = re.sub(r"\s+", "", attendee.name).casefold()
            if folded_name not in source_folded:
                result.errors.append(f"AI 抽取的姓名“{attendee.name}”在原始资料中找不到，请人工核对")
        if enforce_evidence:
            for field, label in (("company", "公司"), ("position", "岗位")):
                value = getattr(attendee, field)
                if value:
                    folded_value = re.sub(r"\s+", "", value).casefold()
                    if folded_value not in source_folded:
                        result.errors.append(f"AI 抽取的{label}“{value}”在原始资料中找不到，请人工核对")
    result.checks["roster_rows"] = not any("名单第" in item or "培训名单为空" in item for item in result.errors)
    result.checks["duplicates"] = not any("重复" in item for item in result.errors)
    if record.attendees and all(not item.employee_no for item in record.attendees):
        result.warnings.append("全部人员未提供工号；同名人员可能需要后续人工消歧")

    if meta is not None:
        from .upstream import find_subject_id
        subject_id = find_subject_id(meta, record.subject)
        existing_outline = bool(subject_id and meta.get("outlines_map", {}).get(str(subject_id)))
        result.checks["outline"] = bool(has_outline or existing_outline)
        if not has_outline and not existing_outline:
            message = "新科目或未挂大纲的科目需要上传 .docx 课程大纲"
            if subject_id is None:
                result.errors.append(message)
            else:
                result.warnings.append(message)
    return result


def make_roster_workbook(record: TrainingRecord) -> tuple[str, bytes]:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "参训明细名单"
    sheet.append(["姓名", "工号", "公司", "岗位"])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="176B5B")
    for attendee in record.attendees:
        sheet.append([attendee.name, attendee.employee_no, attendee.company, attendee.position])
    for column, width in zip("ABCD", (20, 20, 28, 28)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:D{len(record.attendees) + 1}"
    output = io.BytesIO()
    workbook.save(output)
    filename = f"training_{record.training_date.replace('-', '')}.xlsx"
    return filename, output.getvalue()
