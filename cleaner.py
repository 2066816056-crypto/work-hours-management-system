import hashlib
import json
import re
from datetime import datetime, time, timedelta
from pathlib import Path

import pandas as pd


SECTION_END_RE = r"(?:\n\s*(?:输出内容|输出|明日计划|明天计划|明日工作计划|明天工作计划)\s*[:：]?)"


def clean_text(value):
    if pd.isna(value):
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_date_text(value):
    if pd.isna(value):
        return ""
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return clean_text(value)
    return parsed.date().isoformat()


def parse_yes_no(value, default=1):
    text = clean_text(value)
    if not text:
        return default
    if text in {"否", "不", "不需要", "无需", "不用", "0", "false", "False", "N", "n"}:
        return 0
    if text in {"是", "需要", "需", "1", "true", "True", "Y", "y"}:
        return 1
    return default


PROJECT_ALIASES = {
    "北川": "佛山北川",
    "宁波夏宝": "浙江夏宝电器",
    "德业": "宁波德业",
}

LUNCH_START = time(12, 0)
LUNCH_END = time(13, 30)
WORKDAY_START = time(8, 30)
WORKDAY_END = time(18, 0)
MAX_DAILY_HOURS = 8.0
APPROVED_STATUSES = {
    "通过",
    "已通过",
    "已审批",
    "审批通过",
    "同意",
    "已同意",
    "approved",
    "pass",
    "passed",
}


def is_approved_status(value):
    text = re.sub(r"\s+", "", clean_text(value)).lower()
    return text in APPROVED_STATUSES


def normalize_project_name(value, aliases=None):
    aliases = aliases or PROJECT_ALIASES
    text = clean_text(value)
    if not text:
        return ""
    parts = [part.strip() for part in re.split(r"[,，、/]+", text) if part.strip()]
    if not parts:
        return text
    normalized = [aliases.get(part, part) for part in parts]
    deduped = list(dict.fromkeys(normalized))
    return "、".join(deduped)


def parse_period(value):
    text = clean_text(value)
    pattern = re.compile(
        r"(?P<start>\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2})\s*至\s*"
        r"(?P<end>\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2})"
    )
    match = pattern.search(text)
    if not match:
        return None, None, None
    start = pd.to_datetime(match.group("start"), errors="coerce")
    end = pd.to_datetime(match.group("end"), errors="coerce")
    if pd.isna(start) or pd.isna(end):
        return None, None, None
    hours = work_hours_between(start.to_pydatetime(), end.to_pydatetime())
    return start.to_pydatetime(), end.to_pydatetime(), hours


def overlap_hours(start_a, end_a, start_b, end_b):
    start = max(start_a, start_b)
    end = min(end_a, end_b)
    seconds = (end - start).total_seconds()
    return max(seconds / 3600, 0)


def merge_time_segments(segments):
    valid = []
    for start, end in segments:
        if start and end and end > start:
            valid.append((start, end))
    valid.sort(key=lambda item: item[0])
    merged = []
    for start, end in valid:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(start, end) for start, end in merged]


def work_hours_for_segments(segments, cap=MAX_DAILY_HOURS):
    merged = merge_time_segments(segments)
    total = 0
    for start, end in merged:
        hours = (end - start).total_seconds() / 3600
        current_day = start.date()
        end_day = end.date()
        while current_day <= end_day:
            lunch_start = datetime.combine(current_day, LUNCH_START)
            lunch_end = datetime.combine(current_day, LUNCH_END)
            hours -= overlap_hours(start, end, lunch_start, lunch_end)
            current_day = current_day + timedelta(days=1)
        total += max(hours, 0)
    return round(min(max(total, 0), cap), 2)


def segments_overlap(segments):
    valid = sorted(
        [(start, end) for start, end in segments if start and end and end > start],
        key=lambda item: item[0],
    )
    return any(valid[index][0] < valid[index - 1][1] for index in range(1, len(valid)))


def work_hours_between(start, end):
    if not start or not end or end <= start:
        return None
    return work_hours_for_segments([(start, end)])


def outside_standard_work_window(start, end):
    if not start or not end:
        return False
    return start.date() != end.date() or start.time() < WORKDAY_START or end.time() > WORKDAY_END


def distribute_evenly(total, count):
    if count <= 0:
        return []
    cents = int(round(float(total or 0) * 100))
    base = cents // count
    remainder = cents % count
    values = []
    for index in range(count):
        value = base + (1 if index < remainder else 0)
        values.append(round(value / 100, 2))
    return values


def split_project_parts(project_name):
    return [part.strip() for part in str(project_name or "").split("、") if part.strip()]


def refresh_record_identity(record):
    start_text = record.get("start_time", "")
    end_text = record.get("end_time", "")
    project = record.get("project_name", "")
    record["unique_key"] = sha256_text("|".join([record.get("person_name", ""), project, record.get("report_date", ""), start_text, end_text]))
    record["content_hash"] = sha256_text(
        "|".join(
            [
                record.get("raw_content", ""),
                record.get("project_type", ""),
                record.get("submit_time", ""),
                record.get("approval_status", ""),
                project,
                str(record.get("hours") or 0),
            ]
        )
    )
    return record


def refresh_source_identity(record):
    source_text = "|".join(
        [
            record.get("person_name", ""),
            record.get("report_date", ""),
            record.get("original_project_name", record.get("project_name", "")),
            record.get("original_time_range", ""),
            record.get("raw_content", ""),
        ]
    )
    record["source_hash"] = sha256_text(source_text)
    return record


def clone_record_for_project(record, project_name, hours):
    cloned = dict(record)
    cloned["project_name"] = project_name
    cloned["hours"] = hours
    return refresh_record_identity(cloned)


def redistribute_person_day_hours(records, anomalies):
    grouped = {}
    for record in records:
        key = (record.get("report_date"), record.get("person_name"))
        if not key[0] or not key[1]:
            continue
        grouped.setdefault(key, []).append(record)

    grouped_ids = {id(record) for items in grouped.values() for record in items}
    redistributed = [record for record in records if id(record) not in grouped_ids]

    for (report_date, person), items in grouped.items():
        parsed_items = []
        invalid_time = False
        invalid_time_reason = "存在无法识别或结束早于开始的时间段，需人工确认"
        for item in items:
            start = pd.to_datetime(item.get("start_time"), errors="coerce")
            end = pd.to_datetime(item.get("end_time"), errors="coerce")
            if pd.isna(start) or pd.isna(end) or end <= start:
                invalid_time = True
                continue
            if outside_standard_work_window(start.to_pydatetime(), end.to_pydatetime()):
                invalid_time = True
                invalid_time_reason = "项目时间段超出 08:30-18:00，需人工审核"
                continue
            parsed_items.append((item, start.to_pydatetime(), end.to_pydatetime()))

        if parsed_items:
            segments = [(start, end) for _, start, end in parsed_items]
            daily_hours = work_hours_for_segments(segments)
        else:
            daily_hours = round(min(sum(float(item.get("hours") or 0) for item in items), MAX_DAILY_HOURS), 2)
        if daily_hours is None:
            continue

        projects = []
        project_templates = {}
        for item in items:
            for project in split_project_parts(item.get("project_name")):
                if project not in project_templates:
                    projects.append(project)
                    project_templates[project] = item

        has_split_project = any("、" in str(item.get("project_name") or "") for item in items)
        has_overlap = segments_overlap([(start, end) for _, start, end in parsed_items])
        if invalid_time:
            anomalies.append(
                {
                    "location": "人员每日汇总",
                    "source_row": None,
                    "issue": invalid_time_reason,
                    "target": f"{report_date} {person}",
                }
            )

        if invalid_time:
            for item in items:
                invalid = dict(item)
                invalid["hours"] = None
                invalid["allocation_method"] = ""
                invalid["allocation_status"] = "pending_confirmation"
                refresh_record_identity(invalid)
                redistributed.append(invalid)
        elif (has_split_project or has_overlap) and len(projects) > 1:
            for project, hours in zip(projects, distribute_evenly(daily_hours, len(projects))):
                cloned = clone_record_for_project(project_templates.get(project) or items[0], project, hours)
                cloned["allocation_method"] = "average"
                cloned["allocation_status"] = "pending_confirmation"
                redistributed.append(cloned)
            anomalies.append(
                {
                    "location": "人员每日汇总",
                    "source_row": None,
                    "issue": f"多项目/重叠时间段按平均分配，合计 {daily_hours} 小时，需人工确认",
                    "target": f"{report_date} {person}",
                }
            )
        elif parsed_items:
            by_project = {}
            templates = {}
            for item, start, end in parsed_items:
                project = split_project_parts(item.get("project_name"))
                if not project:
                    continue
                project_name = project[0]
                by_project.setdefault(project_name, []).append((start, end))
                templates.setdefault(project_name, item)
            raw_hours = {project: work_hours_for_segments(segments, cap=24) for project, segments in by_project.items()}
            raw_total = round(sum(raw_hours.values()), 2)
            if raw_total > MAX_DAILY_HOURS and len(raw_hours) > 1:
                allocated = distribute_evenly(daily_hours, len(raw_hours))
                for project, hours in zip(raw_hours.keys(), allocated):
                    cloned = clone_record_for_project(templates[project], project, hours)
                    cloned["allocation_method"] = "average"
                    cloned["allocation_status"] = "pending_confirmation"
                    redistributed.append(cloned)
            else:
                for project, hours in raw_hours.items():
                    cloned = clone_record_for_project(templates[project], project, hours)
                    if len(raw_hours) == 1 and raw_total > MAX_DAILY_HOURS:
                        hours = daily_hours
                        cloned["hours"] = hours
                        refresh_record_identity(cloned)
                    cloned["allocation_method"] = "time_range"
                    cloned["allocation_status"] = "confirmed"
                    redistributed.append(cloned)
        else:
            if len(items) > 1:
                for item, hours in zip(items, distribute_evenly(daily_hours, len(items))):
                    item["hours"] = hours
                    refresh_record_identity(item)
            redistributed.extend(items)

        if daily_hours < MAX_DAILY_HOURS:
            project_hint = "，多项目请在日报导入页拆分工时" if any("、" in str(item.get("project_name") or "") for item in items) else ""
            anomalies.append(
                {
                    "location": "人员每日汇总",
                    "source_row": None,
                    "issue": f"当日工时少于 8 小时: {daily_hours}，需人工确认/补录{project_hint}",
                    "target": f"{report_date} {person}",
                }
            )

    return redistributed


def extract_between(text, start_patterns, stop_patterns):
    if not text:
        return ""
    start_re = r"(?:%s)\s*[:：]?" % "|".join(start_patterns)
    stop_re = r"(?:%s)\s*[:：]?" % "|".join(stop_patterns)
    match = re.search(start_re + r"(?P<body>.*?)(?=\n\s*" + stop_re + r"|$)", text, flags=re.S)
    return clean_text(match.group("body")) if match else ""


def extract_work_summary(text):
    patterns = [
        r"今日工作总结",
        r"今日工作内容",
        r"工作总结",
        r"工作内容",
        r"\d{1,2}月\d{1,2}日工作总结",
    ]
    stops = [r"输出内容", r"输出", r"明日计划", r"明天计划", r"明日工作计划", r"明天工作计划"]
    summary = extract_between(text, patterns, stops)
    if summary:
        return summary
    before_output = re.split(SECTION_END_RE, text, maxsplit=1, flags=re.S)[0]
    return clean_text(before_output)


def extract_output(text):
    return extract_between(text, [r"输出内容", r"输出"], [r"明日计划", r"明天计划", r"明日工作计划", r"明天工作计划"])


def extract_plan(text):
    match = re.search(r"(?:明日计划|明天计划|明日工作计划|明天工作计划)\s*[:：]?(?P<body>.*)$", text, flags=re.S)
    return clean_text(match.group("body")) if match else ""


def compact_items(text, limit=8):
    lines = []
    for raw in clean_text(text).split("\n"):
        line = raw.strip(" -\t")
        line = re.sub(r"^[🔺◆●*]+\s*", "", line)
        line = re.sub(r"^\d+[\.、)]\s*", "", line)
        if line and not re.match(r"^(今日工作总结|今日工作内容|工作总结|输出内容|明日计划|明天计划)", line):
            lines.append(line)
    return "\n".join(lines[:limit])


def sha256_text(text):
    return hashlib.sha256(clean_text(text).encode("utf-8")).hexdigest()


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_columns(df):
    return df.rename(columns={col: clean_text(col) for col in df.columns})


def excel_engine(source_path):
    suffix = Path(source_path).suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        return "openpyxl"
    if suffix == ".xls":
        return "xlrd"
    raise ValueError(f"不支持的 Excel 文件格式: {suffix or '无扩展名'}")


def read_daily_report_export(source_path, employee_lookup=None, project_aliases=None):
    employee_lookup = employee_lookup or {}
    project_aliases = project_aliases or PROJECT_ALIASES
    df = normalize_columns(pd.read_excel(source_path, engine=excel_engine(source_path)))
    required = ["标题", "提交人", "提交时间", "审批状态", "日报内容", "关联项目ID", "项目类型", "关联时间", "项目时间段"]
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"源文件缺少字段: {', '.join(missing)}")

    records = []
    anomalies = []
    seen_source_hashes = set()
    for index, row in df.iterrows():
        start, end, hours = parse_period(row.get("项目时间段"))
        related_time = pd.to_datetime(row.get("关联时间"), errors="coerce")
        report_date = ""
        if start:
            report_date = start.date().isoformat()
        elif not pd.isna(related_time):
            report_date = related_time.date().isoformat()

        person = clean_text(row.get("提交人"))
        original_project = clean_text(row.get("关联项目ID"))
        original_time_range = clean_text(row.get("项目时间段"))
        row_content = json.dumps({col: clean_text(row.get(col)) for col in required}, ensure_ascii=False, sort_keys=True)
        project = normalize_project_name(original_project, project_aliases)
        project_type = clean_text(row.get("项目类型"))
        content = clean_text(row.get("日报内容"))
        work_summary = extract_work_summary(content)
        output = extract_output(content)
        plan = extract_plan(content)
        submit_time = pd.to_datetime(row.get("提交时间"), errors="coerce")
        submit_time_text = "" if pd.isna(submit_time) else submit_time.strftime("%Y-%m-%d %H:%M")
        start_text = start.strftime("%Y-%m-%d %H:%M") if start else ""
        end_text = end.strftime("%Y-%m-%d %H:%M") if end else ""
        profile = employee_lookup.get(person, {})

        unique_key = sha256_text("|".join([person, project, report_date, start_text, end_text]))
        approval_status = clean_text(row.get("审批状态"))
        content_hash = sha256_text("|".join([content, project_type, submit_time_text, approval_status]))

        record = {
            "source_row": index + 2,
            "source_row_content": row_content,
            "source_hash": "",
            "unique_key": unique_key,
            "content_hash": content_hash,
            "report_date": report_date,
            "person_name": person,
            "position": profile.get("position", ""),
            "group_name": profile.get("group_name", ""),
            "project_name": project,
            "original_project_name": original_project,
            "original_time_range": original_time_range,
            "project_type": project_type,
            "start_time": start_text,
            "end_time": end_text,
            "hours": hours,
            "submit_time": submit_time_text,
            "approval_status": approval_status,
            "import_eligible": is_approved_status(approval_status),
            "work_summary": compact_items(work_summary, limit=8),
            "output_content": compact_items(output, limit=4),
            "tomorrow_plan": compact_items(plan, limit=4),
            "raw_content": content,
            "raw_title": clean_text(row.get("标题")),
        }
        refresh_source_identity(record)
        if record["import_eligible"] and record["source_hash"] in seen_source_hashes:
            anomalies.append({"location": "源数据行", "source_row": index + 2, "issue": "重复记录: 同一文件内重复日报", "target": person})
            continue
        if record["import_eligible"]:
            seen_source_hashes.add(record["source_hash"])
        records.append(record)

        if not record["import_eligible"]:
            anomalies.append(
                {
                    "location": "审批状态",
                    "source_row": index + 2,
                    "issue": f"审批状态未通过，已跳过: {approval_status or '空'}",
                    "target": person,
                }
            )
            continue

        if not person:
            anomalies.append({"location": "源数据行", "source_row": index + 2, "issue": "缺少提交人", "target": ""})
        if not project:
            anomalies.append({"location": "源数据行", "source_row": index + 2, "issue": "缺少关联项目", "target": person})
        if not report_date:
            anomalies.append({"location": "源数据行", "source_row": index + 2, "issue": "无法识别日报日期", "target": person})
        if hours is None:
            anomalies.append({"location": "源数据行", "source_row": index + 2, "issue": "无法识别项目时间段/工时", "target": person})
        elif hours <= 0 or hours > 16:
            anomalies.append({"location": "源数据行", "source_row": index + 2, "issue": f"工时异常: {hours}", "target": person})
        if not work_summary:
            anomalies.append({"location": "源数据行", "source_row": index + 2, "issue": "未识别今日工作内容", "target": person})

    source_total_rows = len(records)
    eligible_records = redistribute_person_day_hours(
        [record for record in records if record.get("import_eligible", True)],
        anomalies,
    )
    ineligible_records = [record for record in records if not record.get("import_eligible", True)]
    final_records = eligible_records + ineligible_records
    for record in final_records:
        record["source_total_rows"] = source_total_rows
    return sorted(final_records, key=lambda record: record.get("source_row") or 0), anomalies


def read_people_file(source_path):
    sheets = pd.read_excel(source_path, sheet_name=None, engine=excel_engine(source_path))
    aliases = {
        "姓名": "person_name",
        "人员": "person_name",
        "人员姓名": "person_name",
        "提交人": "person_name",
        "员工状态": "employee_status",
        "状态": "employee_status",
        "部门": "department",
        "小组": "department",
        "团队": "department",
        "岗位": "position",
        "职位": "position",
        "岗位/角色": "position",
        "角色": "position",
        "组别": "group_name",
        "手机号": "phone",
        "手机": "phone",
        "电话": "phone",
        "办公地点": "office_location",
        "地点": "office_location",
        "入职时间": "hire_date",
        "入职日期": "hire_date",
        "离职时间": "resignation_date",
        "离职日期": "resignation_date",
        "出生日期": "birth_date",
        "生日": "birth_date",
        "是否需填日报": "needs_daily_report",
        "需填日报": "needs_daily_report",
        "是否需要填日报": "needs_daily_report",
        "是否应填日报": "needs_daily_report",
    }
    people_by_name = {}
    found_people_sheet = False
    for df in sheets.values():
        df = normalize_columns(df)
        renamed = df.rename(columns={col: aliases.get(col, col) for col in df.columns})
        if "person_name" not in renamed.columns:
            continue
        found_people_sheet = True
        has_report_rule = "needs_daily_report" in renamed.columns
        for col in ["employee_status", "department", "position", "group_name", "phone", "office_location", "hire_date", "resignation_date", "birth_date"]:
            if col not in renamed.columns:
                renamed[col] = ""
        for _, row in renamed.iterrows():
            person = clean_text(row.get("person_name"))
            if person:
                current = people_by_name.setdefault(
                    person,
                    {
                        "person_name": person,
                        "employee_status": "",
                        "department": "",
                        "position": "",
                        "group_name": "",
                        "phone": "",
                        "office_location": "",
                        "hire_date": "",
                        "resignation_date": "",
                        "birth_date": "",
                        "needs_daily_report": 1,
                    },
                )
                values = {
                    "employee_status": clean_text(row.get("employee_status")),
                    "department": clean_text(row.get("department")),
                    "position": clean_text(row.get("position")),
                    "group_name": clean_text(row.get("group_name")),
                    "phone": clean_text(row.get("phone")),
                    "office_location": clean_text(row.get("office_location")),
                    "hire_date": clean_date_text(row.get("hire_date")),
                    "resignation_date": clean_date_text(row.get("resignation_date")),
                    "birth_date": clean_date_text(row.get("birth_date")),
                }
                for field, value in values.items():
                    if value:
                        current[field] = value
                if has_report_rule and clean_text(row.get("needs_daily_report")):
                    current["needs_daily_report"] = parse_yes_no(row.get("needs_daily_report"), default=current["needs_daily_report"])
    if not found_people_sheet:
        raise ValueError("人员文件里没有找到 姓名/提交人 列")
    for person in people_by_name.values():
        if not person["group_name"]:
            person["group_name"] = person["department"]
    return list(people_by_name.values())


def ensure_path(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return path
