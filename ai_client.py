import json
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CONFIG_PATH = DATA_DIR / "ai_config.json"

DEFAULT_CONFIG = {
    "enabled": False,
    "base_url": "https://api.deepseek.com",
    "api_key": "",
    "model": "deepseek-chat",
    "timeout": 60,
    "max_rows": 60,
}

REVIEW_WORK_TYPES = [
    "需求确认",
    "功能开发",
    "问题排查修复",
    "测试联调验证",
    "数据报表处理",
    "配置部署运维",
    "设备电气调试",
    "文档会议支持",
    "其他",
    "无法判断",
]
SYSTEM_PROMPT = """你是 MOM/IOT 软件项目经理助手。
请基于日报内容，使用“定位-目标-信息-关键点-执行-闭环”的方法分析。
不要只复述日报，要给出项目管理判断；没有责任人、没有时间、没有证据的，不算闭环。
影响工单、质量、接口、扫码/IOT、权限、报表、验收的，优先级提高。
必须输出 JSON 对象，不要输出 Markdown。"""


def load_ai_config():
    config = DEFAULT_CONFIG.copy()
    if CONFIG_PATH.exists():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                config.update(loaded)
        except json.JSONDecodeError:
            pass
    config["enabled"] = bool(config.get("enabled"))
    config["timeout"] = int(config.get("timeout") or DEFAULT_CONFIG["timeout"])
    config["max_rows"] = int(config.get("max_rows") or DEFAULT_CONFIG["max_rows"])
    return config


def public_ai_config():
    config = load_ai_config()
    return {
        "enabled": config["enabled"],
        "base_url": config.get("base_url", ""),
        "model": config.get("model", ""),
        "timeout": config.get("timeout", DEFAULT_CONFIG["timeout"]),
        "max_rows": config.get("max_rows", DEFAULT_CONFIG["max_rows"]),
        "api_key_saved": bool(config.get("api_key")),
    }


def save_ai_config(payload):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    old = load_ai_config()
    config = DEFAULT_CONFIG.copy()
    config.update(old)
    for key in ["enabled", "base_url", "model", "timeout", "max_rows"]:
        if key in payload:
            config[key] = payload[key]
    api_key = str(payload.get("api_key") or "").strip()
    if api_key:
        config["api_key"] = api_key
    config["enabled"] = bool(config.get("enabled"))
    config["base_url"] = str(config.get("base_url") or "").strip().rstrip("/")
    config["model"] = str(config.get("model") or "").strip()
    config["timeout"] = max(10, int(config.get("timeout") or DEFAULT_CONFIG["timeout"]))
    config["max_rows"] = min(max(1, int(config.get("max_rows") or DEFAULT_CONFIG["max_rows"])), 300)
    CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    return public_ai_config()


def extract_json(text):
    text = str(text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            return json.loads(match.group(0))
        match = re.search(r"\[.*\]", text, re.S)
        if match:
            return json.loads(match.group(0))
        raise


def build_user_prompt(row):
    payload = {
        "日期": row.get("report_date", ""),
        "人员": row.get("person_name", ""),
        "岗位": row.get("position", ""),
        "组别": row.get("group_name", ""),
        "项目": row.get("project_name", ""),
        "工时": row.get("hours", ""),
        "工作总结": row.get("work_summary", ""),
        "输出内容": row.get("output_content", ""),
        "明日计划": row.get("tomorrow_plan", ""),
        "原始内容": row.get("raw_content", ""),
    }
    schema = {
        "module_name": "模块或业务域，没有则为空",
        "work_type": "开发/测试/现场实施/会议沟通/文档方案/上线支持/培训/其他",
        "status": "已完成/进行中/有阻塞/未明确",
        "progress": "明确百分比，例如 80%，没有则为空",
        "today_progress": "今日真实进展，不要复述，要判断完成了什么、证据是什么",
        "open_items": ["未闭环事项；没有责任人、时间、证据的也要列出"],
        "launch_risks": [
            {
                "priority": "P0/P1/P2",
                "risk": "上线风险",
                "business_link": "影响的业务链路，如工单/质量/接口/扫码/IOT/权限/报表/验收",
                "reason": "为什么这样分级",
                "owner": "责任人，没有则空",
                "due_date": "计划完成时间，没有则空",
            }
        ],
        "missing_info": ["缺失信息"],
        "tomorrow_top3": ["明日优先处理的3件事"],
        "pm_coordination": ["需要项目经理协调的人和事"],
        "management_summary": "兼容字段：汇总今日真实进展",
        "risk_text": "兼容字段：汇总P0/P1/P2风险和业务链路",
        "customer_action": "兼容字段：汇总PM协调事项",
        "next_action": "兼容字段：汇总明日优先处理事项",
        "followup_questions": ["兼容字段：汇总未闭环事项和缺失信息"],
        "severity": "高/中/低，按最高风险等级映射，P0=高，P1=中，P2=低",
    }
    return (
        "请分析下面这条日报，并按给定 JSON 字段返回。\n"
        "输出必须体现：1. 今日真实进展；2. 未闭环事项；3. 上线风险(P0/P1/P2)；"
        "4. 每个风险影响的业务链路；5. 缺失信息；6. 明日优先处理的3件事；"
        "7. 需要项目经理协调的人和事。\n"
        "注意：工时、人员、项目名称不要修改；没有依据的字段填空字符串或空数组。\n\n"
        f"日报数据：{json.dumps(payload, ensure_ascii=False)}\n\n"
        f"返回字段：{json.dumps(schema, ensure_ascii=False)}"
    )


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, dict):
                parts = [str(v).strip() for v in item.values() if str(v or "").strip()]
                if parts:
                    lines.append("；".join(parts))
            elif str(item).strip():
                lines.append(str(item).strip())
        return "\n".join(lines)
    if isinstance(value, dict):
        parts = [str(v).strip() for v in value.values() if str(v or "").strip()]
        return "；".join(parts)
    return str(value or "").strip()


def format_risks(result):
    risks = result.get("launch_risks") or result.get("risks") or result.get("上线风险")
    text = text_value(risks)
    return text or text_value(result.get("risk_text"))


def infer_severity(result):
    raw = text_value(result.get("severity"))
    if raw:
        return raw
    risk_text = format_risks(result)
    if "P0" in risk_text:
        return "高"
    if "P1" in risk_text:
        return "中"
    return "低" if risk_text else "低"


def normalize_ai_result(row, result, model):
    open_items = text_value(result.get("open_items") or result.get("未闭环事项"))
    missing_info = text_value(result.get("missing_info") or result.get("缺失信息"))
    questions = text_value(result.get("followup_questions"))
    if open_items or missing_info:
        questions = "\n".join(item for item in [questions, open_items, missing_info] if item)
    management_summary = text_value(result.get("management_summary")) or text_value(
        result.get("today_progress") or result.get("今日真实进展")
    )
    next_action = text_value(result.get("next_action")) or text_value(result.get("tomorrow_top3") or result.get("明日优先处理的3件事"))
    customer_action = text_value(result.get("customer_action")) or text_value(result.get("pm_coordination") or result.get("需要项目经理协调的人和事"))
    return {
        "entry_id": row["id"],
        "report_date": row.get("report_date", ""),
        "person_name": row.get("person_name", ""),
        "project_name": row.get("project_name", ""),
        "module_name": str(result.get("module_name") or "").strip(),
        "work_type": str(result.get("work_type") or "其他").strip(),
        "status": str(result.get("status") or "未明确").strip(),
        "progress": str(result.get("progress") or "").strip(),
        "risk_text": format_risks(result),
        "customer_action": customer_action,
        "next_action": next_action,
        "management_summary": management_summary,
        "followup_questions": str(questions or "").strip(),
        "severity": infer_severity(result),
        "analysis_source": "ai",
        "analysis_model": model,
        "analysis_content_hash": row.get("content_hash", ""),
    }


def analyze_daily_report_ai(row, config=None):
    config = config or load_ai_config()
    if not config.get("enabled"):
        raise ValueError("AI 未启用，请先保存 AI 设置")
    if not config.get("api_key"):
        raise ValueError("AI API Key 未配置")
    if not config.get("base_url") or not config.get("model"):
        raise ValueError("AI 接口地址和模型必须填写")

    endpoint = config["base_url"].rstrip("/") + "/chat/completions"
    body = {
        "model": config["model"],
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(row)},
        ],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    request = Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config['api_key']}",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=int(config.get("timeout") or 60)) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:500]
        raise RuntimeError(f"AI 接口返回 {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"AI 接口连接失败: {exc.reason}") from exc

    content = payload["choices"][0]["message"]["content"]
    result = extract_json(content)
    return normalize_ai_result(row, result, config["model"])


def normalize_review_result(row, result, model, source="ai"):
    work_type = str(result.get("work_type") or result.get("工作类型") or "无法判断").strip()
    type_aliases = {
        "需求沟通": "需求确认",
        "开发实现": "功能开发",
        "测试联调": "测试联调验证",
        "问题处理": "问题排查修复",
        "缺陷修复": "问题排查修复",
        "方案/文档": "文档会议支持",
        "文档资料": "文档会议支持",
        "上线部署": "配置部署运维",
        "项目管理/会议": "文档会议支持",
        "数据整理": "数据报表处理",
        "支持答疑": "文档会议支持",
        "设备调试": "设备电气调试",
        "其他事项": "其他",
        "其他": "其他",
        "低质量日报": "无法判断",
    }
    work_type = type_aliases.get(work_type, work_type)
    if work_type not in REVIEW_WORK_TYPES:
        work_type = "无法判断"
    try:
        score = int(float(result.get("quality_score") or result.get("score") or result.get("质量分") or 0))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(100, score))
    tags = text_value(result.get("issue_tags") or result.get("问题标签") or [])
    reason = text_value(
        result.get("score_reason")
        or result.get("打分理由")
        or result.get("deduction_reason")
        or result.get("quality_problems")
        or result.get("problems")
        or result.get("问题")
        or []
    )
    problems = "；".join([part for part in [reason, tags] if part])
    followup = text_value(result.get("followup_question") or result.get("追问问题") or result.get("followup_questions"))
    summary = text_value(
        result.get("understanding")
        or result.get("AI理解")
        or result.get("summary")
        or result.get("摘要")
        or result.get("management_summary")
    )
    level = text_value(result.get("quality_level") or result.get("质量等级"))
    if not level:
        level = "高" if score >= 80 else ("中" if score >= 60 else "低")
    return {
        "entry_id": row["id"],
        "ai_work_type": work_type,
        "ai_score": score,
        "ai_level": level,
        "ai_problems": problems,
        "ai_followup_question": followup,
        "ai_summary": summary,
        "ai_source": source,
        "analysis_model": model or "",
    }


def build_review_prompt(row):
    payload = {
        "日期": row.get("report_date", ""),
        "人员": row.get("person_name", ""),
        "岗位": row.get("position", ""),
        "项目": row.get("project_name", ""),
        "工时": row.get("hours", ""),
        "工作总结": row.get("work_summary", ""),
        "输出内容": row.get("output_content", ""),
        "明日计划": row.get("tomorrow_plan", ""),
        "原始内容": row.get("raw_content", ""),
    }
    schema = {
        "work_type": "只能从以下选：需求确认、功能开发、问题排查修复、测试联调验证、数据报表处理、配置部署运维、设备电气调试、文档会议支持、其他、无法判断",
        "understanding": "用一句具体业务动作说明这条日报到底在做什么，35-70字；必须尽量保留原文里的系统、模块、单据、接口、设备或项目名称；不要用他在、该员工在、主要围绕等空话开头；例：处理 WMS 和 U9 系统之间的出库单状态同步问题。",
        "quality_score": "0-100整数，只评价日报是否让管理者看得懂，不评价员工能力",
        "quality_level": "高/中/低",
        "score_reason": "用一句话说明为什么给这个分数，必须指出已写清的内容和缺失的内容",
        "issue_tags": ["对象不清、动作不清、结果不清、缺少下一步、内容过短、项目不清、无法判断等标签"],
        "followup_question": "如果管理者还需要追问，写一个具体问题；没有则为空",
    }
    return (
        "请作为软件项目管理助手，帮助用户读懂下面这条日报。用户看不懂开发、电气、系统运维人员写的日报，你要把原文翻译成管理者能理解的具体事项。\n"
        "你不是审批日报，也不要改工时或项目。你的任务只有四个：分类、解读、评分、说明评分理由。\n"
        "分类必须按主要工作内容选择一个，不要泛泛归类；同一条日报如果有多个事项，按占比最大或最核心的事项分类。\n"
        "AI解读必须具体：写清工作对象 + 动作 + 目的/结果。能识别出 WMS、U9、MES、IOT、PLC、接口、报表、单据、扫码、权限、看板、数据库等对象时必须写进去。\n"
        "禁止输出空泛句式：主要围绕、开展相关工作、进行处理、推进事项、需结合原文确认。\n"
        "评分要严格但可解释：对象、动作、结果、下一步越清楚分数越高；只有流水账或看不出产出的分数低。\n"
        "必须输出 JSON 对象，不要 Markdown，不要额外解释。\n\n"
        f"日报：{json.dumps(payload, ensure_ascii=False)}\n\n"
        f"返回字段：{json.dumps(schema, ensure_ascii=False)}"
    )

def analyze_daily_review_ai(row, config=None):
    config = config or load_ai_config()
    if not config.get("enabled"):
        raise ValueError("AI 未启用，请先保存 AI 设置")
    if not config.get("api_key"):
        raise ValueError("AI API Key 未配置")
    if not config.get("base_url") or not config.get("model"):
        raise ValueError("AI 接口地址和模型必须填写")

    endpoint = config["base_url"].rstrip("/") + "/chat/completions"
    body = {
        "model": config["model"],
        "messages": [
            {"role": "system", "content": "你是软件项目日报AI理解助手，只输出 JSON。"},
            {"role": "user", "content": build_review_prompt(row)},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    request = Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config['api_key']}",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=int(config.get("timeout") or 60)) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:500]
        raise RuntimeError(f"AI 接口返回 {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"AI 接口连接失败: {exc.reason}") from exc

    result = extract_json(payload["choices"][0]["message"]["content"])
    return normalize_review_result(row, result, config["model"])

