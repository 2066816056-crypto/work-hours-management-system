import re


WORK_TYPE_RULES = [
    ("测试", ["测试", "用例", "验证", "冒烟", "bug", "BUG", "缺陷"]),
    ("开发", ["开发", "代码", "接口", "功能", "联调", "git", "feat", "fix", "refactor"]),
    ("上线支持", ["上线", "部署", "发布", "生产服务器", "切换"]),
    ("培训", ["培训", "讲解", "宣贯"]),
    ("会议沟通", ["会议", "沟通", "对接", "确认", "评审", "调研"]),
    ("文档方案", ["文档", "方案", "流程", "纪要", "整理"]),
    ("现场实施", ["现场", "设备", "安装", "接线", "巡检"]),
]

RISK_WORDS = ["无法", "异常", "报错", "失败", "不同步", "乱码", "缺失", "问题", "风险", "阻塞", "未通过", "不显示"]
CUSTOMER_WORDS = ["客户", "现场", "配合", "确认", "对接", "培训", "会议", "上线", "调研"]
MODULE_STOP_WORDS = ["今日", "工作", "总结", "内容", "输出", "明日", "计划", "代码", "git代码", "无"]


def clean_text(value):
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def text_lines(*values):
    text = "\n".join(clean_text(value) for value in values if clean_text(value))
    lines = []
    seen = set()
    for raw in text.split("\n"):
        line = raw.strip(" \t-")
        line = re.sub(r"^[🔺◆●*]+", "", line).strip()
        line = re.sub(r"^\d+[\.、)]\s*", "", line)
        if line and line not in seen:
            seen.add(line)
            lines.append(line)
    return lines


def contains_any(text, words):
    return any(word in text for word in words)


def classify_work_type(text):
    hits = []
    for label, words in WORK_TYPE_RULES:
        score = sum(1 for word in words if word in text)
        if score:
            hits.append((score, label))
    if not hits:
        return "其他"
    hits.sort(reverse=True)
    return hits[0][1]


def classify_status(text):
    if re.search(r"100\s*%|完成|已完成", text):
        return "已完成"
    if re.search(r"未完成|待测试|待确认|进行中|开发中|联调中|处理中", text):
        return "进行中"
    if contains_any(text, ["阻塞", "无法", "失败", "未通过"]):
        return "有阻塞"
    return "未明确"


def extract_progress(text):
    matches = re.findall(r"(\d{1,3})\s*%", text)
    if not matches:
        return ""
    values = [min(int(value), 100) for value in matches]
    return f"{max(values)}%"


def infer_module(lines, project_name):
    for line in lines:
        candidate = re.split(r"[-：:|｜]", line, maxsplit=1)[0].strip()
        candidate = re.sub(r"\(.*?\)|（.*?）", "", candidate).strip()
        if not candidate or candidate in MODULE_STOP_WORDS or candidate == project_name:
            continue
        if len(candidate) <= 24:
            return candidate
    return ""


def pick_lines(lines, words, limit=3):
    picked = []
    for line in lines:
        if contains_any(line, words):
            picked.append(line)
        if len(picked) >= limit:
            break
    return "\n".join(picked)


def build_summary(lines, project_name, work_type, status):
    useful = [line for line in lines if line not in MODULE_STOP_WORDS]
    first = useful[0] if useful else ""
    if first:
        return f"{project_name}：{work_type}，{status}。{first}"
    return f"{project_name}：{work_type}，{status}。"


def build_followup(status, risk_text, customer_text, next_action):
    questions = []
    if status in ["进行中", "有阻塞", "未明确"]:
        questions.append("当前事项预计什么时候完成？")
    if risk_text:
        questions.append("问题是否已明确责任人和解决时间？")
    if customer_text:
        questions.append("客户或现场需要配合的事项是否已闭环？")
    if not next_action:
        questions.append("下一步动作是什么？")
    return "\n".join(questions[:3])


def analyze_log(row):
    lines = text_lines(row.get("work_summary"), row.get("output_content"), row.get("raw_content"))
    tomorrow_lines = text_lines(row.get("tomorrow_plan"))
    full_text = "\n".join(lines + tomorrow_lines)
    project_name = row.get("project_name", "")
    work_type = classify_work_type(full_text)
    status = classify_status(full_text)
    risk_text = pick_lines(lines, RISK_WORDS)
    customer_text = pick_lines(lines, CUSTOMER_WORDS)
    next_action = "\n".join([line for line in tomorrow_lines if line != "无"][:3])
    severity = "高" if any(word in risk_text for word in ["无法", "失败", "阻塞", "未通过"]) else ("中" if risk_text else "低")
    return {
        "entry_id": row["id"],
        "report_date": row.get("report_date", ""),
        "person_name": row.get("person_name", ""),
        "project_name": project_name,
        "module_name": infer_module(lines, project_name),
        "work_type": work_type,
        "status": status,
        "progress": extract_progress(full_text),
        "risk_text": risk_text,
        "customer_action": customer_text,
        "next_action": next_action,
        "management_summary": build_summary(lines, project_name, work_type, status),
        "followup_questions": build_followup(status, risk_text, customer_text, next_action),
        "severity": severity,
        "analysis_source": "rules",
        "analysis_model": "",
        "analysis_content_hash": row.get("content_hash", ""),
    }
