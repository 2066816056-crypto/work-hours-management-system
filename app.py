import hashlib
import html
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import socket
import sys
import tempfile
import time
from copy import copy
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, quote, urlparse

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, PatternFill, Side
from openpyxl.utils import get_column_letter

from ai_client import (
    analyze_daily_report_ai,
    analyze_daily_review_ai,
    extract_json,
    load_ai_config,
    normalize_ai_result,
    public_ai_config,
    save_ai_config,
)
from cleaner import (
    MAX_DAILY_HOURS,
    distribute_evenly,
    file_sha256,
    normalize_project_name,
    parse_period,
    read_daily_report_export,
    read_people_file,
    split_project_parts,
    work_hours_for_segments,
)
from db import (
    DATA_DIR,
    add_anomalies,
    apply_employee_profiles,
    adjust_work_allocation,
    backup_database,
    calendar_for_date,
    clear_report_scope,
    connect,
    create_batch,
    delete_employee,
    delete_import_batch,
    employee_lookup,
    finish_batch,
    init_db,
    normalize_existing_project_names,
    project_alias_lookup,
    scope_summary,
    rows_to_dicts,
    delete_leave_record,
    employee_requires_daily_report_on_date,
    rebuild_final_work_entries_view,
    rebuild_person_day_summary,
    rebuild_standard_work_allocations,
    upsert_phase1_import_records,
    upsert_semantic_analysis,
    upsert_project_alias,
    upsert_employee,
    upsert_leave_record,
    upsert_project,
    validate_day_hours,
)
from semantic import analyze_log


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
UPLOAD_DIR = DATA_DIR / "uploads"
EXPORT_DIR = DATA_DIR / "exports"
TEMPLATE_DIR = BASE_DIR / "templates"
PERFORMANCE_SCORE_TEMPLATE = TEMPLATE_DIR / "performance_score_template.xlsx"
PERFORMANCE_FIXED_PROJECTS_CONFIG = TEMPLATE_DIR / "performance_fixed_projects.json"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
ALLOWED_UPLOAD_SUFFIXES = {".xlsx", ".xls"}
IMPORT_PREVIEW_TTL_SECONDS = 30 * 60
IMPORT_PREVIEW_SESSIONS = {}
AUTH_ENABLED = os.environ.get("AUTH_ENABLED", "1").lower() not in {"0", "false", "no", "off"}
AUTH_USERNAME = os.environ.get("AUTH_USERNAME", "admin")
AUTH_DEFAULT_PASSWORD = "admin123456"
AUTH_PASSWORD = os.environ.get("AUTH_PASSWORD", AUTH_DEFAULT_PASSWORD)
AUTH_PASSWORD_HASH = os.environ.get("AUTH_PASSWORD_HASH", "").strip()
AUTH_VIEWER_USERNAME = os.environ.get("AUTH_VIEWER_USERNAME", "viewer")
AUTH_VIEWER_PASSWORD = os.environ.get("AUTH_VIEWER_PASSWORD", "viewer123456")
AUTH_VIEWER_PASSWORD_HASH = os.environ.get("AUTH_VIEWER_PASSWORD_HASH", "").strip()
AUTH_FORCE_PASSWORD_CHANGE = os.environ.get("AUTH_FORCE_PASSWORD_CHANGE", "0").lower() in {"1", "true", "yes", "on"}
AUTH_TTL_SECONDS = int(os.environ.get("AUTH_TTL_SECONDS", str(8 * 60 * 60)))
AUTH_COOKIE_NAME = "daily_report_session"
AUTH_SESSIONS = {}


def auth_password_hash(password):
    """Create a salted password hash for passwords changed in the web UI."""
    iterations = 600_000
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def auth_password_matches(password, stored_hash):
    stored_hash = str(stored_hash or "")
    if stored_hash.startswith("pbkdf2_sha256$"):
        try:
            _, iterations_text, salt_hex, digest_hex = stored_hash.split("$", 3)
            iterations = int(iterations_text)
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(digest_hex)
            actual = hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), salt, iterations)
            return hmac.compare_digest(actual, expected)
        except (TypeError, ValueError):
            return False
    if stored_hash.startswith("sha256$"):
        return hmac.compare_digest(
            hashlib.sha256(str(password or "").encode("utf-8")).hexdigest(),
            stored_hash.split("$", 1)[1],
        )
    return False


def configured_password_hash(password, configured_hash=""):
    configured_hash = str(configured_hash or "").strip()
    if configured_hash:
        return f"sha256${configured_hash}"
    return auth_password_hash(password)


def ensure_auth_accounts():
    """Create the persisted account records from deployment environment settings once."""
    configured_accounts = [
        {
            "username": AUTH_USERNAME,
            "role": "admin",
            "password": AUTH_PASSWORD,
            "configured_hash": AUTH_PASSWORD_HASH,
        }
    ]
    if AUTH_VIEWER_USERNAME:
        configured_accounts.append(
            {
                "username": AUTH_VIEWER_USERNAME,
                "role": "viewer",
                "password": AUTH_VIEWER_PASSWORD,
                "configured_hash": AUTH_VIEWER_PASSWORD_HASH,
            }
        )
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL DEFAULT 'viewer',
                password_hash TEXT NOT NULL,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        for account in configured_accounts:
            conn.execute(
                """
                INSERT OR IGNORE INTO auth_accounts
                    (username, role, password_hash, must_change_password, active, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    account["username"],
                    account["role"],
                    configured_password_hash(account["password"], account["configured_hash"]),
                    int(AUTH_FORCE_PASSWORD_CHANGE),
                    now,
                    now,
                ),
            )


def auth_account(username):
    ensure_auth_accounts()
    with connect() as conn:
        return conn.execute(
            "SELECT username, role, password_hash, must_change_password, active FROM auth_accounts WHERE username = ?",
            (str(username or ""),),
        ).fetchone()


def change_auth_password(username, new_password):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        cursor = conn.execute(
            """
            UPDATE auth_accounts
            SET password_hash = ?, must_change_password = 0, updated_at = ?
            WHERE username = ? AND active = 1
            """,
            (auth_password_hash(new_password), now, str(username or "")),
        )
        return cursor.rowcount > 0


def using_default_auth_password():
    admin_uses_default = not AUTH_PASSWORD_HASH and AUTH_PASSWORD == AUTH_DEFAULT_PASSWORD
    viewer_uses_default = (
        bool(AUTH_VIEWER_USERNAME)
        and not AUTH_VIEWER_PASSWORD_HASH
        and AUTH_VIEWER_PASSWORD == "viewer123456"
    )
    return AUTH_ENABLED and (admin_uses_default or viewer_uses_default)


def parse_cookie_header(header):
    cookies = {}
    for part in (header or "").split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        cookies[key.strip()] = value.strip()
    return cookies


def authenticate_account(username, password):
    username = str(username or "")
    account = auth_account(username)
    if account and int(account["active"] or 0) and auth_password_matches(password, account["password_hash"]):
        return {
            "username": account["username"],
            "role": account["role"],
            "must_change_password": bool(account["must_change_password"]),
        }
    return None


def auth_cookie(token, max_age=AUTH_TTL_SECONDS):
    secure = "; Secure" if os.environ.get("AUTH_SECURE_COOKIE", "").lower() in {"1", "true", "yes"} else ""
    return f"{AUTH_COOKIE_NAME}={token}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax{secure}"


def clear_auth_cookie():
    return f"{AUTH_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"


def login_page_html(error=""):
    error_html = f'<div class="error">{html.escape(str(error))}</div>' if error else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>工时项目日报系统登录</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      background: #eef3f9;
      color: #0f1f38;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
    }}
    .login-card {{
      width: min(420px, calc(100vw - 32px));
      padding: 32px;
      background: #fff;
      border: 1px solid #d8e2ef;
      border-radius: 10px;
      box-shadow: 0 16px 40px rgba(15, 31, 56, 0.12);
    }}
    h1 {{ margin: 0 0 8px; font-size: 24px; }}
    p {{ margin: 0 0 24px; color: #607189; }}
    label {{ display: block; margin: 16px 0 8px; font-weight: 700; }}
    input {{
      width: 100%;
      height: 42px;
      padding: 0 12px;
      border: 1px solid #cbd8e8;
      border-radius: 6px;
      font-size: 15px;
    }}
    button {{
      width: 100%;
      height: 44px;
      margin-top: 24px;
      border: 0;
      border-radius: 6px;
      background: #2f7df6;
      color: #fff;
      font-weight: 700;
      font-size: 16px;
      cursor: pointer;
    }}
    .error {{
      margin: 0 0 12px;
      padding: 10px 12px;
      border-radius: 6px;
      background: #fff1f0;
      color: #c02626;
      border: 1px solid #ffd6d2;
    }}
  </style>
</head>
<body>
  <form class="login-card" method="post" action="/api/login">
    <h1>工时项目日报系统</h1>
    <p>请输入账号和密码后继续访问。</p>
    {error_html}
    <label for="username">账号</label>
    <input id="username" name="username" autocomplete="username" required autofocus>
    <label for="password">密码</label>
    <input id="password" name="password" type="password" autocomplete="current-password" required>
    <button type="submit">登录</button>
  </form>
</body>
</html>"""


def change_password_page_html(error=""):
    error_html = f'<div class="error">{html.escape(str(error))}</div>' if error else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>首次登录修改密码</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #eef3f9; color: #0f1f38; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; }}
    .card {{ width: min(460px, calc(100vw - 32px)); padding: 32px; background: #fff; border: 1px solid #d8e2ef; border-radius: 16px; box-shadow: 0 18px 45px rgba(15, 31, 56, .12); }}
    h1 {{ margin: 0 0 10px; font-size: 24px; }}
    p {{ color: #52637a; line-height: 1.6; }}
    label {{ display: block; margin: 18px 0 6px; font-weight: 600; }}
    input {{ width: 100%; padding: 11px 12px; border: 1px solid #c7d3e2; border-radius: 8px; font-size: 16px; }}
    button {{ width: 100%; margin-top: 24px; padding: 12px; border: 0; border-radius: 8px; background: #1769e0; color: #fff; font-size: 16px; cursor: pointer; }}
    .error {{ margin: 14px 0; padding: 10px 12px; border-radius: 8px; background: #fff0f0; color: #b42318; }}
  </style>
</head>
<body>
  <form class="card" method="post" action="/api/change-password">
    <h1>请先修改密码</h1>
    <p>这是首次登录的临时密码。修改成功后，临时密码将立即失效。</p>
    {error_html}
    <label for="new_password">新密码</label>
    <input id="new_password" name="new_password" type="password" autocomplete="new-password" minlength="8" required autofocus>
    <label for="confirm_password">确认新密码</label>
    <input id="confirm_password" name="confirm_password" type="password" autocomplete="new-password" minlength="8" required>
    <button type="submit">保存新密码并进入系统</button>
  </form>
</body>
</html>"""


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def json_bytes(payload, status=200):
    return status, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False).encode("utf-8")


def bad_request(message):
    return json_bytes({"ok": False, "error": message}, 400)


def parse_flag(value, default=1):
    if value is None or value == "":
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "是", "需要", "需填", "应填"}:
        return 1
    if text in {"0", "false", "no", "n", "否", "不需要", "无需", "不填"}:
        return 0
    return default


def query_filters(query):
    params = parse_qs(query)
    where = ["hours > 0"]
    values = []
    if params.get("start", [""])[0]:
        where.append("report_date >= ?")
        values.append(params["start"][0])
    if params.get("end", [""])[0]:
        where.append("report_date <= ?")
        values.append(params["end"][0])
    if params.get("person", [""])[0]:
        where.append("person_name LIKE ?")
        values.append(f"%{params['person'][0]}%")
    if params.get("project", [""])[0]:
        where.append("project_name LIKE ?")
        values.append(f"%{params['project'][0]}%")
    return (" WHERE " + " AND ".join(where)) if where else "", values


def metric_query_filters(query, metric):
    params = parse_qs(query)
    where = [] if metric == "diff" else ["hours > 0"]
    values = []
    if params.get("start", [""])[0]:
        where.append("report_date >= ?")
        values.append(params["start"][0])
    if params.get("end", [""])[0]:
        where.append("report_date <= ?")
        values.append(params["end"][0])
    if params.get("person", [""])[0]:
        where.append("person_name LIKE ?")
        values.append(f"%{params['person'][0]}%")
    if params.get("project", [""])[0]:
        where.append("project_name LIKE ?")
        values.append(f"%{params['project'][0]}%")
    return (" WHERE " + " AND ".join(where)) if where else "", values


def normalize_metric(value):
    return value if value in {"actual", "standard", "diff"} else "actual"


def metric_source_table(metric):
    if metric == "standard":
        return "standard_work_entries"
    if metric == "diff":
        return """
            (
                SELECT
                    NULL AS id,
                    NULL AS raw_report_id,
                    'diff|' || report_date || '|' || person_name || '|' || project_name AS content_hash,
                    report_date,
                    person_name,
                    position,
                    group_name,
                    project_name,
                    MAX(project_type) AS project_type,
                    '' AS start_time,
                    '' AS end_time,
                    ROUND(SUM(delta_hours), 2) AS hours,
                    '' AS submit_time,
                    '' AS approval_status,
                    GROUP_CONCAT(NULLIF(work_summary, ''), CHAR(10) || '---' || CHAR(10)) AS work_summary,
                    '' AS output_content,
                    '' AS tomorrow_plan,
                    '' AS raw_content,
                    project_name AS raw_title,
                    '' AS allocation_method,
                    MAX(is_manual) AS is_manual,
                    '' AS confirmed_at,
                    MAX(calendar_type) AS calendar_type,
                    MAX(confirmation_status) AS confirmation_status
                FROM (
                    SELECT report_date, person_name, position, group_name, project_name, project_type,
                           work_summary, is_manual, calendar_type, confirmation_status, hours AS delta_hours
                    FROM final_work_entries
                    UNION ALL
                    SELECT report_date, person_name, position, group_name, project_name, project_type,
                           work_summary, is_manual, calendar_type, confirmation_status, -hours AS delta_hours
                    FROM standard_work_entries
                )
                GROUP BY report_date, person_name, position, group_name, project_name
                HAVING ABS(SUM(delta_hours)) > 0.004
            )
        """
    return "final_work_entries"


def allocation_filters(query):
    where, values = query_filters(query)
    return where, values


def date_range_from_query(query):
    params = parse_qs(query)
    preset = params.get("range", [""])[0] or params.get("preset", [""])[0]
    today = pd.Timestamp.now().normalize()
    start = params.get("start", [""])[0]
    end = params.get("end", [""])[0]
    if preset == "today":
        start = end = today.strftime("%Y-%m-%d")
    elif preset == "yesterday":
        day = today - pd.Timedelta(days=1)
        start = end = day.strftime("%Y-%m-%d")
    elif preset == "this_week":
        start = (today - pd.Timedelta(days=today.weekday())).strftime("%Y-%m-%d")
        end = today.strftime("%Y-%m-%d")
    elif preset == "last_week":
        week_start = today - pd.Timedelta(days=today.weekday() + 7)
        start = week_start.strftime("%Y-%m-%d")
        end = (week_start + pd.Timedelta(days=6)).strftime("%Y-%m-%d")
    elif preset == "this_month":
        start = today.replace(day=1).strftime("%Y-%m-%d")
        end = today.strftime("%Y-%m-%d")
    elif preset == "last_month":
        month_start = today.replace(day=1)
        last_month_end = month_start - pd.Timedelta(days=1)
        start = last_month_end.replace(day=1).strftime("%Y-%m-%d")
        end = last_month_end.strftime("%Y-%m-%d")
    elif preset == "this_quarter":
        quarter_month = ((today.month - 1) // 3) * 3 + 1
        start = today.replace(month=quarter_month, day=1).strftime("%Y-%m-%d")
        end = today.strftime("%Y-%m-%d")
    return start, end


def compact_cell_text(value):
    return re.sub(r"\s+", "", str(value or "").strip())


def display_cell_text(value):
    return re.sub(r"\s+", "", str(value or "").strip())


def unique_ordered(values):
    result = []
    seen = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def expand_project_names(values):
    names = []
    for value in values or []:
        names.extend(split_project_column_name(value))
    return unique_ordered(names)


def split_project_column_name(project_name):
    return unique_ordered(re.split(r"[、，,]+", str(project_name or "")))


def load_performance_fixed_projects(workbook=None):
    if PERFORMANCE_FIXED_PROJECTS_CONFIG.exists():
        try:
            payload = json.loads(PERFORMANCE_FIXED_PROJECTS_CONFIG.read_text(encoding="utf-8"))
            if isinstance(payload, list):
                return expand_project_names(payload)
        except (OSError, json.JSONDecodeError):
            pass
    template_projects = []
    if workbook and "绩效-项目经理评分" in workbook.sheetnames:
        ws = workbook["绩效-项目经理评分"]
        calc_start = None
        for col in range(1, ws.max_column + 1):
            if compact_cell_text(ws.cell(2, col).value) == "项目数":
                calc_start = col
                break
        if calc_start and calc_start > 5:
            template_projects = [
                display_cell_text(ws.cell(2, col).value)
                for col in range(5, calc_start)
                if display_cell_text(ws.cell(2, col).value)
            ]
    if template_projects:
        return expand_project_names(template_projects)
    return []


def save_performance_fixed_projects(projects):
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    selected = unique_ordered(projects)
    PERFORMANCE_FIXED_PROJECTS_CONFIG.write_text(
        json.dumps(selected, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return selected


def copy_cell_format(source, target):
    if source.has_style:
        target._style = copy(source._style)
    target.number_format = source.number_format
    target.protection = copy(source.protection)
    target.alignment = copy(source.alignment)


def snapshot_cell_format(cell):
    return {
        "style": copy(cell._style) if cell.has_style else None,
        "number_format": cell.number_format,
        "protection": copy(cell.protection),
        "alignment": copy(cell.alignment),
    }


def apply_cell_format(format_snapshot, target):
    if format_snapshot["style"] is not None:
        target._style = copy(format_snapshot["style"])
    target.number_format = format_snapshot["number_format"]
    target.protection = copy(format_snapshot["protection"])
    target.alignment = copy(format_snapshot["alignment"])


def set_cell_font_color(cell, color):
    font = copy(cell.font)
    font.color = color
    cell.font = font


def set_cell_font_bold(cell, bold=True):
    font = copy(cell.font)
    font.bold = bold
    cell.font = font


def set_range_border(ws, min_row, max_row, min_col, max_col, style="thin", color="FF000000"):
    side = Side(style=style, color=color)
    border = Border(left=side, right=side, top=side, bottom=side)
    for row in range(min_row, max_row + 1):
        for col in range(min_col, max_col + 1):
            ws.cell(row, col).border = border


def set_range_alignment(ws, min_row, max_row, min_col, max_col, *, wrap=True, horizontal="center", vertical="center"):
    alignment = Alignment(horizontal=horizontal, vertical=vertical, wrap_text=wrap)
    for row in range(min_row, max_row + 1):
        for col in range(min_col, max_col + 1):
            ws.cell(row, col).alignment = alignment


def set_print_area(ws, max_row, max_col, start_row=1):
    ws.print_area = f"$A${start_row}:${get_column_letter(max_col)}${max_row}"


def hide_reference_performance_sheets(wb):
    for sheet_name in wb.sheetnames:
        if sheet_name.startswith("平均系数"):
            wb[sheet_name].sheet_state = "hidden"


def clear_sheet_images(ws):
    if hasattr(ws, "_images"):
        ws._images = []


def clear_sheet_filter(ws):
    ws.auto_filter.ref = None


def delete_trailing_columns(ws, last_used_col):
    if ws.max_column > last_used_col:
        ws.delete_cols(last_used_col + 1, ws.max_column - last_used_col)


def delete_trailing_rows(ws, last_used_row):
    if ws.max_row > last_used_row:
        ws.delete_rows(last_used_row + 1, ws.max_row - last_used_row)


def clear_sheet_rows(ws, start_row, end_row, end_col):
    for row in range(start_row, end_row + 1):
        for col in range(1, end_col + 1):
            ws.cell(row, col).value = None


def ensure_sheet_rows(ws, last_row):
    if ws.max_row < last_row:
        ws.insert_rows(ws.max_row + 1, last_row - ws.max_row)


def unmerge_title_row(ws):
    for merged in list(ws.merged_cells.ranges):
        if merged.min_row == 1 and merged.max_row == 1:
            try:
                ws.unmerge_cells(str(merged))
            except KeyError:
                pass


def reset_title_merge(ws, end_col):
    unmerge_title_row(ws)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=end_col)


def find_resigned_status_in_backups(person_name):
    backup_dir = DATA_DIR / "backups"
    if not backup_dir.exists():
        return ""
    backup_paths = sorted(backup_dir.glob("*.sqlite3"), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in backup_paths[:80]:
        try:
            conn = sqlite3.connect(str(path))
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                """
                SELECT employee_status
                FROM employees
                WHERE person_name = ?
                  AND employee_status NOT IN ('', '离职')
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (person_name,),
            ).fetchone()
            conn.close()
            if row and str(row["employee_status"] or "").strip():
                return str(row["employee_status"] or "").strip()
        except sqlite3.Error:
            try:
                conn.close()
            except Exception:
                pass
    return ""


def employee_status_for_performance(employee, status_cache):
    status = str(employee.get("employee_status") or "").strip()
    if status and status != "离职":
        return status
    person_name = str(employee.get("person_name") or "").strip()
    if person_name not in status_cache:
        status_cache[person_name] = find_resigned_status_in_backups(person_name)
    return status_cache.get(person_name) or status or "离职"


def performance_score_reason(status):
    return "试用期员工最高85" if "试用" in str(status or "") else ""


def month_label_from_range(start, end):
    basis = start or end or pd.Timestamp.now().strftime("%Y-%m-%d")
    try:
        return f"{int(str(basis)[5:7])}月"
    except (TypeError, ValueError):
        return "本月"


def performance_scope_bounds(conn, start, end):
    if start and end:
        return start, end
    bounds = conn.execute(
        """
        SELECT MIN(report_date) AS start_date, MAX(report_date) AS end_date
        FROM final_work_entries
        WHERE hours > 0
        """
    ).fetchone()
    return start or (bounds["start_date"] if bounds else ""), end or (bounds["end_date"] if bounds else "")


def performance_people_and_projects(conn, query):
    params = parse_qs(query)
    start, end = performance_scope_bounds(conn, *date_range_from_query(query))
    person_filter = params.get("person", [""])[0].strip()
    project_filter = params.get("project", [""])[0].strip()

    people_clauses = ["pds.final_expected_hours > 0"]
    people_values = []
    if start:
        people_clauses.append("pds.work_date >= ?")
        people_values.append(start)
    if end:
        people_clauses.append("pds.work_date <= ?")
        people_values.append(end)
    if person_filter:
        people_clauses.append("e.person_name LIKE ?")
        people_values.append(f"%{person_filter}%")
    if project_filter:
        people_clauses.append(
            """
            EXISTS (
                SELECT 1
                FROM final_work_entries f
                WHERE f.person_name = e.person_name
                  AND f.report_date = pds.work_date
                  AND f.hours > 0
                  AND f.project_name LIKE ?
            )
            """
        )
        people_values.append(f"%{project_filter}%")

    people = rows_to_dicts(
        conn.execute(
            f"""
            SELECT e.id, e.person_name, e.employee_status, e.department, e.position, e.group_name,
                   e.hire_date, e.resignation_date, e.active,
                   MIN(pds.work_date) AS scope_start, MAX(pds.work_date) AS scope_end
            FROM person_day_summary pds
            JOIN employees e ON e.id = pds.employee_id
            WHERE {' AND '.join(people_clauses)}
            GROUP BY e.id, e.person_name, e.employee_status, e.department, e.position, e.group_name,
                     e.hire_date, e.resignation_date, e.active
            ORDER BY COALESCE(NULLIF(e.department, ''), e.group_name), e.person_name
            """,
            people_values,
        )
    )

    project_clauses = [
        "f.hours > 0",
        "f.project_name != ''",
        "(e.hire_date = '' OR f.report_date >= e.hire_date)",
        "(e.resignation_date = '' OR f.report_date <= e.resignation_date)",
    ]
    project_values = []
    if start:
        project_clauses.append("f.report_date >= ?")
        project_values.append(start)
    if end:
        project_clauses.append("f.report_date <= ?")
        project_values.append(end)
    if person_filter:
        project_clauses.append("f.person_name LIKE ?")
        project_values.append(f"%{person_filter}%")
    if project_filter:
        project_clauses.append("f.project_name LIKE ?")
        project_values.append(f"%{project_filter}%")

    project_rows = rows_to_dicts(
        conn.execute(
            f"""
            SELECT f.person_name, f.project_name, COUNT(DISTINCT f.report_date) AS day_count
            FROM final_work_entries f
            JOIN employees e ON e.person_name = f.person_name
            WHERE {' AND '.join(project_clauses)}
            GROUP BY f.person_name, f.project_name
            ORDER BY f.person_name, f.project_name
            """,
            project_values,
        )
    )
    return people, project_rows, start, end


def rebuild_project_manager_sheet(ws, people, projects_by_person, fixed_projects, month_label):
    yellow_fill = PatternFill(fill_type="solid", fgColor="FFFFFF00")
    center_alignment = Alignment(horizontal="center", vertical="center")
    calc_labels = ["项目数", "项目类型数", "平均分1", "日报扣分", "周报扣分", "平均分2", "项目系数", "项目评分\n（项目经理）"]
    source_max_row = ws.max_row
    source_max_col = ws.max_column
    unmerge_title_row(ws)
    calc_start = next(
        (col for col in range(1, ws.max_column + 1) if compact_cell_text(ws.cell(2, col).value) == "项目数"),
        6,
    )
    existing_project_cols = max(0, calc_start - 5)
    if existing_project_cols:
        ws.delete_cols(5, existing_project_cols)

    fixed_projects = expand_project_names(fixed_projects)
    fixed_names = set(fixed_projects)
    nonfixed_column_by_person = {}
    nonfixed_columns = []
    for employee in people:
        person_name = employee["person_name"]
        person_projects = unique_ordered(
            row["project_name"] for row in projects_by_person.get(person_name, [])
        )
        nonfixed_projects = [project for project in person_projects if project not in fixed_names]
        if not nonfixed_projects:
            continue
        column_name = "、".join(nonfixed_projects)
        nonfixed_column_by_person[person_name] = column_name
        if column_name not in nonfixed_columns:
            nonfixed_columns.append(column_name)
    project_columns = list(fixed_projects)
    project_columns.extend(nonfixed_columns)
    if not project_columns:
        project_columns.append("项目")

    ws.insert_cols(5, len(project_columns))
    total_cols = 4 + len(project_columns) + len(calc_labels)
    data_last_row = 2 + len(people)
    last_row = max(data_last_row, source_max_row)
    ensure_sheet_rows(ws, last_row)
    clear_sheet_rows(ws, 3, last_row, max(total_cols, source_max_col + len(project_columns)))

    reset_title_merge(ws, total_cols)
    ws.cell(1, 1).value = f"项目+研发{month_label}绩效评定汇总表"
    set_cell_font_bold(ws.cell(1, 1), True)
    ws.cell(1, 1).alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = ws.row_dimensions[1].height or 22.5
    ws.row_dimensions[2].height = ws.row_dimensions[2].height or 33

    headers = ["姓名", "员工状态", "部门", "评分原因", *project_columns, *calc_labels]
    for col, header in enumerate(headers, start=1):
        cell = ws.cell(2, col)
        cell.value = header
        copy_cell_format(ws.cell(2, min(col, source_max_col)), cell)
        if 5 <= col < 5 + len(project_columns):
            cell.alignment = copy(ws.cell(2, 4).alignment)
            if header in fixed_names:
                set_cell_font_color(cell, "FFFF0000")
            else:
                set_cell_font_color(cell, "FF000000")
        set_cell_font_bold(cell, col <= 4)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for col in range(1, total_cols + 1):
        width = 18 if 5 <= col < 5 + len(project_columns) else 14
        if col == 1:
            width = 12
        elif col == 2:
            width = 14
        elif col == 3:
            width = 16
        elif col == 4:
            width = 22
        elif 5 <= col < 5 + len(project_columns):
            header = str(ws.cell(2, col).value or "")
            width = min(max(10, len(header) * 1.4), 24)
        ws.column_dimensions[get_column_letter(col)].width = width

    status_cache = {}
    project_start_col = 5
    project_end_col = project_start_col + len(project_columns) - 1
    calc_col = project_end_col + 1
    avg1_col = calc_col + 2
    daily_deduct_col = calc_col + 3
    weekly_deduct_col = calc_col + 4
    avg2_col = calc_col + 5
    coefficient_col = calc_col + 6
    score_col = calc_col + 7
    row_formats = [
        snapshot_cell_format(ws.cell(3, min(col, source_max_col)))
        for col in range(1, total_cols + 1)
    ]

    for offset, employee in enumerate(people, start=3):
        for col in range(1, total_cols + 1):
            apply_cell_format(row_formats[col - 1], ws.cell(offset, col))
        person_name = employee["person_name"]
        status = employee_status_for_performance(employee, status_cache)
        person_projects = unique_ordered(row["project_name"] for row in projects_by_person.get(person_name, []))
        person_project_set = set(person_projects)
        ws.cell(offset, 1).value = person_name
        ws.cell(offset, 2).value = status
        ws.cell(offset, 3).value = employee.get("department") or employee.get("group_name") or ""
        ws.cell(offset, 4).value = performance_score_reason(status)

        marked_columns = 0
        for index, project_column in enumerate(project_columns, start=project_start_col):
            if project_column in fixed_names and project_column in person_project_set:
                ws.cell(offset, index).fill = yellow_fill
                marked_columns += 1
                continue
            if project_column == nonfixed_column_by_person.get(person_name):
                ws.cell(offset, index).fill = yellow_fill
                marked_columns += 1

        project_range = f"{get_column_letter(project_start_col)}{offset}:{get_column_letter(project_end_col)}{offset}"
        ws.cell(offset, calc_col).value = len(person_project_set)
        ws.cell(offset, calc_col + 1).value = marked_columns
        ws.cell(offset, avg1_col).value = f"=IFERROR(AVERAGE({project_range}),0)"
        ws.cell(offset, avg2_col).value = (
            f"=MAX(0,{get_column_letter(avg1_col)}{offset}-"
            f"{get_column_letter(daily_deduct_col)}{offset}-{get_column_letter(weekly_deduct_col)}{offset})"
        )
        ws.cell(offset, coefficient_col).value = None
        ws.cell(offset, score_col).value = (
            f"=IFERROR({get_column_letter(avg2_col)}{offset}*{get_column_letter(coefficient_col)}{offset},0)"
        )

    for row in range(2, last_row + 1):
        for col in range(1, total_cols + 1):
            ws.cell(row, col).alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for col in range(19, min(26, total_cols) + 1):
            ws.cell(row, col).alignment = center_alignment
        for col in (21, 25):
            if col <= total_cols:
                set_cell_font_color(ws.cell(row, col), "FF000000")

    set_range_border(ws, 2, data_last_row, 1, total_cols)
    set_range_alignment(ws, 2, data_last_row, 1, total_cols, wrap=True)

    clear_sheet_filter(ws)
    delete_trailing_columns(ws, total_cols)
    delete_trailing_rows(ws, data_last_row)
    ws.freeze_panes = "D3"
    set_print_area(ws, data_last_row, total_cols)
    return score_col


def rebuild_performance_total_sheet(ws, people, project_score_col, month_label, score_formats=None):
    header_fill = PatternFill(fill_type="solid", fgColor="FFE2F0D9")
    source_max_row = ws.max_row
    source_max_col = ws.max_column
    data_last_row = 2 + len(people)
    last_row = max(data_last_row, source_max_row)
    ensure_sheet_rows(ws, last_row)
    clear_sheet_rows(ws, 3, last_row, source_max_col)

    reset_title_merge(ws, source_max_col)
    ws.cell(1, 1).value = f"项目+研发{month_label}绩效评定汇总表"
    set_cell_font_bold(ws.cell(1, 1), True)
    ws.cell(1, 1).alignment = Alignment(horizontal="center", vertical="center")
    ws.cell(2, 10).value = f"{month_label}绩效\n得分"
    for col in range(1, source_max_col + 1):
        ws.cell(2, col).fill = header_fill
        set_cell_font_bold(ws.cell(2, col), True)
        ws.cell(2, col).alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    score_letter = get_column_letter(project_score_col)
    status_cache = {}
    row_formats = [snapshot_cell_format(ws.cell(3, col)) for col in range(1, source_max_col + 1)]
    for row_index, employee in enumerate(people, start=3):
        for col in range(1, source_max_col + 1):
            apply_cell_format(row_formats[col - 1], ws.cell(row_index, col))
        status = employee_status_for_performance(employee, status_cache)
        ws.cell(row_index, 1).value = employee["person_name"]
        ws.cell(row_index, 2).value = status
        ws.cell(row_index, 3).value = employee.get("department") or employee.get("group_name") or ""
        ws.cell(row_index, 5).value = f"=D{row_index}*0.25"
        ws.cell(row_index, 6).value = f"='绩效-项目经理评分'!{score_letter}{row_index}"
        ws.cell(row_index, 7).value = f"=F{row_index}*0.25"
        ws.cell(row_index, 9).value = f"=H{row_index}*0.5"
        ws.cell(row_index, 10).value = f"=E{row_index}+G{row_index}+I{row_index}"
        ws.cell(row_index, 11).value = f"=VLOOKUP(J{row_index},绩效分数对应表!B:C,2,1)"
        ws.cell(row_index, 12).value = performance_score_reason(status)

    if score_formats:
        format_by_col = {
            4: score_formats[0],
            5: score_formats[0],
            6: score_formats[1],
            7: score_formats[1],
            8: score_formats[2],
            9: score_formats[2],
        }
        for row in range(3, data_last_row + 1):
            for col, format_snapshot in format_by_col.items():
                apply_cell_format(format_snapshot, ws.cell(row, col))

    set_range_border(ws, 2, data_last_row, 1, source_max_col)
    set_range_alignment(ws, 2, data_last_row, 1, source_max_col, wrap=True)
    ws.freeze_panes = "A3"
    set_print_area(ws, data_last_row, source_max_col)
    clear_sheet_filter(ws)
    delete_trailing_columns(ws, source_max_col)
    delete_trailing_rows(ws, data_last_row)


def export_performance_score_workbook(query=""):
    if not PERFORMANCE_SCORE_TEMPLATE.exists():
        raise FileNotFoundError("未找到绩效汇总模板")
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    wb = load_workbook(PERFORMANCE_SCORE_TEMPLATE)
    fixed_projects = load_performance_fixed_projects(wb)
    with connect() as conn:
        aliases = project_alias_lookup(conn)
        people, project_rows, start, end = performance_people_and_projects(conn, query)
    normalized_fixed_projects = []
    for project in fixed_projects:
        normalized = normalize_project_name(project, aliases)
        if normalized:
            normalized_fixed_projects.append(normalized)
    fixed_projects = unique_ordered(normalized_fixed_projects)
    projects_by_person = {}
    for row in project_rows:
        project_names = split_project_column_name(row["project_name"]) or [str(row["project_name"] or "").strip()]
        for project_name in project_names:
            project_name = normalize_project_name(project_name, aliases)
            if not project_name:
                continue
            item = dict(row)
            item["project_name"] = project_name
            projects_by_person.setdefault(row["person_name"], []).append(item)

    month_label = month_label_from_range(start, end)
    project_score_col = rebuild_project_manager_sheet(
        wb["绩效-项目经理评分"], people, projects_by_person, fixed_projects, month_label
    )
    project_sheet = wb["绩效-项目经理评分"]
    score_formats = [
        snapshot_cell_format(project_sheet["U3"]),
        snapshot_cell_format(project_sheet["X3"]),
        snapshot_cell_format(project_sheet["Z3"]),
    ]
    rebuild_performance_total_sheet(wb["绩效-总表"], people, project_score_col, month_label, score_formats)
    clear_sheet_images(wb["绩效-项目经理评分"])
    clear_sheet_images(wb["绩效-总表"])
    hide_reference_performance_sheets(wb)

    suffix = f"{start or 'all'}_{end or 'all'}".replace("-", "")
    output = EXPORT_DIR / f"绩效评分汇总_{suffix}.xlsx"
    wb.save(output)
    return output


def scoped_where_dates(query, date_column="report_date"):
    start, end = date_range_from_query(query)
    params = parse_qs(query)
    values = []
    clauses = ["1=1"]
    if start:
        clauses.append(f"{date_column} >= ?")
        values.append(start)
    if end:
        clauses.append(f"{date_column} <= ?")
        values.append(end)
    person = params.get("person", [""])[0].strip()
    project = params.get("project", [""])[0].strip()
    if person and date_column == "report_date":
        clauses.append("person_name LIKE ?")
        values.append(f"%{person}%")
    if project and date_column == "report_date":
        clauses.append("project_name LIKE ?")
        values.append(f"%{project}%")
    return " WHERE " + " AND ".join(clauses), values, start, end


def latest_report_date(conn):
    row = conn.execute("SELECT MAX(report_date) AS report_date FROM final_work_entries WHERE hours > 0").fetchone()
    return row["report_date"] if row else ""


def date_from_query(conn, query):
    params = parse_qs(query)
    return params.get("date", [""])[0] or latest_report_date(conn)


def hours_to_person_days(hours):
    return round(float(hours or 0) / 8, 1)


def build_daily_project_people_summary(conn, start_date, end_date, project="", person=""):
    clauses = [
        "report_date >= ?",
        "report_date <= ?",
        "hours > 0",
        "COALESCE(project_name, '') != ''",
        "project_name NOT LIKE '%、%'",
    ]
    values = [start_date, end_date]
    if project:
        clauses.append("project_name LIKE ?")
        values.append(f"%{project}%")
    if person:
        clauses.append("person_name LIKE ?")
        values.append(f"%{person}%")
    where_sql = " AND ".join(clauses)

    def read_entries(table_name):
        return rows_to_dicts(
            conn.execute(
                f"""
                SELECT project_name, person_name,
                       MAX(position) AS position,
                       MAX(group_name) AS group_name,
                       COUNT(DISTINCT report_date) AS day_count,
                       MAX(report_date) AS last_date,
                       ROUND(SUM(hours), 2) AS hours
                FROM {table_name}
                WHERE {where_sql}
                GROUP BY project_name, person_name
                """,
                values,
            )
        )

    def read_daily_entries(table_name):
        return rows_to_dicts(
            conn.execute(
                f"""
                SELECT report_date, project_name, person_name,
                       MAX(position) AS position,
                       MAX(group_name) AS group_name,
                       ROUND(SUM(hours), 2) AS hours
                FROM {table_name}
                WHERE {where_sql}
                GROUP BY report_date, project_name, person_name
                """,
                values,
            )
        )

    actual_rows = read_entries("final_work_entries")
    standard_rows = read_entries("standard_work_entries")
    actual_daily_rows = read_daily_entries("final_work_entries")
    standard_daily_rows = read_daily_entries("standard_work_entries")

    expected_clauses = ["pds.work_date >= ?", "pds.work_date <= ?"]
    expected_values = [start_date, end_date]
    if person:
        expected_clauses.append("e.person_name LIKE ?")
        expected_values.append(f"%{person}%")
    expected_rows = rows_to_dicts(
        conn.execute(
            f"""
            SELECT e.person_name,
                   MAX(e.department) AS department,
                   MAX(e.position) AS position,
                   MAX(e.group_name) AS group_name,
                   ROUND(SUM(pds.final_expected_hours), 2) AS expected_hours
            FROM person_day_summary pds
            JOIN employees e ON e.id = pds.employee_id
            WHERE {" AND ".join(expected_clauses)}
            GROUP BY e.person_name
            """,
            expected_values,
        )
    )

    projects = {}
    people = {}

    def project_bucket(name):
        bucket = projects.setdefault(
            name,
            {
                "project_name": name,
                "actual_hours": 0.0,
                "standard_hours": 0.0,
                "people_names": set(),
                "last_date": "",
            },
        )
        return bucket

    def person_bucket(name):
        bucket = people.setdefault(
            name,
            {
                "person_name": name,
                "department": "",
                "position": "",
                "group_name": "",
                "expected_hours": 0.0,
                "actual_hours": 0.0,
                "standard_hours": 0.0,
                "project_names": set(),
                "last_date": "",
            },
        )
        return bucket

    for row in expected_rows:
        bucket = person_bucket(row["person_name"])
        bucket["department"] = row.get("department") or bucket["department"]
        bucket["position"] = row.get("position") or bucket["position"]
        bucket["group_name"] = row.get("group_name") or bucket["group_name"]
        bucket["expected_hours"] = round(float(row.get("expected_hours") or 0), 2)

    for source_key, rows in [("actual_hours", actual_rows), ("standard_hours", standard_rows)]:
        for row in rows:
            hours = round(float(row.get("hours") or 0), 2)
            project_name = row.get("project_name") or "-"
            person_name = row.get("person_name") or "-"
            project_bucket(project_name)[source_key] = round(project_bucket(project_name)[source_key] + hours, 2)
            project_bucket(project_name)["people_names"].add(person_name)
            project_bucket(project_name)["last_date"] = max(project_bucket(project_name)["last_date"], row.get("last_date") or "")
            person_info = person_bucket(person_name)
            person_info[source_key] = round(person_info[source_key] + hours, 2)
            person_info["position"] = row.get("position") or person_info["position"]
            person_info["group_name"] = row.get("group_name") or person_info["group_name"]
            person_info["project_names"].add(project_name)
            person_info["last_date"] = max(person_info["last_date"], row.get("last_date") or "")

    if project:
        people = {name: row for name, row in people.items() if row["project_names"]}

    project_rows = []
    for row in projects.values():
        actual = round(float(row["actual_hours"] or 0), 2)
        standard = round(float(row["standard_hours"] or 0), 2)
        diff = round(actual - standard, 2)
        project_rows.append(
            {
                "project_name": row["project_name"],
                "people_count": len(row["people_names"]),
                "actual_hours": actual,
                "actual_person_days": hours_to_person_days(actual),
                "standard_hours": standard,
                "standard_person_days": hours_to_person_days(standard),
                "diff_hours": diff,
                "diff_person_days": hours_to_person_days(diff),
                "last_date": row["last_date"],
            }
        )

    person_rows = []
    for row in people.values():
        expected = round(float(row["expected_hours"] or 0), 2)
        actual = round(float(row["actual_hours"] or 0), 2)
        standard = round(float(row["standard_hours"] or 0), 2)
        diff = round(actual - standard, 2)
        person_rows.append(
            {
                "person_name": row["person_name"],
                "department": row["department"],
                "position": row["position"],
                "group_name": row["group_name"],
                "expected_hours": expected,
                "expected_person_days": hours_to_person_days(expected),
                "actual_hours": actual,
                "actual_person_days": hours_to_person_days(actual),
                "standard_hours": standard,
                "standard_person_days": hours_to_person_days(standard),
                "diff_hours": diff,
                "diff_person_days": hours_to_person_days(diff),
                "project_count": len(row["project_names"]),
                "last_date": row["last_date"],
            }
        )

    person_rows = [
        row
        for row in person_rows
        if max(
            float(row.get("expected_hours") or 0),
            float(row.get("actual_hours") or 0),
            float(row.get("standard_hours") or 0),
        )
        > 0
    ]
    project_rows.sort(key=lambda item: (-abs(item["standard_hours"] or item["actual_hours"]), item["project_name"]))
    person_rows.sort(key=lambda item: (-max(item["expected_hours"], item["actual_hours"], item["standard_hours"]), item["person_name"]))
    summary = {
        "project_count": len(project_rows),
        "person_count": len(person_rows),
        "expected_hours": round(sum(row["expected_hours"] for row in person_rows), 2),
        "actual_hours": round(sum(row["actual_hours"] for row in person_rows), 2),
        "standard_hours": round(sum(row["standard_hours"] for row in person_rows), 2),
    }
    summary["diff_hours"] = round(summary["actual_hours"] - summary["standard_hours"], 2)
    summary.update({f"{key}_person_days": hours_to_person_days(value) for key, value in summary.items() if key.endswith("_hours")})
    daily_map = {}
    for source_key, rows in [("actual_hours", actual_daily_rows), ("standard_hours", standard_daily_rows)]:
        for row in rows:
            key = (
                row.get("report_date") or "",
                row.get("project_name") or "-",
                row.get("person_name") or "-",
            )
            item = daily_map.setdefault(
                key,
                {
                    "date": key[0],
                    "project_name": key[1],
                    "person_name": key[2],
                    "position": row.get("position") or "",
                    "group_name": row.get("group_name") or "",
                    "actual_hours": 0.0,
                    "standard_hours": 0.0,
                },
            )
            item[source_key] = round(float(item[source_key] or 0) + float(row.get("hours") or 0), 2)
    daily_entries = []
    for item in daily_map.values():
        item["diff_hours"] = round(float(item["actual_hours"] or 0) - float(item["standard_hours"] or 0), 2)
        item["actual_person_days"] = hours_to_person_days(item["actual_hours"])
        item["standard_person_days"] = hours_to_person_days(item["standard_hours"])
        daily_entries.append(item)
    daily_entries.sort(key=lambda item: (item["date"], item["person_name"], item["project_name"]))
    dates = [
        {"date": ts.strftime("%Y-%m-%d"), "label": ts.strftime("%m/%d")}
        for ts in pd.date_range(start=start_date, end=end_date)
    ]
    return {
        "start": start_date,
        "end": end_date,
        "dates": dates,
        "summary": summary,
        "projects": project_rows,
        "people": person_rows,
        "daily_entries": daily_entries[:2000],
    }


def mark_related_anomalies(conn, employee_id=None, work_date="", status="resolved", note=""):
    clauses = ["COALESCE(status, 'pending') IN ('pending', 'processing')"]
    values = []
    if employee_id:
        clauses.append("employee_id = ?")
        values.append(employee_id)
    if work_date:
        clauses.append("work_date = ?")
        values.append(work_date)
    if len(clauses) == 1:
        return 0
    values.extend([status, pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"), note])
    sql = f"""
        UPDATE anomalies
        SET status = ?, resolved_at = ?, resolution_note = ?
        WHERE {' AND '.join(clauses)}
    """
    return conn.execute(sql, values).rowcount


def cancel_confirmation_for_day(conn, employee_id, work_date, reason):
    conn.execute(
        """
        UPDATE person_day_summary
        SET confirmation_status = 'pending_confirmation',
            confirmed_by = '',
            confirmed_at = '',
            updated_at = ?
        WHERE employee_id = ? AND work_date = ?
        """,
        (pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"), employee_id, work_date),
    )
    conn.execute(
        """
        INSERT INTO adjustment_history (
            allocation_id, raw_report_id, employee_id, work_date, old_hours, new_hours,
            adjustment_reason, operator, created_at
        )
        VALUES (NULL, NULL, ?, ?, 0, 0, ?, 'system', ?)
        """,
        (employee_id, work_date, reason, pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")),
    )


def has_split_project_sql():
    return "project_name LIKE '%、%'"


def save_upload(handler, field_name="file"):
    content_type = handler.headers.get("Content-Type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise ValueError("上传请求格式错误，请使用表单方式上传 Excel 文件")
    try:
        content_length = int(handler.headers.get("Content-Length", "0"))
    except ValueError as exc:
        raise ValueError("无法识别上传文件大小") from exc
    if content_length <= 0:
        raise ValueError("上传文件为空")
    if content_length > MAX_UPLOAD_BYTES:
        raise ValueError(f"上传文件不能超过 {MAX_UPLOAD_BYTES // 1024 // 1024}MB")

    body = handler.rfile.read(content_length)
    message = BytesParser(policy=email_policy).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    )
    file_part = None
    form_fields = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name == field_name:
            file_part = part
        elif name:
            form_fields[name] = (part.get_content() or "").strip()
    handler.form_fields = form_fields
    if file_part is None or not file_part.get_filename():
        raise ValueError("没有收到上传文件")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = Path(file_part.get_filename()).name
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_UPLOAD_SUFFIXES:
        raise ValueError("文件格式不支持，请上传 .xlsx 或 .xls 文件")
    payload = file_part.get_payload(decode=True) or b""
    if not payload:
        raise ValueError("上传文件为空")
    if len(payload) > MAX_UPLOAD_BYTES:
        raise ValueError(f"上传文件不能超过 {MAX_UPLOAD_BYTES // 1024 // 1024}MB")
    target = UPLOAD_DIR / f"{Path(filename).stem}_{os.getpid()}_{next(tempfile._get_candidate_names())}{suffix}"
    with open(target, "wb") as handle:
        handle.write(payload)
    return target, filename


def report_import_scope(records):
    dates = sorted({record.get("report_date") for record in records if record.get("report_date")})
    people = sorted({record.get("person_name") for record in records if record.get("person_name")})
    return {
        "start_date": dates[0] if dates else "",
        "end_date": dates[-1] if dates else "",
        "dates": dates,
        "people": people,
    }


def ensure_report_employee(conn, person_name, anomalies):
    if not person_name:
        return None
    employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
    if employee:
        return employee["id"]
    upsert_employee(conn, person_name, "", "", "新人员待确认")
    anomalies.append(
        {
            "location": "人员档案",
            "source_row": None,
            "issue": "日报中出现新人员，已标记为新人员待确认",
            "target": person_name,
        }
    )
    return conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()["id"]


def annotate_anomalies(conn, records, anomalies):
    by_row = {record.get("source_row"): record for record in records if record.get("source_row")}
    employee_ids = {
        row["person_name"]: row["id"]
        for row in conn.execute("SELECT id, person_name FROM employees").fetchall()
        if row["person_name"]
    }
    for item in anomalies:
        record = by_row.get(item.get("source_row"))
        if record:
            item.setdefault("work_date", record.get("report_date", ""))
            item.setdefault("employee_name", record.get("person_name", ""))
        target = str(item.get("target") or "")
        if not item.get("work_date") and len(target) >= 10 and target[:4].isdigit():
            item["work_date"] = target[:10]
            name = target[11:].strip()
            if name:
                item.setdefault("employee_name", name)
        employee_name = item.get("employee_name") or item.get("person_name")
        if employee_name and not item.get("employee_id"):
            item["employee_id"] = employee_ids.get(employee_name)


def record_source_hash(record):
    return hashlib.sha256(
        "|".join(
            [
                record.get("person_name", ""),
                record.get("report_date", ""),
                record.get("original_project_name", record.get("project_name", "")),
                record.get("original_time_range", ""),
                record.get("raw_content", ""),
            ]
        ).strip().encode("utf-8")
    ).hexdigest()


def existing_raw_report_hashes(conn):
    rows = conn.execute(
        """
        SELECT employee_name, report_date, original_project_name,
               original_time_range, original_content
        FROM raw_reports
        """
    ).fetchall()
    return {
        record_source_hash(
            {
                "person_name": row["employee_name"] or "",
                "report_date": row["report_date"] or "",
                "original_project_name": row["original_project_name"] or "",
                "original_time_range": row["original_time_range"] or "",
                "raw_content": row["original_content"] or "",
            }
        )
        for row in rows
    }


def cleanup_import_previews():
    now = time.time()
    expired = [
        token
        for token, session in IMPORT_PREVIEW_SESSIONS.items()
        if session.get("expires_at", 0) <= now
    ]
    for token in expired:
        session = IMPORT_PREVIEW_SESSIONS.pop(token, {})
        path = Path(session.get("path", ""))
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass


def classify_import_issue(issue):
    text = str(issue or "")
    if "重复" in text:
        return "重复记录"
    if "缺少" in text or "未识别今日工作内容" in text or "无法识别日报日期" in text:
        return "字段缺失"
    if "时间" in text or "工时" in text:
        return "时间异常"
    if "项目" in text:
        return "项目未匹配"
    if "人员" in text or "提交人" in text:
        return "人员未识别"
    return "其他问题"


def import_detail_row(record=None, issue_type="可正常导入", issue=""):
    record = record or {}
    return {
        "row": record.get("source_row") or "",
        "person": record.get("person_name") or "",
        "date": record.get("report_date") or "",
        "project": record.get("original_project_name") or record.get("project_name") or "",
        "time": record.get("original_time_range") or "",
        "issue_type": issue_type,
        "issue": issue,
    }


def compact_import_detail_rows(rows, limit=100):
    compacted = []
    seen = set()
    for row in rows:
        key = (
            row.get("row") or "",
            row.get("person") or "",
            row.get("date") or "",
            row.get("project") or "",
            row.get("time") or "",
            row.get("issue_type") or "",
            row.get("issue") or "",
        )
        if key in seen:
            continue
        seen.add(key)
        compacted.append(row)
        if len(compacted) >= limit:
            break
    return compacted


def actionable_import_anomalies(anomalies):
    result = []
    seen = set()
    for item in anomalies:
        if classify_import_issue(item.get("issue")) == "重复记录":
            continue
        key = (
            item.get("location", ""),
            item.get("work_date", ""),
            item.get("employee_name") or item.get("person_name") or "",
            item.get("source_row") or "",
            item.get("issue", ""),
            item.get("target", ""),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def expected_report_requirements(conn, start_date, end_date):
    if not start_date or not end_date:
        return []
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    employees = conn.execute(
        """
        SELECT id, person_name, department, position, group_name,
               hire_date, resignation_date, needs_daily_report, active, employee_status
        FROM employees
        ORDER BY person_name
        """
    ).fetchall()
    rows = []
    for date_value in pd.date_range(start_date, end_date):
        work_date = date_value.date().isoformat()
        calendar = calendar_for_date(conn, work_date)
        base_expected = float(calendar["base_expected_hours"] or 0)
        for employee in employees:
            if not employee_requires_daily_report_on_date(employee, work_date):
                continue
            leave_rows = conn.execute(
                """
                SELECT exception_type, hours, reason
                FROM leave_records
                WHERE COALESCE(is_active, 1) = 1
                  AND (employee_id = ? OR person_name = ?)
                  AND (work_date = ? OR report_date = ?)
                """,
                (employee["id"], employee["person_name"], work_date, work_date),
            ).fetchall()
            leave_hours = 0.0
            exemption_hours = 0.0
            overtime_hours = 0.0
            exception_types = []
            for leave in leave_rows:
                kind = leave["exception_type"] or "full_day_leave"
                hours = float(leave["hours"] if leave["hours"] is not None else base_expected)
                if kind in {"full_day_leave", "partial_leave", "hourly_leave"}:
                    leave_hours += hours
                elif kind in {"compensatory_leave", "exempt"}:
                    exemption_hours += hours
                elif kind == "overtime":
                    overtime_hours += hours
                exception_types.append(kind)
            final_expected = max(round(base_expected - leave_hours - exemption_hours + overtime_hours, 2), 0.0)
            rows.append(
                {
                    "employee_id": employee["id"],
                    "person_name": employee["person_name"],
                    "department": employee["department"],
                    "position": employee["position"],
                    "group_name": employee["group_name"],
                    "work_date": work_date,
                    "calendar_type": calendar["calendar_type"],
                    "base_expected_hours": base_expected,
                    "leave_hours": round(leave_hours, 2),
                    "exemption_hours": round(exemption_hours, 2),
                    "overtime_hours": round(overtime_hours, 2),
                    "final_expected_hours": final_expected,
                    "exception_types": ",".join(dict.fromkeys(exception_types)),
                }
            )
    return rows


def build_expected_precheck(conn, records, scope):
    if not scope["start_date"] or not scope["end_date"]:
        return {
            "expected_person_days": 0,
            "expected_people_count": 0,
            "expected_filled_count": 0,
            "missing_expected_count": 0,
            "not_required_but_reported_count": 0,
            "attendance_exception_count": 0,
            "overtime_count": 0,
            "leave_or_exempt_count": 0,
            "detail_rows": [],
        }
    requirements = expected_report_requirements(conn, scope["start_date"], scope["end_date"])
    requirement_map = {
        (row["work_date"], row["person_name"]): row
        for row in requirements
    }
    expected_rows = [row for row in requirements if float(row["final_expected_hours"] or 0) > 0]
    expected_keys = {(row["work_date"], row["person_name"]) for row in expected_rows}
    reported_keys = {
        (record.get("report_date"), record.get("person_name"))
        for record in records
        if record.get("report_date") and record.get("person_name")
    }
    missing_keys = sorted(expected_keys - reported_keys)
    not_required_keys = sorted(
        key for key in reported_keys
        if key not in expected_keys
        and (not requirement_map.get(key) or float(requirement_map[key]["final_expected_hours"] or 0) <= 0)
    )
    exception_rows = [
        row for row in requirements
        if row["leave_hours"] > 0 or row["exemption_hours"] > 0 or row["overtime_hours"] > 0
    ]
    detail_rows = []
    for work_date, person_name in missing_keys[:50]:
        req = requirement_map[(work_date, person_name)]
        detail_rows.append(
            import_detail_row(
                {
                    "person_name": person_name,
                    "report_date": work_date,
                    "original_time_range": "",
                    "project_name": "",
                },
                "应填未填",
                f"应填 {req['final_expected_hours']}h，预检文件中未发现该人员日报",
            )
        )
    for work_date, person_name in not_required_keys[:50]:
        req = requirement_map.get((work_date, person_name))
        reason = "不在应填名单内"
        if req:
            reason = f"最终应填 {req['final_expected_hours']}h，仍发现日报"
        detail_rows.append(
            import_detail_row(
                {
                    "person_name": person_name,
                    "report_date": work_date,
                    "original_time_range": "",
                    "project_name": "",
                },
                "无需填报但有日报",
                reason,
            )
        )
    return {
        "expected_person_days": len(expected_rows),
        "expected_people_count": len({row["person_name"] for row in expected_rows}),
        "expected_filled_count": len(expected_keys & reported_keys),
        "missing_expected_count": len(missing_keys),
        "not_required_but_reported_count": len(not_required_keys),
        "attendance_exception_count": len(exception_rows),
        "overtime_count": sum(1 for row in requirements if row["overtime_hours"] > 0),
        "leave_or_exempt_count": sum(1 for row in requirements if row["leave_hours"] > 0 or row["exemption_hours"] > 0),
        "detail_rows": detail_rows,
    }


def build_import_precheck(path, filename):
    cleanup_import_previews()
    source_hash = file_sha256(path)
    with connect() as conn:
        employee_map = employee_lookup(conn)
        project_aliases = project_alias_lookup(conn)
        records, anomalies = read_daily_report_export(path, employee_map, project_aliases)
        scope = report_import_scope(records)
        known_projects = {
            row["project_name"]
            for row in conn.execute("SELECT project_name FROM projects").fetchall()
            if row["project_name"]
        }
        existing_hashes = existing_raw_report_hashes(conn)

        by_row = {record.get("source_row"): record for record in records if record.get("source_row")}
        seen_hashes = set()
        detail_rows = []
        category_counts = {
            "可正常导入": 0,
            "人员未识别": 0,
            "项目未匹配": 0,
            "时间异常": 0,
            "字段缺失": 0,
            "重复记录": 0,
            "应填未填": 0,
            "无需填报但有日报": 0,
        }
        duplicate_hashes = set()
        historical_duplicate_hashes = set()
        row_issue_types = {}
        issue_priority = {"人员未识别": 1, "字段缺失": 2, "时间异常": 3, "项目未匹配": 4, "重复记录": 5}
        for anomaly in anomalies:
            issue_type = classify_import_issue(anomaly.get("issue"))
            source_row = anomaly.get("source_row")
            if not source_row or issue_type not in category_counts:
                continue
            current = row_issue_types.get(source_row)
            if not current or issue_priority.get(issue_type, 99) < issue_priority.get(current[0], 99):
                row_issue_types[source_row] = (issue_type, anomaly.get("issue", ""))

        precheck_records = []
        seen_source_rows = set()
        for record in records:
            source_key = record.get("source_row") or record_source_hash(record)
            if source_key in seen_source_rows:
                continue
            seen_source_rows.add(source_key)
            precheck_records.append(record)

        for record in precheck_records:
            row_hash = record_source_hash(record)
            if row_hash in seen_hashes:
                duplicate_hashes.add(row_hash)
                category_counts["重复记录"] += 1
                detail_rows.append(import_detail_row(record, "重复记录", "同一文件内重复记录"))
                continue
            seen_hashes.add(row_hash)
            if row_hash in existing_hashes:
                historical_duplicate_hashes.add(row_hash)
                category_counts["重复记录"] += 1
                detail_rows.append(import_detail_row(record, "重复记录", "与历史日报重复"))
                continue
            row_issue = row_issue_types.get(record.get("source_row"))
            if row_issue:
                category_counts[row_issue[0]] += 1
                detail_rows.append(import_detail_row(record, row_issue[0], row_issue[1]))
                continue
            if record.get("allocation_method") == "time_review":
                category_counts["时间异常"] += 1
                detail_rows.append(import_detail_row(record, "时间异常", "项目时间段超出 08:30-18:00，已扣除午休，需人工审核确认"))
                continue
            if record.get("person_name") and record.get("person_name") not in employee_map:
                category_counts["人员未识别"] += 1
                detail_rows.append(import_detail_row(record, "人员未识别", "日报人员未在人员档案中"))
                continue
            if not record.get("project_name"):
                category_counts["项目未匹配"] += 1
                detail_rows.append(import_detail_row(record, "项目未匹配", "缺少关联项目"))
                continue
            if not record.get("person_name") or not record.get("report_date"):
                category_counts["字段缺失"] += 1
                detail_rows.append(import_detail_row(record, "字段缺失", "缺少人员或日报日期"))
                continue
            if record.get("hours") is None or float(record.get("hours") or 0) <= 0:
                category_counts["时间异常"] += 1
                detail_rows.append(import_detail_row(record, "时间异常", "无法识别有效工时"))
                continue
            category_counts["可正常导入"] += 1

        for anomaly in anomalies:
            issue_type = classify_import_issue(anomaly.get("issue"))
            if issue_type not in category_counts:
                continue
            if anomaly.get("source_row") in row_issue_types:
                continue
            record = by_row.get(anomaly.get("source_row"))
            category_counts[issue_type] += 1
            detail_rows.append(import_detail_row(record, issue_type, anomaly.get("issue", "")))

        expected_precheck = build_expected_precheck(conn, records, scope)
        category_counts["应填未填"] = expected_precheck["missing_expected_count"]
        category_counts["无需填报但有日报"] = expected_precheck["not_required_but_reported_count"]
        detail_rows.extend(expected_precheck["detail_rows"])
        visible_detail_rows = compact_import_detail_rows(detail_rows, 100)

        token = secrets.token_urlsafe(24)
        IMPORT_PREVIEW_SESSIONS[token] = {
            "path": str(path),
            "filename": filename,
            "source_hash": source_hash,
            "created_at": time.time(),
            "expires_at": time.time() + IMPORT_PREVIEW_TTL_SECONDS,
        }
        return {
            "ok": True,
            "preview_token": token,
            "expires_in": IMPORT_PREVIEW_TTL_SECONDS,
            "filename": filename,
            "total_rows": len({record.get("source_row") for record in records if record.get("source_row")}) or len(records),
            "importable_rows": category_counts["可正常导入"],
            "duplicate_rows": category_counts["重复记录"],
            "same_file_duplicate_rows": len(duplicate_hashes),
            "historical_duplicate_rows": len(historical_duplicate_hashes),
            "unknown_people_count": category_counts["人员未识别"],
            "unmatched_project_count": category_counts["项目未匹配"],
            "time_issue_count": category_counts["时间异常"],
            "missing_field_count": category_counts["字段缺失"],
            "expected_person_days": expected_precheck["expected_person_days"],
            "expected_people_count": expected_precheck["expected_people_count"],
            "expected_filled_count": expected_precheck["expected_filled_count"],
            "missing_expected_count": expected_precheck["missing_expected_count"],
            "not_required_but_reported_count": expected_precheck["not_required_but_reported_count"],
            "attendance_exception_count": expected_precheck["attendance_exception_count"],
            "overtime_count": expected_precheck["overtime_count"],
            "leave_or_exempt_count": expected_precheck["leave_or_exempt_count"],
            "date_start": scope["start_date"],
            "date_end": scope["end_date"],
            "people_count": len(scope["people"]),
            "affected_people_count": len(scope["people"]),
            "affected_date_count": len(scope["dates"]),
            "category_counts": category_counts,
            "detail_total": len({(row.get("row"), row.get("issue_type"), row.get("issue")) for row in detail_rows}),
            "detail_rows": visible_detail_rows,
        }


def confirm_import_precheck(token, mode="incremental", adjustment_policy="invalidate"):
    cleanup_import_previews()
    session = IMPORT_PREVIEW_SESSIONS.pop(token, None)
    if not session:
        raise ValueError("预检结果已失效，请重新预检")
    path = Path(session["path"])
    if not path.exists():
        raise ValueError("预检文件已不存在，请重新上传")
    try:
        result = import_report_file(path, session["filename"], mode, mode == "overwrite", adjustment_policy)
        result["preview_token"] = token
        return result
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def import_preview(path, filename):
    with connect() as conn:
        records, anomalies = read_daily_report_export(path, employee_lookup(conn), project_alias_lookup(conn))
        scope = report_import_scope(records)
        employee_ids = [
            row["id"]
            for row in conn.execute(
                f"SELECT id FROM employees WHERE person_name IN ({','.join('?' for _ in scope['people'])})",
                scope["people"],
            ).fetchall()
        ] if scope["people"] else []
        summary = scope_summary(conn, employee_ids, scope["start_date"], scope["end_date"])
        return {
            "ok": True,
            "filename": filename,
            "total_rows": len(records),
            "date_start": scope["start_date"],
            "date_end": scope["end_date"],
            "people_count": len(scope["people"]),
            "people": scope["people"],
            "existing_raw_reports": summary["raw_reports"],
            "confirmed_allocations": summary["confirmed_allocations"],
            "active_adjustments": summary["active_adjustments"],
            "parse_anomalies": len(anomalies),
        }


def import_report_file(path, filename, mode="incremental", confirm_overwrite=False, adjustment_policy="invalidate"):
    source_hash = file_sha256(path)
    with connect() as conn:
        lookup = employee_lookup(conn)
        records, anomalies = read_daily_report_export(path, lookup, project_alias_lookup(conn))
        scope = report_import_scope(records)

        profile_missing = set()
        hours_by_person_day = {}
        report_dates = set()
        employee_ids = set()
        known_projects = {
            row["project_name"]
            for row in conn.execute("SELECT project_name FROM projects").fetchall()
            if row["project_name"]
        }
        for record in records:
            employee_id = ensure_report_employee(conn, record["person_name"], anomalies)
            if employee_id:
                employee_ids.add(employee_id)
            if not record.get("project_name"):
                anomalies.append(
                    {
                        "location": "项目匹配",
                        "source_row": record.get("source_row"),
                        "issue": "缺少关联项目，需人工处理",
                        "target": record.get("person_name", ""),
                    }
                )

            if not record.get("position") or not record.get("group_name"):
                profile_missing.add(record["person_name"])
            key = (record["report_date"], record["person_name"])
            hours_by_person_day[key] = hours_by_person_day.get(key, 0) + float(record.get("hours") or 0)
            if record.get("report_date"):
                report_dates.add(record["report_date"])

        for person in sorted(profile_missing):
            if person:
                anomalies.append(
                    {
                        "location": "人员档案",
                        "source_row": None,
                        "issue": "未维护岗位或组别",
                        "target": person,
                    }
                )
        for (report_date, person), hours in sorted(hours_by_person_day.items()):
            if hours > 12:
                anomalies.append(
                    {
                        "location": "人员每日汇总",
                        "source_row": None,
                        "issue": f"当日工时超过 12 小时: {round(hours, 2)}",
                        "target": f"{report_date} {person}",
                        "work_date": report_date,
                        "employee_name": person,
                    }
                )
        cleared = {}
        backup_path = ""
        if mode == "overwrite":
            if not confirm_overwrite:
                preview = scope_summary(conn, employee_ids, scope["start_date"], scope["end_date"])
                raise ValueError(
                    f"覆盖导入需要二次确认：{scope['start_date']} 至 {scope['end_date']}，"
                    f"{len(scope['people'])} 名人员，已确认工时 {preview['confirmed_allocations']} 条，"
                    f"人工调整 {preview['active_adjustments']} 条"
                )
            backup_path = backup_database("overwrite_import_scope")
            cleared = clear_report_scope(
                conn,
                employee_ids,
                scope["start_date"],
                scope["end_date"],
                "覆盖日期范围重新导入，原人工调整保留为失效历史",
            )

        existing_hashes = existing_raw_report_hashes(conn)
        seen_hashes = set()
        has_new_record = False
        for record in records:
            row_hash = record_source_hash(record)
            if row_hash in seen_hashes:
                continue
            seen_hashes.add(row_hash)
            if row_hash not in existing_hashes:
                has_new_record = True
                break
        if mode != "overwrite" and records and not has_new_record:
            return {
                "ok": True,
                "batch_id": None,
                "total_rows": len(records),
                "inserted": 0,
                "updated": 0,
                "skipped": len(records),
                "anomalies": 0,
                "allocated": 0,
                "invalid": 0,
                "manual_confirm": 0,
                "mode": mode,
                "date_start": scope["start_date"],
                "date_end": scope["end_date"],
                "affected_people_count": len(scope["people"]),
                "affected_date_count": len(scope["dates"]),
                "duplicate_only": True,
            }

        batch_id = create_batch(conn, filename, source_hash)
        phase1 = upsert_phase1_import_records(
            conn,
            records,
            batch_id,
            filename,
            {"employee_ids": employee_ids, "start_date": scope["start_date"], "end_date": scope["end_date"]},
        )
        add_missing_report_issues(conn, report_dates, anomalies, set(scope["people"]))
        annotate_anomalies(conn, records, anomalies)
        stored_anomalies = (
            actionable_import_anomalies(anomalies)
            if phase1["inserted_raw"] or phase1["allocated"] or phase1["invalid"]
            else []
        )
        duplicate_anomalies = sum(1 for item in anomalies if classify_import_issue(item.get("issue")) == "重复记录")
        skipped_count = phase1["duplicate_raw"] + duplicate_anomalies
        total_rows = len({record.get("source_row") for record in records if record.get("source_row")}) or len(records)
        rebuild_semantic_analysis(conn)
        add_anomalies(conn, batch_id, stored_anomalies)
        finish_batch(conn, batch_id, total_rows, phase1["inserted_raw"], 0, skipped_count, len(stored_anomalies))
        return {
            "ok": True,
            "batch_id": batch_id,
            "total_rows": total_rows,
            "inserted": phase1["inserted_raw"],
            "updated": 0,
            "skipped": skipped_count,
            "anomalies": len(stored_anomalies),
            "allocated": phase1["allocated"],
            "invalid": phase1["invalid"],
            "manual_confirm": phase1["manual_confirm"],
            "mode": mode,
            "date_start": scope["start_date"],
            "date_end": scope["end_date"],
            "people_count": len(scope["people"]),
            "affected_people_count": len(scope["people"]),
            "affected_date_count": len(scope["dates"]),
            "backup_path": backup_path,
            "cleared": cleared,
            "adjustment_policy": adjustment_policy,
        }


def import_people_file(path):
    people = read_people_file(path)
    with connect() as conn:
        names = [person["person_name"] for person in people if person.get("person_name")]
        deactivated = 0
        if names:
            placeholders = ",".join("?" for _ in names)
            deactivated = conn.execute(
                f"UPDATE employees SET active = 0 WHERE person_name NOT IN ({placeholders})",
                names,
            ).rowcount
        for person in people:
            upsert_employee(
                conn,
                person["person_name"],
                person.get("position", ""),
                person.get("group_name", ""),
                person.get("employee_status", ""),
                person.get("department", ""),
                person.get("phone", ""),
                person.get("office_location", ""),
                person.get("hire_date", ""),
                person.get("resignation_date", ""),
                person.get("birth_date", ""),
                person.get("needs_daily_report", 1),
            )
        apply_employee_profiles(conn)
    return {"ok": True, "count": len(people), "deactivated": deactivated}


def add_missing_report_issues(conn, report_dates, anomalies, people=None):
    for report_date in sorted(date for date in report_dates if date):
        calendar = calendar_for_date(conn, report_date)
        if not int(calendar.get("is_workday", 0) or 0) or float(calendar.get("base_expected_hours") or 0) <= 0:
            continue
        employee_rows = conn.execute(
            """
            SELECT id, person_name, hire_date, resignation_date,
                   needs_daily_report, active, employee_status
            FROM employees
            ORDER BY person_name
            """,
        ).fetchall()
        expected_people = {
            row["person_name"]
            for row in employee_rows
            if row["person_name"] and employee_requires_daily_report_on_date(row, report_date)
        }
        employee_ids = {
            row["person_name"]: row["id"]
            for row in employee_rows
            if row["person_name"] and employee_requires_daily_report_on_date(row, report_date)
        }
        if people is not None:
            expected_people = expected_people & set(people)
        if not expected_people:
            continue
        actual_people = {
            row["person_name"]
            for row in conn.execute(
                """
                SELECT DISTINCT person_name
                FROM final_work_entries
                WHERE report_date = ? AND hours > 0
                """,
                (report_date,),
            ).fetchall()
            if row["person_name"]
        }
        no_report_required_people = set()
        for person in expected_people:
            employee_id = employee_ids.get(person)
            leave_rows = conn.execute(
                """
                SELECT exception_type, hours
                FROM leave_records
                WHERE COALESCE(is_active, 1) = 1
                  AND (employee_id = ? OR person_name = ?)
                  AND (work_date = ? OR report_date = ?)
                """,
                (employee_id, person, report_date, report_date),
            ).fetchall()
            leave_hours = 0.0
            exemption_hours = 0.0
            overtime_hours = 0.0
            for leave in leave_rows:
                kind = leave["exception_type"] or "full_day_leave"
                hours = float(leave["hours"] if leave["hours"] is not None else calendar["base_expected_hours"] or 0)
                if kind in {"full_day_leave", "partial_leave", "hourly_leave"}:
                    leave_hours += hours
                elif kind in {"compensatory_leave", "exempt"}:
                    exemption_hours += hours
                elif kind == "overtime":
                    overtime_hours += hours
            final_expected = max(round(float(calendar["base_expected_hours"] or 0) - leave_hours - exemption_hours + overtime_hours, 2), 0.0)
            if final_expected <= 0:
                no_report_required_people.add(person)
        for person in sorted(expected_people - actual_people - no_report_required_people):
            anomalies.append(
                {
                    "location": "日报填报",
                    "source_row": None,
                    "issue": "人员名单中存在，但当天未提交日报",
                    "target": f"{report_date} {person}",
                    "work_date": report_date,
                    "employee_name": person,
                }
            )


def attendance_for_date(conn, report_date):
    if not report_date:
        return {
            "expected_count": 0,
            "actual_count": 0,
            "leave_count": 0,
            "missing_count": 0,
            "pending_import_count": 0,
            "expected_people": [],
            "actual_people": [],
            "leave_people": [],
            "missing_people": [],
            "rows": [],
        }
    if conn.execute("SELECT COUNT(*) AS c FROM person_day_summary WHERE work_date = ?", (report_date,)).fetchone()["c"] == 0:
        rebuild_person_day_summary(conn, start_date=report_date, end_date=report_date)
    rows = rows_to_dicts(
        conn.execute(
            """
            SELECT pds.*, e.person_name, e.department, e.position, e.group_name
            FROM person_day_summary pds
            JOIN employees e ON e.id = pds.employee_id
            WHERE pds.work_date = ?
            ORDER BY e.person_name
            """,
            (report_date,),
        )
    )
    expected = [row["person_name"] for row in rows if float(row.get("final_expected_hours") or row.get("expected_hours") or 0) > 0]
    actual = [row["person_name"] for row in rows if float(row.get("allocated_hours") or 0) > 0 or row.get("has_report")]
    leave_people = [
        row
        for row in rows
        if float(row.get("leave_hours") or 0) > 0
        or row.get("report_status") in {"full_day_leave", "partial_leave", "hourly_leave", "compensatory_leave", "exempt"}
    ]
    missing = [row["person_name"] for row in rows if row.get("report_status") == "missing_report"]
    pending_import = [row["person_name"] for row in rows if row.get("report_status") == "pending_import"]
    return {
        "expected_count": len(expected),
        "actual_count": len(set(actual)),
        "leave_count": len(leave_people),
        "missing_count": len(missing),
        "pending_import_count": len(pending_import),
        "expected_people": expected,
        "actual_people": actual,
        "leave_people": leave_people,
        "missing_people": missing,
        "pending_import_people": pending_import,
        "rows": rows,
        "calendar": calendar_for_date(conn, report_date),
    }


def ensure_person_day_summary(conn, start_date, end_date, employee_ids=None):
    if not start_date or not end_date:
        return False
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    if employee_ids:
        ids = sorted({int(value) for value in employee_ids if value})
        if ids:
            placeholders = ",".join("?" for _ in ids)
            existing = conn.execute(
                f"""
                SELECT COUNT(*) AS c
                FROM person_day_summary
                WHERE employee_id IN ({placeholders})
                  AND work_date BETWEEN ? AND ?
                """,
                [*ids, start_date, end_date],
            ).fetchone()["c"]
        else:
            existing = 0
    else:
        existing = conn.execute(
            """
            SELECT COUNT(*) AS c
            FROM person_day_summary
            WHERE work_date BETWEEN ? AND ?
            """,
            (start_date, end_date),
        ).fetchone()["c"]
    if existing:
        return False
    rebuild_person_day_summary(conn, employee_ids=employee_ids, start_date=start_date, end_date=end_date)
    return True


def clear_missing_anomaly(conn, report_date, person_name):
    conn.execute(
        """
        DELETE FROM anomalies
        WHERE location = '日报填报'
          AND issue = '人员名单中存在，但当天未提交日报'
          AND target = ?
        """,
        (f"{report_date} {person_name}",),
    )


def clear_hours_shortage_anomaly(conn, report_date, person_name):
    total = conn.execute(
        """
        SELECT ROUND(COALESCE(SUM(hours), 0), 2) AS hours
        FROM final_work_entries
        WHERE report_date = ? AND person_name = ? AND hours > 0
        """,
        (report_date, person_name),
    ).fetchone()["hours"]
    if float(total or 0) < MAX_DAILY_HOURS:
        return
    conn.execute(
        """
        DELETE FROM anomalies
        WHERE location = '人员每日汇总'
          AND issue LIKE '当日工时少于 8 小时:%'
          AND target = ?
        """,
        (f"{report_date} {person_name}",),
    )


def manual_work_log(payload):
    report_date = str(payload.get("report_date") or "").strip()
    person_name = str(payload.get("person_name") or "").strip()
    project_name = str(payload.get("project_name") or "").strip()
    hours = float(payload.get("hours") or 0)
    note = str(payload.get("note") or "").strip()
    if not report_date or not person_name or not project_name or hours <= 0:
        raise ValueError("日期、人员、项目和工时必须填写，且工时大于 0")

    with connect() as conn:
        project_name = normalize_project_name(project_name, project_alias_lookup(conn))
        profile = employee_lookup(conn).get(person_name, {})
        hours = round(hours, 2)
        source_hash = hashlib.sha256(f"manual|{person_name}|{project_name}|{report_date}|{note}|{hours}".encode("utf-8")).hexdigest()
        batch_id = create_batch(conn, "手动补录", source_hash)
        content = note or "手动补录工时"
        upsert_employee(conn, person_name, profile.get("position", ""), profile.get("group_name", ""))
        clear_missing_anomaly(conn, report_date, person_name)
        if "、" not in project_name:
            upsert_project(conn, project_name, "")
        employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
        project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (project_name,)).fetchone()
        now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
        existing = conn.execute(
            """
            SELECT id FROM work_allocations
            WHERE raw_report_id IS NULL
              AND employee_id = ?
              AND project_id = ?
              AND work_date = ?
              AND allocation_method = 'manual'
              AND COALESCE(is_active, 1) = 1
            ORDER BY id DESC LIMIT 1
            """,
            (employee["id"], project["id"], report_date),
        ).fetchone()
        if existing:
            allocation_id = existing["id"]
            conn.execute("UPDATE work_allocations SET import_batch_id = ? WHERE id = ?", (batch_id, allocation_id))
            adjust_work_allocation(
                conn,
                allocation_id,
                hours,
                project_name,
                note or "手动补录/调整工时",
                "system",
                require_confirmation=False,
            )
            status = "updated"
        else:
            validate_day_hours(conn, employee["id"], report_date, hours)
            conn.execute(
                """
                INSERT INTO work_allocations (
                    import_batch_id, raw_report_id, employee_id, project_id, work_date, allocated_hours,
                    allocation_method, allocation_status, is_manual, confirmed_at,
                    work_content, remark, created_at, updated_at
                )
                VALUES (?, NULL, ?, ?, ?, ?, 'manual', 'confirmed', 1, ?, ?, ?, ?, ?)
                """,
                (batch_id, employee["id"], project["id"], report_date, hours, now, content, note, now, now),
            )
            allocation_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
            adjust_work_allocation(
                conn,
                allocation_id,
                hours,
                project_name,
                note or "手动补录/调整工时",
                "system",
                require_confirmation=False,
            )
            status = "inserted"
        clear_hours_shortage_anomaly(conn, report_date, person_name)
        rebuild_person_day_summary(conn, employee_ids=[employee["id"]], start_date=report_date, end_date=report_date)
        rebuild_semantic_analysis(conn)
        finish_batch(
            conn,
            batch_id,
            1,
            1 if status == "inserted" else 0,
            1 if status == "updated" else 0,
            0,
            0,
        )
        return {"ok": True, "batch_id": batch_id, "status": status, "project_name": project_name, "hours": hours, "capped": False}


def rebuild_semantic_analysis(conn):
    rows = rows_to_dicts(
        conn.execute(
            """
            SELECT id, content_hash, report_date, person_name, project_name, work_summary,
                   output_content, tomorrow_plan, raw_content
            FROM final_work_entries
            """
        )
    )
    for row in rows:
        existing = conn.execute(
            """
            SELECT analysis_source, analysis_content_hash
            FROM semantic_analysis
            WHERE entry_id = ?
            """,
            (row["id"],),
        ).fetchone()
        if (
            existing
            and existing["analysis_source"] == "ai"
            and existing["analysis_content_hash"] == row.get("content_hash", "")
        ):
            continue
        analysis = analyze_log(row)
        analysis["entry_id"] = row["id"]
        upsert_semantic_analysis(conn, analysis)
    conn.execute("DELETE FROM semantic_analysis WHERE entry_id NOT IN (SELECT id FROM final_work_entries)")


def rows_for_ai_analysis(date="", missing_only=True, limit=60):
    where = ["w.hours > 0", "w.project_name NOT LIKE '%、%'"]
    values = []
    if date:
        where.append("w.report_date = ?")
        values.append(date)
    if missing_only:
        where.append(
            """
            (
                s.entry_id IS NULL
                OR s.analysis_source != 'ai'
                OR COALESCE(s.analysis_content_hash, '') != w.content_hash
            )
            """
        )
    sql = f"""
        SELECT w.id, w.content_hash, w.report_date, w.person_name, w.position, w.group_name,
               w.project_name, w.hours, w.work_summary, w.output_content, w.tomorrow_plan,
               w.raw_content
        FROM final_work_entries w
        LEFT JOIN semantic_analysis s ON s.entry_id = w.id
        WHERE {" AND ".join(where)}
        ORDER BY w.report_date DESC, w.project_name, w.person_name
        LIMIT ?
    """
    with connect() as conn:
        return rows_to_dicts(conn.execute(sql, values + [limit]))


def analyze_rows_with_ai(date="", missing_only=True):
    config = load_ai_config()
    if not config.get("enabled"):
        raise ValueError("AI 未启用，请先在日报分析页保存 AI 设置")
    if not config.get("api_key"):
        raise ValueError("AI API Key 未配置")
    limit = int(config.get("max_rows") or 60)
    rows = rows_for_ai_analysis(date=date, missing_only=missing_only, limit=limit)
    processed = failed = 0
    errors = []
    for row in rows:
        try:
            analysis = analyze_daily_report_ai(row, config)
            if not analysis.get("management_summary"):
                fallback = analyze_log(row)
                analysis["management_summary"] = fallback.get("management_summary", "")
            with connect() as conn:
                upsert_semantic_analysis(conn, analysis)
            processed += 1
        except Exception as exc:
            failed += 1
            if len(errors) < 5:
                errors.append(f"{row.get('report_date')} {row.get('person_name')} {row.get('project_name')}: {exc}")
    return {
        "ok": failed == 0,
        "date": date,
        "processed": processed,
        "failed": failed,
        "remaining_hint": len(rows) == limit,
        "errors": errors,
    }


def manual_ai_package_text(date="", missing_only=True):
    config = load_ai_config()
    limit = int(config.get("max_rows") or 60)
    rows = rows_for_ai_analysis(date=date, missing_only=missing_only, limit=limit)
    compact_rows = [
        {
            "entry_id": row["id"],
            "date": row.get("report_date", ""),
            "person": row.get("person_name", ""),
            "position": row.get("position", ""),
            "group": row.get("group_name", ""),
            "project": row.get("project_name", ""),
            "hours": row.get("hours", ""),
            "work_summary": row.get("work_summary", ""),
            "output_content": row.get("output_content", ""),
            "tomorrow_plan": row.get("tomorrow_plan", ""),
            "raw_content": row.get("raw_content", ""),
        }
        for row in rows
    ]
    schema = {
        "entry_id": "必须原样返回",
        "module_name": "模块或业务域，没有则为空",
        "work_type": "开发/测试/现场实施/会议沟通/文档方案/上线支持/培训/其他",
        "status": "已完成/进行中/有阻塞/未明确",
        "progress": "明确百分比，例如 80%，没有则为空",
        "today_progress": "今日真实进展，不要只复述日报，要判断完成了什么、证据是什么",
        "open_items": ["未闭环事项；没有责任人、没有时间、没有证据的也要列出"],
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
        "你是 MOM/IOT 软件项目经理助手。\n"
        "请基于日报内容，使用“定位-目标-信息-关键点-执行-闭环”的方法分析。\n"
        "请输出：1. 今日真实进展；2. 未闭环事项；3. 上线风险，按 P0/P1/P2 分级；"
        "4. 每个风险影响的业务链路；5. 缺失信息；6. 明日优先处理的 3 件事；"
        "7. 需要项目经理协调的人和事。\n"
        "判断原则：影响工单、质量、接口、扫码/IOT、权限、报表、验收的，优先级提高；"
        "没有责任人、没有时间、没有证据的，不算闭环；不要只复述日报，要给出项目管理判断。\n"
        "请分析每条日报，输出一个 JSON 数组，不要输出 Markdown，不要解释。每个数组元素必须包含 entry_id。\n\n"
        f"返回字段模板：{json.dumps(schema, ensure_ascii=False, indent=2)}\n\n"
        f"待分析日报：{json.dumps(compact_rows, ensure_ascii=False, indent=2)}\n"
    )


def import_manual_ai_results(text):
    payload = extract_json(text)
    if isinstance(payload, dict):
        rows = payload.get("results") or payload.get("rows") or payload.get("data") or []
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = []
    if not rows:
        raise ValueError("没有识别到 AI 分析结果，请粘贴 JSON 数组或包含 results 的 JSON")

    imported = skipped = 0
    errors = []
    with connect() as conn:
        for item in rows:
            if not isinstance(item, dict):
                skipped += 1
                continue
            entry_id = int(item.get("entry_id") or item.get("id") or item.get("log_id") or 0)
            if not entry_id:
                skipped += 1
                continue
            row = conn.execute(
                """
                SELECT id, content_hash, report_date, person_name, project_name
                FROM final_work_entries
                WHERE id = ?
                """,
                (entry_id,),
            ).fetchone()
            if not row:
                skipped += 1
                if len(errors) < 5:
                    errors.append(f"entry_id {entry_id} 不存在")
                continue
            analysis = normalize_ai_result(dict(row), item, "manual-web-ai")
            analysis["entry_id"] = row["id"]
            upsert_semantic_analysis(conn, analysis)
            imported += 1
    return {"ok": True, "imported": imported, "skipped": skipped, "errors": errors}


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

DAILY_REVIEW_PDS_OFFSET = 100000000


def daily_review_pds_entry_id(pds_id):
    return -(DAILY_REVIEW_PDS_OFFSET + int(pds_id or 0))


def clamp_score(value):
    try:
        return max(0, min(100, int(float(value or 0))))
    except (TypeError, ValueError):
        return 0


def fallback_daily_review(row):
    text = "\n".join(
        str(row.get(key) or "").strip()
        for key in ["work_summary", "output_content", "tomorrow_plan", "raw_content"]
        if str(row.get(key) or "").strip()
    )
    compact = text.replace("\n", "")
    work_type = "其他"
    keyword_types = [
        ("问题排查修复", ["bug", "BUG", "缺陷", "修复", "报错", "异常", "排查", "问题", "故障", "卡住", "同步失败", "不一致"]),
        ("测试联调验证", ["联调", "测试", "验证", "用例", "冒烟", "验收", "模拟", "调试接口"]),
        ("功能开发", ["开发", "代码", "接口", "功能", "实现", "新增", "改造", "fix", "feat", "页面", "模块"]),
        ("数据报表处理", ["数据", "报表", "统计", "清单", "台账", "导出", "SQL", "脚本", "核对", "汇总"]),
        ("配置部署运维", ["上线", "部署", "发布", "生产", "配置", "权限", "环境", "服务器", "备份", "恢复"]),
        ("设备电气调试", ["PLC", "电气", "设备", "扫码", "传感器", "工位", "看板机", "IOT", "IoT", "调试"]),
        ("需求确认", ["需求", "调研", "沟通", "确认", "评审", "方案确认"]),
        ("文档会议支持", ["方案", "文档", "流程", "说明", "整理", "手册", "纪要", "会议", "计划", "排期", "协调", "推进", "支持", "答疑"]),
    ]
    for label, words in keyword_types:
        if any(word in text for word in words):
            work_type = label
            break

    problems = []
    score = 35
    if len(compact) >= 20:
        score += 20
    else:
        problems.append("内容过短")
    if any(word in text for word in ["完成", "提交", "输出", "上线", "修复", "联调", "测试", "文档", "接口"]):
        score += 20
    else:
        problems.append("缺少明确产出")
    if row.get("project_name"):
        score += 10
    else:
        problems.append("项目不明确")
    if any(word in text for word in ["明日", "计划", "下一步", "待", "继续"]):
        score += 10
    else:
        problems.append("缺少下一步")
    if any(word in text for word in ["问题", "风险", "异常", "阻塞", "无法"]):
        score += 5
    if len(compact) < 8:
        score = min(score, 45)
    score = clamp_score(score)
    if score < 45 or not compact:
        work_type = "无法判断"
    level = "高" if score >= 80 else ("中" if score >= 60 else "低")
    followup = "请补充具体产出、当前进展和下一步计划。" if problems else ""
    return {
        "entry_id": row["id"],
        "ai_work_type": work_type,
        "ai_score": score,
        "ai_level": level,
        "ai_problems": "打分理由：" + ("；".join(problems) if problems else "工作对象、动作和产出相对清楚"),
        "ai_followup_question": followup,
        "ai_summary": (f"处理“{row.get('project_name') or '未明确项目'}”相关工作，分类为{work_type}；原文信息有限，需结合具体模块和产出判断。" if compact else "日报内容为空，无法判断真实进展"),
        "ai_source": "rules",
        "analysis_model": "",
    }


def upsert_daily_review_ai(conn, row, result):
    conn.execute(
        """
        INSERT INTO daily_review_results (
            entry_id, report_date, person_name, project_name,
            ai_work_type, ai_score, ai_level, ai_problems, ai_followup_question,
            ai_summary, ai_source, analysis_model, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(entry_id) DO UPDATE SET
            report_date = excluded.report_date,
            person_name = excluded.person_name,
            project_name = excluded.project_name,
            ai_work_type = excluded.ai_work_type,
            ai_score = excluded.ai_score,
            ai_level = excluded.ai_level,
            ai_problems = excluded.ai_problems,
            ai_followup_question = excluded.ai_followup_question,
            ai_summary = excluded.ai_summary,
            ai_source = excluded.ai_source,
            analysis_model = excluded.analysis_model,
            updated_at = excluded.updated_at
        """,
        (
            row.get("id"),
            row.get("report_date", ""),
            row.get("person_name", ""),
            row.get("project_name", ""),
            result.get("ai_work_type", ""),
            clamp_score(result.get("ai_score")),
            result.get("ai_level", ""),
            result.get("ai_problems", ""),
            result.get("ai_followup_question", ""),
            result.get("ai_summary", ""),
            result.get("ai_source", ""),
            result.get("analysis_model", ""),
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )


def save_daily_review_manual(conn, item):
    entry_id = int(item.get("entry_id") or 0)
    if not entry_id:
        return 0
    abs_entry = abs(entry_id)
    if abs_entry > DAILY_REVIEW_PDS_OFFSET:
        summary_id = abs_entry - DAILY_REVIEW_PDS_OFFSET
        row = conn.execute(
            """
            SELECT -(100000000 + pds.id) AS id, pds.work_date AS report_date,
                   COALESCE(e.person_name, '') AS person_name,
                   COALESCE(
                       NULLIF((
                           SELECT GROUP_CONCAT(DISTINCT p.project_name)
                           FROM work_allocations wa
                           JOIN projects p ON p.id = wa.project_id
                           WHERE wa.employee_id = pds.employee_id
                             AND wa.work_date = pds.work_date
                             AND COALESCE(wa.is_active, 1) = 1
                       ), ''),
                       NULLIF((
                           SELECT GROUP_CONCAT(DISTINCT rr.original_project_name)
                           FROM raw_reports rr
                           WHERE rr.employee_id = pds.employee_id
                             AND rr.report_date = pds.work_date
                       ), ''),
                       ''
                   ) AS project_name
            FROM person_day_summary pds
            JOIN employees e ON e.id = pds.employee_id
            WHERE pds.id = ?
            """,
            (summary_id,),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT -rr.id AS id, rr.report_date,
                   COALESCE(e.person_name, rr.employee_name, '') AS person_name,
                   COALESCE(
                       NULLIF((
                           SELECT GROUP_CONCAT(DISTINCT p.project_name)
                           FROM work_allocations wa
                           JOIN projects p ON p.id = wa.project_id
                           WHERE wa.raw_report_id = rr.id
                             AND COALESCE(wa.is_active, 1) = 1
                       ), ''),
                       NULLIF(rr.original_project_name, ''),
                       ''
                   ) AS project_name
            FROM raw_reports rr
            LEFT JOIN employees e ON e.id = rr.employee_id
            WHERE rr.id = ABS(?)
            """,
            (entry_id,),
        ).fetchone()
    if not row:
        return 0
    manual_score_raw = item.get("manual_score")
    has_manual_score = str(manual_score_raw or "").strip() != ""
    manual_score = clamp_score(manual_score_raw)
    manual_work_type = str(item.get("manual_work_type") or "").strip()
    is_low_quality = 1 if item.get("is_low_quality") or (has_manual_score and manual_score < 60) or manual_work_type == "低质量日报" else 0
    needs_followup = 1 if item.get("needs_followup") else 0
    conn.execute(
        """
        INSERT INTO daily_review_results (
            entry_id, report_date, person_name, project_name,
            manual_work_type, manual_score, manual_comment,
            is_low_quality, needs_followup, review_status, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'reviewed', ?)
        ON CONFLICT(entry_id) DO UPDATE SET
            report_date = excluded.report_date,
            person_name = excluded.person_name,
            project_name = excluded.project_name,
            manual_work_type = excluded.manual_work_type,
            manual_score = excluded.manual_score,
            manual_comment = excluded.manual_comment,
            is_low_quality = excluded.is_low_quality,
            needs_followup = excluded.needs_followup,
            review_status = 'reviewed',
            updated_at = excluded.updated_at
        """,
        (
            row["id"],
            row["report_date"],
            row["person_name"],
            row["project_name"],
            manual_work_type,
            manual_score if has_manual_score else 0,
            str(item.get("manual_comment") or "").strip(),
            is_low_quality,
            needs_followup,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    return 1

def export_current_workbook():
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    output = EXPORT_DIR / "日报工时项目台账_当前.xlsx"
    with connect() as conn:
        sheets = {
            "工时明细": pd.read_sql_query(
                """
                SELECT report_date AS 日期, person_name AS 提交人, position AS 岗位, group_name AS 组别,
                       project_name AS 项目, start_time AS 开始时间, end_time AS 结束时间,
                       hours AS 工时, submit_time AS 提交时间, approval_status AS 审批状态,
                       raw_title AS 原始标题
                FROM final_work_entries
                WHERE hours > 0
                ORDER BY report_date DESC, person_name, project_name
                """,
                conn,
            ),
            "项目每日汇总": pd.read_sql_query(
                """
                WITH person_hours AS (
                    SELECT report_date, project_name, person_name, ROUND(SUM(hours), 2) AS person_hours
                    FROM final_work_entries
                    WHERE hours > 0 AND project_name NOT LIKE '%、%'
                    GROUP BY report_date, project_name, person_name
                )
                SELECT report_date AS 日期, project_name AS 项目,
                       COUNT(*) AS 投入人数, ROUND(SUM(person_hours), 2) AS 总工时,
                       GROUP_CONCAT(person_name || ' ' || person_hours || 'h', '；') AS 人员工时明细
                FROM person_hours
                GROUP BY report_date, project_name
                ORDER BY report_date DESC, 总工时 DESC
                """,
                conn,
            ),
            "项目总投入": pd.read_sql_query(
                """
                WITH person_hours AS (
                    SELECT project_name, person_name, ROUND(SUM(hours), 2) AS person_hours,
                           COUNT(DISTINCT report_date) AS day_count
                    FROM final_work_entries
                    WHERE hours > 0 AND project_name NOT LIKE '%、%'
                    GROUP BY project_name, person_name
                ),
                project_hours AS (
                    SELECT project_name, ROUND(SUM(person_hours), 2) AS total_hours,
                           COUNT(*) AS people_count
                    FROM person_hours
                    GROUP BY project_name
                ),
                project_dates AS (
                    SELECT project_name, MIN(report_date) AS start_date,
                           MAX(report_date) AS end_date, COUNT(DISTINCT report_date) AS active_days
                    FROM final_work_entries
                    WHERE hours > 0 AND project_name NOT LIKE '%、%'
                    GROUP BY project_name
                )
                SELECT ph.project_name AS 项目, ph.total_hours AS 总工时,
                       ph.people_count AS 投入人数, pd.active_days AS 投入天数,
                       pd.start_date AS 开始日期, pd.end_date AS 结束日期,
                       (
                           SELECT GROUP_CONCAT(person_name || ' ' || person_hours || 'h/' || day_count || '天', '；')
                           FROM (
                               SELECT person_name, person_hours, day_count
                               FROM person_hours p2
                               WHERE p2.project_name = ph.project_name
                               ORDER BY person_hours DESC
                           )
                       ) AS 人员投入明细
                FROM project_hours ph
                JOIN project_dates pd ON pd.project_name = ph.project_name
                ORDER BY ph.total_hours DESC, ph.project_name
                """,
                conn,
            ),
            "人员项目动态": pd.read_sql_query(
                """
                WITH daily AS (
                    SELECT person_name, position, group_name, project_name, report_date, ROUND(SUM(hours), 2) AS day_hours
                    FROM final_work_entries
                    WHERE hours > 0 AND project_name NOT LIKE '%、%'
                    GROUP BY person_name, position, group_name, project_name, report_date
                )
                SELECT person_name AS 提交人, position AS 岗位, group_name AS 组别, project_name AS 项目,
                       COUNT(*) AS 投入天数, ROUND(SUM(day_hours), 2) AS 总工时,
                       GROUP_CONCAT(report_date || ' ' || day_hours || 'h', '；') AS 日期工时明细
                FROM daily
                GROUP BY person_name, position, group_name, project_name
                ORDER BY 提交人, 总工时 DESC
                """,
                conn,
            ),
            "人员项目矩阵": pd.read_sql_query(
                """
                WITH daily AS (
                    SELECT person_name, position, group_name, project_name, report_date,
                           ROUND(SUM(hours), 2) AS day_hours
                    FROM final_work_entries
                    WHERE hours > 0 AND project_name NOT LIKE '%、%'
                    GROUP BY person_name, position, group_name, project_name, report_date
                )
                SELECT person_name AS 人员, position AS 岗位, group_name AS 组别,
                       project_name AS 项目, ROUND(SUM(day_hours), 2) AS 总工时,
                       COUNT(*) AS 投入天数,
                       GROUP_CONCAT(report_date || ' ' || day_hours || 'h', '；') AS 日期工时明细
                FROM daily
                GROUP BY person_name, position, group_name, project_name
                ORDER BY 人员, 总工时 DESC
                """,
                conn,
            ),
            "人员每日项目": pd.read_sql_query(
                """
                SELECT report_date AS 日期, person_name AS 提交人, position AS 岗位, group_name AS 组别,
                       project_name AS 项目, ROUND(SUM(hours), 2) AS 投入工时
                FROM final_work_entries
                WHERE hours > 0 AND project_name NOT LIKE '%、%'
                GROUP BY report_date, person_name, position, group_name, project_name
                ORDER BY report_date DESC, person_name, 投入工时 DESC
                """,
                conn,
            ),
            "待拆分": pd.read_sql_query(
                """
                SELECT id AS 记录ID, report_date AS 日期, person_name AS 提交人, position AS 岗位,
                       group_name AS 组别, project_name AS 组合项目, hours AS 原工时,
                       start_time AS 开始时间, end_time AS 结束时间
                FROM final_work_entries
                WHERE hours > 0 AND project_name LIKE '%、%'
                ORDER BY report_date DESC, person_name, project_name
                """,
                conn,
            ),
            "日报分析": pd.read_sql_query(
                """
                SELECT report_date AS 日期, project_name AS 项目, person_name AS 提交人,
                       work_type AS 工作类型, status AS 状态, progress AS 进度,
                       management_summary AS 今日真实进展, risk_text AS P级风险业务链路,
                       customer_action AS PM协调事项, next_action AS 明日优先3件事,
                       followup_questions AS 未闭环缺失信息, analysis_source AS 分析来源,
                       analysis_model AS AI模型
                FROM semantic_analysis
                ORDER BY report_date DESC, project_name, person_name
                """,
                conn,
            ),
            "人员档案": pd.read_sql_query(
                """
                SELECT person_name AS 姓名, employee_status AS 员工状态, department AS 部门,
                       position AS 职位, phone AS 手机号, office_location AS 办公地点,
                       hire_date AS 入职时间, resignation_date AS 离职日期,
                       needs_daily_report AS 是否需填日报,
                       active AS 是否启用
                FROM employees
                ORDER BY active DESC, department, person_name
                """,
                conn,
            ),
            "项目档案": pd.read_sql_query("SELECT project_name AS 项目, owner AS 负责人, status AS 状态 FROM projects ORDER BY project_name", conn),
            "项目别名": pd.read_sql_query("SELECT alias_name AS 原始名称, standard_name AS 标准项目名称, active AS 是否启用 FROM project_aliases ORDER BY standard_name, alias_name", conn),
            "请假不填报": pd.read_sql_query("SELECT report_date AS 日期, person_name AS 人员, reason AS 原因, updated_at AS 更新时间 FROM leave_records ORDER BY report_date DESC, person_name", conn),
            "导入批次": pd.read_sql_query("SELECT * FROM import_batches ORDER BY id DESC", conn),
            "异常记录": pd.read_sql_query("SELECT * FROM anomalies ORDER BY id DESC", conn),
        }
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        for sheet_name, df in sheets.items():
            df.to_excel(writer, sheet_name=sheet_name, index=False)
            ws = writer.book[sheet_name]
            ws.freeze_panes = "A2"
            for column_cells in ws.columns:
                max_len = max(len(str(cell.value or "")) for cell in column_cells[:200])
                ws.column_dimensions[column_cells[0].column_letter].width = min(max(max_len + 2, 10), 48)
    return output


def weekday_cn(value):
    names = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    return names[pd.to_datetime(value).weekday()]


def build_project_daily_matrix(conn, where_entries, entry_values, start="", end="", entry_table="standard_work_entries"):
    df = pd.read_sql_query(
        f"""
        SELECT report_date AS 日期, project_name AS 项目, person_name AS 员工,
               ROUND(SUM(hours), 2) AS 工时
        FROM {entry_table}
        {where_entries} AND project_name NOT LIKE '%、%'
        GROUP BY report_date, project_name, person_name
        ORDER BY 项目, 员工, 日期
        """,
        conn,
        params=entry_values,
    )
    if start and end:
        dates = [d.strftime("%Y-%m-%d") for d in pd.date_range(start=start, end=end)]
    else:
        dates = sorted(df["日期"].dropna().astype(str).unique().tolist()) if not df.empty else []
    header_1 = ["项目编号/名称", "员工", "工时记录"] + [""] * max(len(dates) - 1, 0) + ["合计"]
    header_2 = ["", ""] + [f"{pd.to_datetime(d).day}日" for d in dates] + [""]
    header_3 = ["", ""] + [weekday_cn(d) for d in dates] + [""]
    rows = [header_1, header_2, header_3]
    if df.empty:
        rows.append(["", ""] + [0 for _ in dates] + [0])
        return pd.DataFrame(rows)
    pivot = df.pivot_table(
        index=["项目", "员工"],
        columns="日期",
        values="工时",
        aggfunc="sum",
        fill_value=0,
    )
    for d in dates:
        if d not in pivot.columns:
            pivot[d] = 0
    pivot = pivot[dates]
    pivot = pivot.sort_index(level=[0, 1])
    for (project, employee), values in pivot.iterrows():
        hours = [round(float(values[d] or 0), 2) for d in dates]
        rows.append([project, employee] + hours + [round(sum(hours), 2)])
    return pd.DataFrame(rows)


def build_person_daily_matrix(conn, where_entries, entry_values, start="", end="", entry_table="standard_work_entries"):
    df = pd.read_sql_query(
        f"""
        SELECT report_date AS 日期, person_name AS 员工, project_name AS 项目,
               ROUND(SUM(hours), 2) AS 工时
        FROM {entry_table}
        {where_entries} AND project_name NOT LIKE '%、%'
        GROUP BY report_date, person_name, project_name
        ORDER BY 员工, 项目, 日期
        """,
        conn,
        params=entry_values,
    )
    if start and end:
        dates = [d.strftime("%Y-%m-%d") for d in pd.date_range(start=start, end=end)]
    else:
        dates = sorted(df["日期"].dropna().astype(str).unique().tolist()) if not df.empty else []
    rows = [
        ["员工", "项目编号/名称", "工时记录"] + [""] * max(len(dates) - 1, 0) + ["合计"],
        ["", ""] + [f"{pd.to_datetime(d).day}日" for d in dates] + [""],
        ["", ""] + [weekday_cn(d) for d in dates] + [""],
    ]
    if df.empty:
        rows.append(["", ""] + [0 for _ in dates] + [0])
        return pd.DataFrame(rows)
    pivot = df.pivot_table(
        index=["员工", "项目"],
        columns="日期",
        values="工时",
        aggfunc="sum",
        fill_value=0,
    )
    for d in dates:
        if d not in pivot.columns:
            pivot[d] = 0
    pivot = pivot[dates].sort_index(level=[0, 1])
    for (employee, project), values in pivot.iterrows():
        hours = [round(float(values[d] or 0), 2) for d in dates]
        rows.append([employee, project] + hours + [round(sum(hours), 2)])
    return pd.DataFrame(rows)


def export_filtered_workbook(query=""):
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    start, end = date_range_from_query(query)
    suffix = f"{start or 'all'}_{end or 'all'}".replace("-", "")
    output = EXPORT_DIR / f"日报处理台账_{suffix}.xlsx"
    where_entries, entry_values, _, _ = scoped_where_dates(query, "report_date")
    where_summary, summary_values, _, _ = scoped_where_dates(query, "pds.work_date")
    where_raw, raw_values, _, _ = scoped_where_dates(query, "report_date")
    now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        sheets = {
            "导出说明": pd.DataFrame(
                [
                    {"项目": "报表名称", "内容": "日报处理台账"},
                    {"项目": "日期范围", "内容": f"{start or '全部'} 至 {end or '全部'}"},
                    {"项目": "筛选条件", "内容": query or "无"},
                    {"项目": "导出时间", "内容": now},
                    {"项目": "数据口径", "内容": "真实工时以 work_allocations 有效分配为准；标准工时按最终应填工时根据真实项目工时比例分摊。"},
                ]
            ),
            "人员工时汇总": pd.read_sql_query(
                f"""
                WITH summary AS (
                    SELECT pds.employee_id,
                           COUNT(CASE WHEN pds.final_expected_hours > 0 THEN 1 END) AS 应填天数,
                           COUNT(CASE WHEN pds.has_report = 1 OR pds.allocated_hours > 0 THEN 1 END) AS 已填天数,
                           COUNT(CASE WHEN pds.report_status = 'missing_report' THEN 1 END) AS 未填天数,
                           ROUND(SUM(pds.final_expected_hours), 2) AS 应填工时,
                           ROUND(SUM(pds.allocated_hours), 2) AS 已分配工时,
                           COUNT(CASE WHEN pds.report_status NOT IN ('normal','exempt') THEN 1 END) AS 异常数量
                    FROM person_day_summary pds
                    {where_summary}
                    GROUP BY pds.employee_id
                ),
                actual AS (
                    SELECT person_name,
                           ROUND(SUM(hours), 2) AS 真实工时,
                           COUNT(DISTINCT project_name) AS 投入项目数
                    FROM final_work_entries
                    {where_entries} AND project_name NOT LIKE '%、%'
                    GROUP BY person_name
                ),
                standard AS (
                    SELECT person_name,
                           ROUND(SUM(hours), 2) AS 标准工时
                    FROM standard_work_entries
                    {where_entries} AND project_name NOT LIKE '%、%'
                    GROUP BY person_name
                ),
                person_project AS (
                    SELECT person_name, project_name, ROUND(SUM(hours), 2) AS hours
                    FROM final_work_entries
                    {where_entries} AND project_name NOT LIKE '%、%'
                    GROUP BY person_name, project_name
                ),
                project_share AS (
                    SELECT person_name,
                           GROUP_CONCAT(project_name || ' ' || ROUND(hours * 100.0 / NULLIF(person_total, 0), 1) || '%', '；') AS 各项目占比
                    FROM (
                        SELECT person_name, project_name, hours,
                               SUM(hours) OVER (PARTITION BY person_name) AS person_total
                        FROM person_project
                        ORDER BY person_name, hours DESC, project_name
                    )
                    GROUP BY person_name
                )
                SELECT e.person_name AS 人员, e.department AS 部门, e.position AS 岗位,
                       COALESCE(s.应填天数,0) AS 应填天数,
                       COALESCE(s.已填天数,0) AS 已填天数,
                       COALESCE(s.未填天数,0) AS 未填天数,
                       COALESCE(s.应填工时,0) AS 应填工时,
                       COALESCE(a.真实工时,0) AS 真实工时,
                       COALESCE(st.标准工时,0) AS 标准工时,
                       ROUND(COALESCE(a.真实工时,0) - COALESCE(st.标准工时,0), 2) AS 差异工时,
                       COALESCE(a.投入项目数,0) AS 投入项目数,
                       COALESCE(ps.各项目占比, '-') AS 各项目占比,
                       CASE WHEN COALESCE(s.应填工时,0)=0 THEN '无需填报'
                            ELSE ROUND(COALESCE(st.标准工时,0) * 100.0 / s.应填工时, 1) || '%' END AS 工时完整率,
                       COALESCE(s.异常数量,0) AS 异常数量
                FROM employees e
                LEFT JOIN summary s ON s.employee_id = e.id
                LEFT JOIN actual a ON a.person_name = e.person_name
                LEFT JOIN standard st ON st.person_name = e.person_name
                LEFT JOIN project_share ps ON ps.person_name = e.person_name
                WHERE e.active = 1
                ORDER BY 真实工时 DESC, 人员
                """,
                conn,
                params=summary_values + entry_values + entry_values + entry_values,
            ),
            "人员每日明细-真实工时": build_person_daily_matrix(
                conn, where_entries, entry_values, start, end, "final_work_entries"
            ),
            "人员每日明细-标准工时": build_person_daily_matrix(
                conn, where_entries, entry_values, start, end, "standard_work_entries"
            ),
            "项目工时汇总": pd.read_sql_query(
                f"""
                WITH actual AS (
                    SELECT project_name,
                           ROUND(SUM(hours), 2) AS 真实工时,
                           COUNT(DISTINCT person_name) AS 投入人数,
                           COUNT(DISTINCT report_date) AS 投入天数,
                           ROUND(SUM(CASE WHEN calendar_type IN ('weekend','company_rest_day','statutory_holiday') THEN hours ELSE 0 END),2) AS 非工作日工时,
                           ROUND(SUM(CASE WHEN is_manual=1 THEN hours ELSE 0 END),2) AS 人工补录工时,
                           MAX(report_date) AS 最近投入日期
                    FROM final_work_entries
                    {where_entries} AND project_name NOT LIKE '%、%'
                    GROUP BY project_name
                ),
                standard AS (
                    SELECT project_name,
                           ROUND(SUM(hours), 2) AS 标准工时
                    FROM standard_work_entries
                    {where_entries} AND project_name NOT LIKE '%、%'
                    GROUP BY project_name
                ),
                total AS (
                    SELECT ROUND(SUM(hours), 2) AS 总真实工时
                    FROM final_work_entries
                    {where_entries} AND project_name NOT LIKE '%、%'
                ),
                person_project AS (
                    SELECT project_name, person_name, ROUND(SUM(hours), 2) AS hours
                    FROM final_work_entries
                    {where_entries} AND project_name NOT LIKE '%、%'
                    GROUP BY project_name, person_name
                ),
                person_share AS (
                    SELECT project_name,
                           GROUP_CONCAT(person_name || ' ' || ROUND(hours * 100.0 / NULLIF(project_total, 0), 1) || '%', '；') AS 各人员占比
                    FROM (
                        SELECT project_name, person_name, hours,
                               SUM(hours) OVER (PARTITION BY project_name) AS project_total
                        FROM person_project
                        ORDER BY project_name, hours DESC, person_name
                    )
                    GROUP BY project_name
                ),
                project_keys AS (
                    SELECT project_name FROM actual
                    UNION
                    SELECT project_name FROM standard
                )
                SELECT k.project_name AS 项目,
                       COALESCE(a.真实工时,0) AS 真实工时,
                       COALESCE(st.标准工时,0) AS 标准工时,
                       ROUND(COALESCE(a.真实工时,0) - COALESCE(st.标准工时,0), 2) AS 差异工时,
                       COALESCE(a.投入人数,0) AS 投入人数,
                       ROUND(COALESCE(a.真实工时,0) / 8.0, 2) AS 人天,
                       CASE WHEN COALESCE(t.总真实工时,0)=0 THEN '0.0%'
                            ELSE ROUND(COALESCE(a.真实工时,0) * 100.0 / t.总真实工时, 1) || '%' END AS 占总工时比例,
                       COALESCE(ps.各人员占比, '-') AS 各人员占比,
                       COALESCE(a.非工作日工时,0) AS 非工作日工时,
                       COALESCE(a.人工补录工时,0) AS 人工补录工时,
                       COALESCE(a.最近投入日期,'') AS 最近投入日期
                FROM project_keys k
                LEFT JOIN actual a ON a.project_name = k.project_name
                LEFT JOIN standard st ON st.project_name = k.project_name
                LEFT JOIN person_share ps ON ps.project_name = k.project_name
                CROSS JOIN total t
                ORDER BY 真实工时 DESC, 项目
                """,
                conn,
                params=entry_values + entry_values + entry_values + entry_values,
            ),
            "项目人员明细": pd.read_sql_query(
                f"""
                SELECT project_name AS 项目, person_name AS 人员,
                       ROUND(SUM(hours),2) AS 工时, COUNT(DISTINCT report_date) AS 天数
                FROM final_work_entries
                {where_entries} AND project_name NOT LIKE '%、%'
                GROUP BY project_name, person_name
                ORDER BY 项目, 工时 DESC
                """,
                conn,
                params=entry_values,
            ),
            "项目每日明细-真实工时": build_project_daily_matrix(
                conn, where_entries, entry_values, start, end, "final_work_entries"
            ),
            "项目每日明细-标准工时": build_project_daily_matrix(
                conn, where_entries, entry_values, start, end, "standard_work_entries"
            ),
            "标准工时项目汇总": pd.read_sql_query(
                f"""
                SELECT project_name AS 项目, ROUND(SUM(hours),2) AS 标准工时,
                       ROUND(SUM(actual_hours),2) AS 真实工时,
                       COUNT(DISTINCT person_name) AS 投入人数,
                       COUNT(DISTINCT report_date) AS 投入天数,
                       MAX(report_date) AS 最近投入日期
                FROM standard_work_entries
                {where_entries} AND project_name NOT LIKE '%、%'
                GROUP BY project_name
                ORDER BY 标准工时 DESC
                """,
                conn,
                params=entry_values,
            ),
            "标准工时明细": pd.read_sql_query(
                f"""
                SELECT report_date AS 日期, person_name AS 人员, project_name AS 项目,
                       ROUND(actual_hours,2) AS 真实工时,
                       ROUND(actual_ratio * 100,1) || '%' AS 真实占比,
                       ROUND(expected_hours,2) AS 当日应填工时,
                       ROUND(hours,2) AS 标准工时,
                       work_summary AS 日报内容
                FROM standard_work_entries
                {where_entries} AND project_name NOT LIKE '%、%'
                ORDER BY 日期, 人员, 标准工时 DESC
                """,
                conn,
                params=entry_values,
            ),
            "原始日报": pd.read_sql_query(
                f"""
                SELECT report_date AS 日期, employee_name AS 人员, original_project_name AS 原始项目,
                       original_time_range AS 原始时间段, original_content AS 日报内容,
                       source_file_name AS 来源文件, source_row_number AS Excel行号
                FROM raw_reports
                {where_raw}
                ORDER BY report_date, employee_name, source_row_number
                """,
                conn,
                params=raw_values,
            ),
            "未填日报": pd.read_sql_query(
                f"""
                SELECT e.person_name AS 人员, e.department AS 部门, pds.work_date AS 日期,
                       pds.final_expected_hours AS 应填工时,
                       CASE
                           WHEN pds.report_status = 'missing_report' THEN '应填未填日报'
                           WHEN pds.report_status = 'pending_import' THEN '日报尚未导入'
                           ELSE pds.report_status
                       END AS 状态,
                       e.resignation_date AS 离职日期
                FROM person_day_summary pds
                JOIN employees e ON e.id = pds.employee_id
                {where_summary}
                  AND (
                      pds.report_status = 'missing_report'
                      OR (
                          pds.report_status = 'pending_import'
                          AND COALESCE(e.resignation_date, '') != ''
                          AND pds.work_date <= e.resignation_date
                      )
                  )
                ORDER BY pds.work_date, e.person_name
                """,
                conn,
                params=summary_values,
            ),
            "请假调休记录": pd.read_sql_query(
                """
                SELECT report_date AS 日期, person_name AS 人员, exception_type AS 类型,
                       hours AS 减免工时, reason AS 原因, remark AS 备注, updated_at AS 更新时间
                FROM leave_records
                WHERE COALESCE(is_active,1)=1
                ORDER BY report_date, person_name
                """,
                conn,
            ),
            "异常记录": pd.read_sql_query("SELECT * FROM anomalies ORDER BY id DESC", conn),
            "调整历史": pd.read_sql_query("SELECT * FROM adjustment_history ORDER BY id DESC", conn),
        }
    from openpyxl.styles import Alignment, Font, PatternFill

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        for sheet_name, df in sheets.items():
            matrix_sheet = sheet_name in {
                "项目每日明细-真实工时",
                "项目每日明细-标准工时",
                "人员每日明细-真实工时",
                "人员每日明细-标准工时",
            }
            if matrix_sheet:
                df.to_excel(writer, sheet_name=sheet_name[:31], index=False, header=False)
            else:
                df.to_excel(writer, sheet_name=sheet_name[:31], index=False)
            ws = writer.book[sheet_name[:31]]
            ws.freeze_panes = "C4" if matrix_sheet else "A2"
            if matrix_sheet:
                max_col = ws.max_column
                if max_col > 3:
                    ws.merge_cells(start_row=1, start_column=3, end_row=1, end_column=max_col - 1)
                header_fill = PatternFill("solid", fgColor="EAF2FF")
                for row in ws.iter_rows(min_row=1, max_row=3):
                    for cell in row:
                        cell.fill = header_fill
                        cell.font = Font(bold=True)
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                ws.column_dimensions["A"].width = 34
                ws.column_dimensions["B"].width = 14
                for col_idx in range(3, max_col):
                    ws.column_dimensions[ws.cell(row=2, column=col_idx).column_letter].width = 10
                ws.column_dimensions[ws.cell(row=1, column=max_col).column_letter].width = 12
                for row in ws.iter_rows(min_row=4, min_col=3, max_col=max_col):
                    for cell in row:
                        cell.number_format = "General"
                        cell.alignment = Alignment(horizontal="center", vertical="center")
            for column_cells in ws.columns:
                max_len = max(len(str(cell.value or "")) for cell in column_cells[:200])
                if not matrix_sheet:
                    ws.column_dimensions[column_cells[0].column_letter].width = min(max(max_len + 2, 10), 52)
    return output


class Handler(BaseHTTPRequestHandler):
    server_version = "DailyReportSystem/0.1"

    def send_payload(self, status, content_type, body, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        security_headers = {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        }
        security_headers.update(headers or {})
        for key, value in security_headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, payload, status=200, headers=None):
        self.send_payload(*json_bytes(payload, status=status), headers=headers)

    def send_redirect(self, location, headers=None):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        security_headers = {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        }
        security_headers.update(headers or {})
        for key, value in security_headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def is_authenticated(self):
        if not AUTH_ENABLED:
            return True
        token = parse_cookie_header(self.headers.get("Cookie", "")).get(AUTH_COOKIE_NAME)
        if not token:
            return False
        session = AUTH_SESSIONS.get(token)
        if not session:
            return False
        if session.get("expires_at", 0) < time.time():
            AUTH_SESSIONS.pop(token, None)
            return False
        session["expires_at"] = time.time() + AUTH_TTL_SECONDS
        return True

    def current_session(self):
        if not AUTH_ENABLED:
            return {"username": "local", "role": "admin"}
        token = parse_cookie_header(self.headers.get("Cookie", "")).get(AUTH_COOKIE_NAME)
        if not token:
            return None
        session = AUTH_SESSIONS.get(token)
        if not session:
            return None
        if session.get("expires_at", 0) < time.time():
            AUTH_SESSIONS.pop(token, None)
            return None
        session["expires_at"] = time.time() + AUTH_TTL_SECONDS
        return session

    def current_role(self):
        session = self.current_session()
        return (session or {}).get("role") or "viewer"

    def is_readonly(self):
        return self.current_role() != "admin"

    def ensure_can_write(self):
        if not AUTH_ENABLED:
            return True
        if self.is_readonly():
            self.send_json({"ok": False, "error": "当前账号只有查看权限"}, status=403)
            return False
        return True

    def ensure_authenticated(self, parsed):
        if not AUTH_ENABLED:
            return True
        if parsed.path in {"/login", "/api/login", "/api/session"}:
            return True
        if self.is_authenticated():
            return True
        if parsed.path.startswith("/api/"):
            self.send_json({"ok": False, "error": "未登录或登录已过期"}, status=401)
        else:
            self.send_redirect("/login")
        return False

    def send_login_page(self, error="", status=200):
        body = login_page_html(error).encode("utf-8")
        self.send_payload(status, "text/html; charset=utf-8", body)

    def send_change_password_page(self, error="", status=200):
        body = change_password_page_html(error).encode("utf-8")
        self.send_payload(status, "text/html; charset=utf-8", body)

    def ensure_password_changed(self, parsed):
        if not AUTH_ENABLED:
            return True
        session = self.current_session()
        if not session or not session.get("must_change_password"):
            return True
        if parsed.path in {"/change-password", "/api/change-password", "/api/logout", "/api/session"}:
            return True
        if parsed.path.startswith("/api/"):
            self.send_json(
                {"ok": False, "error": "首次登录必须先修改密码", "must_change_password": True},
                status=403,
            )
        else:
            self.send_redirect("/change-password")
        return False

    def api_login(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        content_type = self.headers.get("Content-Type", "")
        if "application/json" in content_type:
            payload = json.loads(raw.decode("utf-8") or "{}")
        else:
            fields = parse_qs(raw.decode("utf-8"))
            payload = {key: values[0] if values else "" for key, values in fields.items()}
        username = str(payload.get("username") or "")
        password = str(payload.get("password") or "")
        account = authenticate_account(username, password)
        if not account:
            if "application/json" in content_type:
                return self.send_json({"ok": False, "error": "账号或密码不正确"}, status=401)
            return self.send_login_page("账号或密码不正确", status=401)
        token = secrets.token_urlsafe(32)
        AUTH_SESSIONS[token] = {
            "username": account["username"],
            "role": account["role"],
            "must_change_password": account["must_change_password"],
            "expires_at": time.time() + AUTH_TTL_SECONDS,
        }
        headers = {"Set-Cookie": auth_cookie(token)}
        if "application/json" in content_type:
            return self.send_json(
                {
                    "ok": True,
                    "username": account["username"],
                    "role": account["role"],
                    "must_change_password": account["must_change_password"],
                },
                headers=headers,
            )
        return self.send_redirect("/change-password" if account["must_change_password"] else "/", headers=headers)

    def api_change_password(self):
        session = self.current_session()
        if not session:
            return self.send_json({"ok": False, "error": "未登录或登录已过期"}, status=401)
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        content_type = self.headers.get("Content-Type", "")
        if "application/json" in content_type:
            payload = json.loads(raw.decode("utf-8") or "{}")
        else:
            fields = parse_qs(raw.decode("utf-8"))
            payload = {key: values[0] if values else "" for key, values in fields.items()}
        new_password = str(payload.get("new_password") or "")
        confirm_password = str(payload.get("confirm_password") or "")
        if len(new_password) < 8:
            error = "新密码至少需要 8 位"
        elif new_password != confirm_password:
            error = "两次输入的新密码不一致"
        else:
            error = ""
        if error:
            if "application/json" in content_type:
                return self.send_json({"ok": False, "error": error}, status=400)
            return self.send_change_password_page(error, status=400)
        if not change_auth_password(session["username"], new_password):
            return self.send_json({"ok": False, "error": "账号不存在或已停用"}, status=400)
        session["must_change_password"] = False
        if "application/json" in content_type:
            return self.send_json({"ok": True, "must_change_password": False})
        return self.send_redirect("/")

    def api_logout(self):
        token = parse_cookie_header(self.headers.get("Cookie", "")).get(AUTH_COOKIE_NAME)
        if token:
            AUTH_SESSIONS.pop(token, None)
        return self.send_json({"ok": True}, headers={"Set-Cookie": clear_auth_cookie()})

    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            if parsed.path == "/login":
                if self.is_authenticated():
                    session = self.current_session()
                    return self.send_redirect("/change-password" if session and session.get("must_change_password") else "/")
                return self.send_login_page()
            if parsed.path == "/api/session":
                session = self.current_session()
                return self.send_json(
                    {
                        "ok": True,
                        "authenticated": bool(session),
                        "username": (session or {}).get("username", ""),
                        "role": (session or {}).get("role", "viewer"),
                        "readonly": bool(session and (session or {}).get("role") != "admin"),
                        "must_change_password": bool((session or {}).get("must_change_password")),
                    }
                )
            if not self.ensure_authenticated(parsed):
                return
            if not self.ensure_password_changed(parsed):
                return
            if parsed.path == "/change-password":
                session = self.current_session()
                if not session or not session.get("must_change_password"):
                    return self.send_redirect("/")
                return self.send_change_password_page()
            if parsed.path == "/":
                return self.serve_static("index.html")
            if parsed.path.startswith("/static/"):
                return self.serve_static(parsed.path.replace("/static/", "", 1))
            if parsed.path == "/api/summary":
                return self.api_summary()
            if parsed.path == "/api/latest":
                return self.api_latest(parsed.query)
            if parsed.path == "/api/attendance":
                return self.api_attendance(parsed.query)
            if parsed.path == "/api/daily-status":
                return self.api_daily_status(parsed.query)
            if parsed.path == "/api/daily-person-detail":
                return self.api_daily_person_detail(parsed.query)
            if parsed.path == "/api/dashboard/person-summary":
                return self.api_person_summary_dashboard(parsed.query)
            if parsed.path == "/api/dashboard/project-summary":
                return self.api_project_summary_dashboard(parsed.query)
            if parsed.path == "/api/work-logs":
                return self.api_work_entries(parsed.query)
            if parsed.path == "/api/project-daily":
                return self.api_project_daily(parsed.query)
            if parsed.path == "/api/project-total":
                return self.api_project_total(parsed.query)
            if parsed.path == "/api/project-total-detail":
                return self.api_project_total_detail(parsed.query)
            if parsed.path == "/api/person-daily":
                return self.api_person_daily(parsed.query)
            if parsed.path == "/api/person-projects":
                return self.api_person_projects(parsed.query)
            if parsed.path == "/api/person-project-matrix":
                return self.api_person_project_matrix(parsed.query)
            if parsed.path == "/api/person-project-detail":
                return self.api_person_project_detail(parsed.query)
            if parsed.path == "/api/project-progress":
                return self.api_project_progress(parsed.query)
            if parsed.path == "/api/daily-analysis":
                return self.api_daily_analysis(parsed.query)
            if parsed.path == "/api/daily-review/items":
                return self.api_daily_review_items(parsed.query)
            if parsed.path == "/api/risks":
                return self.api_risks(parsed.query)
            if parsed.path == "/api/ai/config":
                return self.send_json({"ok": True, "config": public_ai_config()})
            if parsed.path == "/api/ai/manual-package":
                return self.api_ai_manual_package(parsed.query)
            if parsed.path == "/api/employees":
                return self.api_employees(parsed.query)
            if parsed.path == "/api/projects":
                return self.api_rows("SELECT * FROM projects ORDER BY project_name")
            if parsed.path == "/api/project-options":
                return self.api_rows(
                    "SELECT DISTINCT project_name FROM projects WHERE project_name NOT LIKE '%、%' ORDER BY project_name"
                )
            if parsed.path == "/api/project-aliases":
                return self.api_rows("SELECT * FROM project_aliases ORDER BY standard_name, alias_name")
            if parsed.path == "/api/performance-fixed-projects":
                return self.api_performance_fixed_projects(parsed.query)
            if parsed.path == "/api/batches":
                return self.api_rows("SELECT * FROM import_batches ORDER BY id DESC")
            if parsed.path == "/api/anomalies":
                return self.api_rows("SELECT * FROM anomalies ORDER BY id DESC LIMIT 500")
            if parsed.path == "/api/work-calendar":
                return self.api_work_calendar(parsed.query)
            if parsed.path == "/api/attendance-exceptions":
                return self.api_attendance_exceptions(parsed.query)
            if parsed.path == "/api/attendance-list":
                return self.api_attendance_list(parsed.query)
            if parsed.path == "/api/data-quality":
                return self.api_data_quality()
            if parsed.path == "/api/split-items":
                return self.api_split_items(parsed.query)
            if parsed.path == "/api/export-performance-score":
                return self.api_export_performance_score(parsed.query)
            if parsed.path == "/api/export":
                return self.api_export(parsed.query)
            self.send_error(404)
        except Exception as exc:
            self.send_json({"ok": False, "error": str(exc)}, status=500)

    def do_POST(self):
        try:
            parsed = urlparse(self.path)
            if parsed.path == "/api/login":
                return self.api_login()
            if not self.ensure_authenticated(parsed):
                return
            if parsed.path == "/api/change-password":
                return self.api_change_password()
            if not self.ensure_password_changed(parsed):
                return
            if parsed.path == "/api/logout":
                return self.api_logout()
            if not self.ensure_can_write():
                return
            if parsed.path == "/api/import-report-preview":
                path, filename = save_upload(self)
                result = build_import_precheck(path, filename)
                return self.send_json(result)
            if parsed.path == "/api/import-report-confirm":
                payload = self.read_json()
                result = confirm_import_precheck(
                    str(payload.get("preview_token") or ""),
                    str(payload.get("mode") or "incremental"),
                    str(payload.get("adjustment_policy") or "invalidate"),
                )
                return self.send_json(result)
            if parsed.path == "/api/import-report-cancel":
                payload = self.read_json()
                token = str(payload.get("preview_token") or "")
                session = IMPORT_PREVIEW_SESSIONS.pop(token, None)
                if session:
                    path = Path(session.get("path", ""))
                    if path.exists():
                        try:
                            path.unlink()
                        except OSError:
                            pass
                result = {"ok": True, "cancelled": bool(session)}
                return self.send_json(result)
            if parsed.path == "/api/import-report":
                path, filename = save_upload(self)
                fields = getattr(self, "form_fields", {})
                mode = fields.get("mode") or "incremental"
                confirm_overwrite = fields.get("confirm_overwrite") in {"1", "true", "yes", "on"}
                adjustment_policy = fields.get("adjustment_policy") or "invalidate"
                result = import_report_file(path, filename, mode, confirm_overwrite, adjustment_policy)
                return self.send_json(result)
            if parsed.path == "/api/import-people":
                path, _ = save_upload(self)
                result = import_people_file(path)
                return self.send_json(result)
            if parsed.path == "/api/employees":
                return self.api_save_employees()
            if parsed.path == "/api/split-log":
                return self.api_split_log()
            if parsed.path == "/api/confirm-allocation":
                return self.api_confirm_allocation()
            if parsed.path == "/api/project-aliases":
                return self.api_save_project_aliases()
            if parsed.path == "/api/performance-fixed-projects":
                return self.api_save_performance_fixed_projects()
            if parsed.path == "/api/manual-log":
                result = manual_work_log(self.read_json())
                return self.send_json(result)
            if parsed.path == "/api/special-situation":
                return self.api_special_situation()
            if parsed.path == "/api/allocation":
                return self.api_create_allocation()
            if parsed.path == "/api/adjust-allocation":
                return self.api_adjust_allocation()
            if parsed.path == "/api/resolve-project":
                return self.api_resolve_project()
            if parsed.path == "/api/resolve-time":
                return self.api_resolve_time()
            if parsed.path == "/api/confirm-day":
                return self.api_confirm_day()
            if parsed.path == "/api/confirm-batch":
                return self.api_confirm_batch()
            if parsed.path == "/api/leave":
                return self.api_save_leave()
            if parsed.path == "/api/work-calendar":
                return self.api_save_work_calendar()
            if parsed.path == "/api/data-quality-repair":
                return self.api_data_quality_repair()
            if parsed.path == "/api/ai/config":
                return self.send_json({"ok": True, "config": save_ai_config(self.read_json())})
            if parsed.path == "/api/ai/analyze-date":
                return self.api_ai_analyze_date()
            if parsed.path == "/api/ai/analyze-missing":
                return self.api_ai_analyze_missing()
            if parsed.path == "/api/ai/manual-import":
                return self.api_ai_manual_import()
            if parsed.path == "/api/daily-review/ai-suggest":
                return self.api_daily_review_ai_suggest()
            if parsed.path == "/api/daily-review/save":
                return self.api_daily_review_save()
            self.send_error(404)
        except ValueError as exc:
            self.send_payload(*bad_request(str(exc)))
        except Exception as exc:
            self.send_json({"ok": False, "error": str(exc)}, status=500)

    def do_DELETE(self):
        try:
            parsed = urlparse(self.path)
            if not self.ensure_authenticated(parsed):
                return
            if not self.ensure_can_write():
                return
            if parsed.path == "/api/leave":
                return self.api_delete_leave(parsed.query)
            if parsed.path == "/api/allocation":
                return self.api_delete_allocation(parsed.query)
            if parsed.path == "/api/employees":
                return self.api_delete_employee(parsed.query)
            if parsed.path == "/api/project-aliases":
                return self.api_delete_project_alias(parsed.query)
            if parsed.path.startswith("/api/batches/"):
                batch_id = int(parsed.path.rsplit("/", 1)[-1])
                with connect() as conn:
                    result = delete_import_batch(conn, batch_id)
                    normalize_existing_project_names(conn)
                if not result:
                    return self.send_json({"ok": False, "error": "导入批次不存在"}, status=404)
                return self.send_json({"ok": True, **result})
            self.send_error(404)
        except Exception as exc:
            self.send_json({"ok": False, "error": str(exc)}, status=500)

    def serve_static(self, name):
        static_root = STATIC_DIR.resolve()
        target = (static_root / name).resolve()
        try:
            target.relative_to(static_root)
        except ValueError:
            self.send_error(404)
            return
        if not target.exists() or target.is_dir():
            self.send_error(404)
            return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        body = target.read_bytes()
        self.send_payload(200, content_type, body)

    def api_rows(self, sql, values=()):
        with connect() as conn:
            rows = rows_to_dicts(conn.execute(sql, values))
        self.send_json({"ok": True, "rows": rows})

    def api_summary(self):
        with connect() as conn:
            total = conn.execute("SELECT COUNT(*) AS c, ROUND(COALESCE(SUM(hours), 0), 2) AS h FROM final_work_entries").fetchone()
            people = conn.execute("SELECT COUNT(*) AS c FROM employees WHERE active = 1").fetchone()["c"]
            projects = conn.execute(
                "SELECT COUNT(DISTINCT project_name) AS c FROM final_work_entries WHERE hours > 0 AND project_name NOT LIKE '%、%'"
            ).fetchone()["c"]
            batches = conn.execute("SELECT COUNT(*) AS c FROM import_batches").fetchone()["c"]
            anomalies = conn.execute("SELECT COUNT(*) AS c FROM anomalies").fetchone()["c"]
            date_range = conn.execute("SELECT MIN(report_date) AS start, MAX(report_date) AS end FROM final_work_entries").fetchone()
            latest_date = latest_report_date(conn)
            latest = conn.execute(
                """
                SELECT COUNT(DISTINCT person_name) AS people, COUNT(DISTINCT project_name) AS projects,
                       ROUND(COALESCE(SUM(hours), 0), 2) AS hours
                FROM final_work_entries
                WHERE report_date = ? AND hours > 0 AND project_name NOT LIKE '%、%'
                """,
                (latest_date,),
            ).fetchone()
            split_count = conn.execute(
                "SELECT COUNT(*) AS c FROM final_work_entries WHERE hours > 0 AND project_name LIKE '%、%'"
            ).fetchone()["c"]
            top_projects = rows_to_dicts(
                conn.execute(
                    """
                    SELECT project_name, ROUND(SUM(hours), 2) AS hours
                    FROM final_work_entries
                    WHERE hours > 0 AND project_name NOT LIKE '%、%'
                    GROUP BY project_name
                    ORDER BY hours DESC
                    LIMIT 8
                    """
                )
            )
            recent_batches = rows_to_dicts(conn.execute("SELECT * FROM import_batches ORDER BY id DESC LIMIT 5"))
        self.send_json(
            {
                "ok": True,
                "summary": {
                    "logs": total["c"],
                    "hours": total["h"],
                    "people": people,
                    "projects": projects,
                    "batches": batches,
                    "anomalies": anomalies,
                    "start": date_range["start"],
                    "end": date_range["end"],
                    "latest_date": latest_date,
                    "latest_people": latest["people"],
                    "latest_projects": latest["projects"],
                    "latest_hours": latest["hours"],
                    "split_count": split_count,
                    "top_projects": top_projects,
                    "recent_batches": recent_batches,
                },
            }
        )

    def api_latest(self, query):
        with connect() as conn:
            report_date = date_from_query(conn, query)
            people_rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT report_date, person_name, position, group_name, project_name,
                           ROUND(SUM(hours), 2) AS total_hours,
                           CASE WHEN project_name LIKE '%、%' THEN '待拆分' ELSE '正常' END AS status
                    FROM final_work_entries
                    WHERE report_date = ? AND hours > 0
                    GROUP BY report_date, person_name, position, group_name, project_name
                    ORDER BY person_name, total_hours DESC
                    """,
                    (report_date,),
                )
            )
            project_rows = rows_to_dicts(
                conn.execute(
                    """
                    WITH person_hours AS (
                        SELECT project_name, person_name, ROUND(SUM(hours), 2) AS person_hours
                        FROM final_work_entries
                        WHERE report_date = ? AND hours > 0 AND project_name NOT LIKE '%、%'
                        GROUP BY project_name, person_name
                    )
                    SELECT project_name, COUNT(*) AS people_count, ROUND(SUM(person_hours), 2) AS total_hours,
                           GROUP_CONCAT(person_name || ' ' || person_hours || 'h', '；') AS people_hours
                    FROM person_hours
                    GROUP BY project_name
                    ORDER BY total_hours DESC
                    """,
                    (report_date,),
                )
            )
            split_rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT id, report_date, person_name, position, group_name, project_name,
                           start_time, end_time, hours
                    FROM final_work_entries
                    WHERE report_date = ? AND hours > 0 AND project_name LIKE '%、%'
                    ORDER BY person_name, project_name
                    """,
                    (report_date,),
                )
            )
            kpi = conn.execute(
                """
                SELECT COUNT(DISTINCT person_name) AS people,
                       COUNT(DISTINCT CASE WHEN project_name NOT LIKE '%、%' THEN project_name END) AS projects,
                       ROUND(COALESCE(SUM(hours), 0), 2) AS hours
                FROM final_work_entries
                WHERE report_date = ? AND hours > 0
                """,
                (report_date,),
            ).fetchone()
            attendance = attendance_for_date(conn, report_date)
        self.send_json(
            {
                "ok": True,
                "date": report_date,
                "kpi": dict(kpi),
                "people_rows": people_rows,
                "project_rows": project_rows,
                "split_rows": split_rows,
                "attendance": attendance,
            }
        )

    def api_attendance(self, query):
        with connect() as conn:
            report_date = date_from_query(conn, query)
            attendance = attendance_for_date(conn, report_date)
        self.send_json({"ok": True, "date": report_date, "attendance": attendance})

    def api_daily_status(self, query):
        params = parse_qs(query)
        report_date = params.get("date", [""])[0].strip() or pd.Timestamp.now().strftime("%Y-%m-%d")
        start_date = params.get("start", [""])[0].strip()
        end_date = params.get("end", [""])[0].strip()
        if start_date or end_date:
            start_date = start_date or end_date or report_date
            end_date = end_date or start_date
            report_date = end_date
        else:
            start_date = end_date = report_date
        if start_date > end_date:
            start_date, end_date = end_date, start_date
        status_filter = params.get("status", [""])[0].strip()
        department = params.get("department", [""])[0].strip()
        keyword = params.get("q", [""])[0].strip()
        with connect() as conn:
            calendar = calendar_for_date(conn, report_date)
            ensure_person_day_summary(conn, start_date, end_date)
            rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT
                        pds.id, pds.employee_id, e.person_name, e.department, e.position, e.group_name,
                        pds.work_date, pds.calendar_type, pds.base_expected_hours,
                        pds.leave_hours, pds.exemption_hours, pds.overtime_hours, pds.final_expected_hours,
                        pds.has_import_batch, pds.has_report, pds.detected_hours,
                        pds.allocated_hours, pds.unallocated_hours, pds.missing_hours, pds.report_status,
                        pds.status_tags, pds.confirmation_status,
                        (
                            SELECT ROUND(COALESCE(SUM(swa.standard_hours), 0), 2)
                            FROM standard_work_allocations swa
                            WHERE swa.employee_id = pds.employee_id
                              AND swa.work_date = pds.work_date
                        ) AS standard_hours,
                        (
                            SELECT COUNT(*)
                            FROM standard_work_allocations swa
                            WHERE swa.employee_id = pds.employee_id
                              AND swa.work_date = pds.work_date
                        ) AS standard_count,
                        (
                            SELECT COUNT(DISTINCT project_id)
                            FROM work_allocations wa
                            WHERE wa.employee_id = pds.employee_id
                              AND wa.work_date = pds.work_date
                              AND COALESCE(wa.is_active, 1) = 1
                        ) AS project_count,
                        (
                            SELECT rr.import_batch_id
                            FROM raw_reports rr
                            JOIN import_batches ib ON ib.id = rr.import_batch_id
                            WHERE rr.report_date = pds.work_date
                            ORDER BY ib.imported_at DESC, ib.id DESC
                            LIMIT 1
                        ) AS day_import_batch_id
                    FROM person_day_summary pds
                    JOIN employees e ON e.id = pds.employee_id
                    WHERE pds.work_date BETWEEN ? AND ?
                    ORDER BY pds.work_date DESC, e.department, e.person_name
                    """,
                    (start_date, end_date),
                )
            )
            for row in rows:
                actual = round(float(row.get("allocated_hours") or 0), 2)
                expected = round(float(row.get("final_expected_hours") or 0), 2)
                standard = round(float(row.get("standard_hours") or 0), 2)
                row["actual_hours"] = actual
                row["standard_missing_hours"] = max(round(expected - standard, 2), 0.0)
                row["unallocated_standard_hours"] = row["standard_missing_hours"]
                if expected <= 0:
                    row["standard_status"] = "not_required"
                elif actual <= 0:
                    row["standard_status"] = "no_actual"
                elif standard > 0 and abs(standard - expected) < 0.01:
                    row["standard_status"] = "generated"
                else:
                    row["standard_status"] = "pending"
            if status_filter:
                rows = [
                    row for row in rows
                    if row.get("report_status") == status_filter
                    or status_filter in set((row.get("status_tags") or "").split(","))
                    or row.get("confirmation_status") == status_filter
                ]
            if department:
                rows = [row for row in rows if row.get("department") == department]
            if keyword:
                rows = [
                    row for row in rows
                    if keyword in (row.get("person_name") or "")
                    or keyword in (row.get("department") or "")
                    or keyword in (row.get("position") or "")
                ]
            counts = {}
            for row in rows:
                counts[row["report_status"]] = counts.get(row["report_status"], 0) + 1
                for tag in (row.get("status_tags") or "").split(","):
                    if tag:
                        counts[tag] = counts.get(tag, 0) + 1
                if row.get("confirmation_status"):
                    counts[row["confirmation_status"]] = counts.get(row["confirmation_status"], 0) + 1
            latest_import = conn.execute(
                """
                SELECT MAX(ib.imported_at) AS imported_at
                FROM import_batches ib
                JOIN raw_reports rr ON rr.import_batch_id = ib.id
                WHERE rr.report_date BETWEEN ? AND ?
                """,
                (start_date, end_date),
            ).fetchone()["imported_at"]
            project_people = build_daily_project_people_summary(
                conn,
                start_date,
                end_date,
                project=params.get("project", [""])[0].strip(),
                person=keyword,
            )
        self.send_json(
            {
                "ok": True,
                "date": report_date,
                "start": start_date,
                "end": end_date,
                "range_mode": start_date != end_date,
                "weekday": pd.Timestamp(report_date).day_name(),
                "calendar": calendar,
                "has_import": any(row.get("has_import_batch") for row in rows),
                "latest_import_time": latest_import or "",
                "metrics": {
                    "expected": sum(1 for row in rows if float(row.get("final_expected_hours") or 0) > 0),
                    "filled": sum(1 for row in rows if row.get("has_report") or float(row.get("allocated_hours") or 0) > 0),
                    "pending_import": counts.get("pending_import", 0),
                    "missing": counts.get("missing_report", 0),
                    "leave": counts.get("full_day_leave", 0) + counts.get("partial_leave", 0) + counts.get("hourly_leave", 0) + counts.get("compensatory_leave", 0) + counts.get("exempt", 0),
                    "overtime": counts.get("overtime", 0),
                    "pending_split": counts.get("pending_split", 0),
                    "unmatched_project": counts.get("unmatched_project", 0),
                    "invalid_time": counts.get("invalid_time", 0),
                    "pending_confirm": counts.get("pending_confirmation", 0),
                    "non_workday_report": counts.get("non_workday_report", 0),
                },
                "counts": counts,
                "rows": rows,
                "project_people": project_people,
            }
        )

    def api_daily_person_detail(self, query):
        params = parse_qs(query)
        work_date = params.get("date", [""])[0].strip()
        employee_id = int(params.get("employee_id", ["0"])[0] or 0)
        person_name = params.get("person", [""])[0].strip()
        if not work_date or (not employee_id and not person_name):
            return self.send_json({"ok": False, "error": "缺少日期或人员"}, status=400)
        with connect() as conn:
            if not employee_id:
                employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
                employee_id = employee["id"] if employee else 0
            rebuild_person_day_summary(conn, employee_ids=[employee_id], start_date=work_date, end_date=work_date)
            status = conn.execute(
                """
                SELECT pds.*, e.person_name, e.department, e.position, e.group_name
                FROM person_day_summary pds
                JOIN employees e ON e.id = pds.employee_id
                WHERE pds.employee_id = ? AND pds.work_date = ?
                """,
                (employee_id, work_date),
            ).fetchone()
            raws = rows_to_dicts(
                conn.execute(
                    """
                    SELECT id, original_project_name, original_time_range, original_content,
                           source_file_name, source_row_number, original_status, source_hash
                    FROM raw_reports
                    WHERE employee_id = ? AND report_date = ?
                    ORDER BY source_row_number, id
                    """,
                    (employee_id, work_date),
                )
            )
            allocations = rows_to_dicts(
                conn.execute(
                    """
                    SELECT wa.id, wa.raw_report_id, wa.project_id, p.project_name,
                           wa.allocated_hours, wa.allocation_method, wa.allocation_status,
                           wa.is_manual, wa.work_content, wa.remark, wa.confirmed_at,
                           rr.original_project_name, rr.original_time_range
                    FROM work_allocations wa
                    JOIN projects p ON p.id = wa.project_id
                    LEFT JOIN raw_reports rr ON rr.id = wa.raw_report_id
                    WHERE wa.employee_id = ?
                      AND wa.work_date = ?
                      AND COALESCE(wa.is_active, 1) = 1
                      AND wa.allocated_hours > 0
                    ORDER BY wa.id
                    """,
                    (employee_id, work_date),
                )
            )
            standard_allocations = rows_to_dicts(
                conn.execute(
                    """
                    SELECT swa.id, swa.source_allocation_id, swa.project_id, p.project_name,
                           swa.actual_hours, swa.actual_ratio, swa.expected_hours, swa.standard_hours,
                           swa.calc_status
                    FROM standard_work_allocations swa
                    JOIN projects p ON p.id = swa.project_id
                    WHERE swa.employee_id = ?
                      AND swa.work_date = ?
                    ORDER BY swa.id
                    """,
                    (employee_id, work_date),
                )
            )
            if status:
                status = dict(status)
                status["standard_hours"] = round(sum(float(row.get("standard_hours") or 0) for row in standard_allocations), 2)
                status["standard_count"] = len(standard_allocations)
                status["standard_missing_hours"] = max(
                    round(float(status.get("final_expected_hours") or 0) - float(status.get("standard_hours") or 0), 2),
                    0.0,
                )
                status["unallocated_standard_hours"] = status["standard_missing_hours"]
            leave = rows_to_dicts(
                conn.execute(
                    """
                    SELECT * FROM leave_records
                    WHERE COALESCE(is_active, 1) = 1
                      AND (employee_id = ? OR (person_name = (SELECT person_name FROM employees WHERE id = ?) AND report_date = ?))
                      AND (work_date = ? OR report_date = ?)
                    ORDER BY id DESC
                    """,
                    (employee_id, employee_id, work_date, work_date, work_date),
                )
            )
            anomaly_person_name = status["person_name"] if status else person_name
            anomalies = rows_to_dicts(
                conn.execute(
                    """
                    SELECT * FROM anomalies
                    WHERE COALESCE(status, 'pending') IN ('pending', 'processing')
                      AND (employee_id = ? OR target LIKE ?)
                      AND (work_date = ? OR target LIKE ?)
                    ORDER BY id DESC
                    """,
                    (employee_id, f"%{anomaly_person_name}%", work_date, f"%{work_date}%"),
                )
            )
            history = rows_to_dicts(
                conn.execute(
                    """
                    SELECT ah.*, oldp.project_name AS old_project_name, newp.project_name AS new_project_name
                    FROM adjustment_history ah
                    LEFT JOIN projects oldp ON oldp.id = ah.old_project_id
                    LEFT JOIN projects newp ON newp.id = ah.new_project_id
                    WHERE ah.employee_id = ? AND ah.work_date = ?
                    ORDER BY ah.created_at DESC, ah.id DESC
                    """,
                    (employee_id, work_date),
                )
            )
        self.send_json(
            {
                "ok": True,
                "status": status if status else {},
                "raw_reports": raws,
                "allocations": allocations,
                "standard_allocations": standard_allocations,
                "special_situations": leave,
                "anomalies": anomalies,
                "adjustment_history": history,
            }
        )

    def api_special_situation(self):
        payload = self.read_json()
        action = str(payload.get("action") or "save").strip()
        work_date = str(payload.get("date") or payload.get("report_date") or "").strip()
        person_name = str(payload.get("person_name") or "").strip()
        exception_type = str(payload.get("exception_type") or payload.get("type") or "full_day_leave").strip()
        reason = str(payload.get("reason") or "").strip() or "特殊情况"
        remark = str(payload.get("remark") or "").strip()
        hours_value = payload.get("hours")
        source_import_batch_id = int(payload.get("source_import_batch_id") or 0) or None
        source_raw_report_id = int(payload.get("source_raw_report_id") or 0) or None
        source_type = str(payload.get("source_type") or "").strip() or ("daily_action" if source_import_batch_id or source_raw_report_id else "manual")
        if not work_date or not person_name:
            return self.send_json({"ok": False, "error": "缺少日期或人员"}, status=400)
        with connect() as conn:
            employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
            if not employee:
                return self.send_json({"ok": False, "error": "人员不存在"}, status=404)
            allowed_types = {"full_day_leave", "partial_leave", "hourly_leave", "compensatory_leave", "exempt", "overtime"}
            if exception_type not in allowed_types and action != "cancel":
                return self.send_json({"ok": False, "error": "不支持的考勤例外类型"}, status=400)
            if action == "cancel":
                changed = delete_leave_record(conn, work_date, person_name)
                cancel_confirmation_for_day(conn, employee["id"], work_date, "取消特殊情况")
            else:
                calendar = calendar_for_date(conn, work_date)
                if hours_value in (None, ""):
                    if exception_type in {"full_day_leave", "compensatory_leave", "exempt"}:
                        hours = float(calendar["base_expected_hours"] or 0)
                    else:
                        return self.send_json({"ok": False, "error": "请填写考勤例外小时数"}, status=400)
                else:
                    hours = float(hours_value)
                if hours <= 0:
                    return self.send_json({"ok": False, "error": "考勤例外小时数必须大于0"}, status=400)
                upsert_leave_record(
                    conn,
                    work_date,
                    person_name,
                    reason,
                    exception_type,
                    hours,
                    source_import_batch_id=source_import_batch_id,
                    source_raw_report_id=source_raw_report_id,
                    source_type=source_type,
                )
                conn.execute(
                    """
                    UPDATE leave_records
                    SET remark = ?, updated_at = ?
                    WHERE report_date = ? AND person_name = ?
                    """,
                    (remark, pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"), work_date, person_name),
                )
                mark_related_anomalies(conn, employee["id"], work_date, "resolved", reason)
                cancel_confirmation_for_day(conn, employee["id"], work_date, "新增或修改特殊情况")
                changed = 1
            rebuild_person_day_summary(conn, employee_ids=[employee["id"]], start_date=work_date, end_date=work_date)
        self.send_json({"ok": True, "changed": changed})

    def api_create_allocation(self):
        payload = self.read_json()
        work_date = str(payload.get("date") or payload.get("work_date") or payload.get("report_date") or "").strip()
        person_name = str(payload.get("person_name") or "").strip()
        employee_id = int(payload.get("employee_id") or 0)
        project_name = str(payload.get("project_name") or "").strip()
        hours = round(float(payload.get("hours") or 0), 2)
        content = str(payload.get("content") or payload.get("work_content") or "").strip()
        reason = str(payload.get("reason") or "新增项目工时").strip()
        if not work_date or not project_name or hours <= 0 or (not person_name and not employee_id):
            return self.send_json({"ok": False, "error": "人员、日期、项目和工时必须填写"}, status=400)
        with connect() as conn:
            if not employee_id:
                employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
                employee_id = employee["id"] if employee else 0
            employee = conn.execute("SELECT person_name FROM employees WHERE id = ?", (employee_id,)).fetchone()
            if not employee:
                return self.send_json({"ok": False, "error": "人员不存在"}, status=404)
            project_name = normalize_project_name(project_name, project_alias_lookup(conn))
            upsert_project(conn, project_name, "")
            project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (project_name,)).fetchone()
            validate_day_hours(conn, employee_id, work_date, hours)
            now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                """
                INSERT INTO work_allocations (
                    import_batch_id, raw_report_id, employee_id, project_id, work_date, allocated_hours,
                    allocation_method, allocation_status, is_manual, confirmed_at,
                    work_content, remark, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'confirmed', 1, ?, ?, ?, ?, ?)
                """,
                (
                    payload.get("import_batch_id"),
                    payload.get("raw_report_id"),
                    employee_id,
                    project["id"],
                    work_date,
                    hours,
                    str(payload.get("allocation_method") or "manual"),
                    now,
                    content,
                    reason,
                    now,
                    now,
                ),
            )
            allocation_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
            conn.execute(
                """
                INSERT INTO adjustment_history (
                    allocation_id, raw_report_id, employee_id, work_date, project_id,
                    old_hours, new_hours, adjustment_reason, operator, created_at
                )
                VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (allocation_id, payload.get("raw_report_id"), employee_id, work_date, project["id"], hours, reason, payload.get("operator") or "system", now),
            )
            cancel_confirmation_for_day(conn, employee_id, work_date, reason)
            rebuild_person_day_summary(conn, employee_ids=[employee_id], start_date=work_date, end_date=work_date)
        self.send_json({"ok": True, "allocation_id": allocation_id})

    def api_delete_allocation(self, query):
        params = parse_qs(query)
        allocation_id = int(params.get("id", ["0"])[0] or 0)
        reason = params.get("reason", ["删除错误分配"])[0]
        if not allocation_id:
            return self.send_json({"ok": False, "error": "缺少分配ID"}, status=400)
        with connect() as conn:
            row = conn.execute("SELECT * FROM work_allocations WHERE id = ?", (allocation_id,)).fetchone()
            if not row:
                return self.send_json({"ok": False, "error": "分配不存在"}, status=404)
            now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE work_allocations SET is_active = 0, updated_at = ? WHERE id = ?", (now, allocation_id))
            conn.execute(
                """
                INSERT INTO adjustment_history (
                    allocation_id, raw_report_id, employee_id, work_date, project_id,
                    old_hours, new_hours, adjustment_reason, operator, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, 'system', ?)
                """,
                (allocation_id, row["raw_report_id"], row["employee_id"], row["work_date"], row["project_id"], row["allocated_hours"], reason, now),
            )
            cancel_confirmation_for_day(conn, row["employee_id"], row["work_date"], reason)
            rebuild_person_day_summary(conn, employee_ids=[row["employee_id"]], start_date=row["work_date"], end_date=row["work_date"])
        self.send_json({"ok": True, "deleted": 1})

    def api_resolve_project(self):
        payload = self.read_json()
        raw_project = str(payload.get("original_project_name") or "").strip()
        standard_project = str(payload.get("standard_project_name") or payload.get("project_name") or "").strip()
        action = str(payload.get("action") or "bind").strip()
        batch_same = bool(payload.get("batch_same", True))
        raw_report_id = int(payload.get("raw_report_id") or 0)
        hours = payload.get("hours")
        reason = str(payload.get("reason") or "处理项目未匹配").strip()
        if action == "defer":
            return self.send_json({"ok": True, "deferred": True})
        if action == "non_project":
            standard_project = "非项目工作"
        if not standard_project and action != "ignore":
            return self.send_json({"ok": False, "error": "缺少标准项目"}, status=400)
        with connect() as conn:
            if standard_project:
                upsert_project(conn, standard_project, "")
            if action in {"alias", "bind", "new"} and raw_project and standard_project:
                upsert_project_alias(conn, raw_project, standard_project, 1)
            rows = []
            if raw_report_id:
                row = conn.execute("SELECT * FROM raw_reports WHERE id = ?", (raw_report_id,)).fetchone()
                if row:
                    raw_project = row["original_project_name"] or raw_project
                    if action in {"alias", "bind", "new"} and raw_project and standard_project:
                        upsert_project_alias(conn, raw_project, standard_project, 1)
                    if batch_same:
                        rows = conn.execute(
                            """
                            SELECT * FROM raw_reports
                            WHERE import_batch_id = ?
                              AND original_project_name = ?
                            ORDER BY id
                            """,
                            (row["import_batch_id"], raw_project),
                        ).fetchall()
                    else:
                        rows.append(row)
            elif raw_project:
                return self.send_json({"ok": False, "error": "项目匹配必须指定原始日报ID"}, status=400)
            project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (standard_project,)).fetchone() if standard_project else None
            changed = 0
            now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
            affected = set()
            affected_people = set()
            affected_dates = set()
            for rr in rows:
                exists = conn.execute("SELECT 1 FROM work_allocations WHERE raw_report_id = ? AND COALESCE(is_active,1)=1", (rr["id"],)).fetchone()
                if exists or not project:
                    continue
                alloc_hours = round(float(hours or 0), 2)
                if alloc_hours <= 0:
                    summary = conn.execute(
                        "SELECT final_expected_hours, allocated_hours FROM person_day_summary WHERE employee_id = ? AND work_date = ?",
                        (rr["employee_id"], rr["report_date"]),
                    ).fetchone()
                    final_expected = float(summary["final_expected_hours"] or 0) if summary else 0
                    allocated = float(summary["allocated_hours"] or 0) if summary else 0
                    alloc_hours = max(round(final_expected - allocated, 2), 0)
                if alloc_hours <= 0:
                    continue
                validate_day_hours(conn, rr["employee_id"], rr["report_date"], alloc_hours)
                conn.execute(
                    """
                    INSERT INTO work_allocations (
                        raw_report_id, employee_id, project_id, work_date, allocated_hours,
                        allocation_method, allocation_status, is_manual, confirmed_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'project_match', 'confirmed', 1, ?, ?, ?)
                    """,
                    (rr["id"], rr["employee_id"], project["id"], rr["report_date"], alloc_hours, now, now, now),
                )
                allocation_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
                conn.execute(
                    """
                    INSERT INTO adjustment_history (
                        allocation_id, raw_report_id, employee_id, work_date, project_id,
                        old_hours, new_hours, adjustment_reason, operator, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 0, ?, ?, 'system', ?)
                    """,
                    (allocation_id, rr["id"], rr["employee_id"], rr["report_date"], project["id"], alloc_hours, reason, now),
                )
                changed += 1
                affected.add((rr["employee_id"], rr["report_date"]))
                affected_people.add(rr["employee_name"] or str(rr["employee_id"]))
                affected_dates.add(rr["report_date"])
            for employee_id, work_date in affected:
                mark_related_anomalies(conn, employee_id, work_date, "resolved", reason)
                cancel_confirmation_for_day(conn, employee_id, work_date, reason)
                rebuild_person_day_summary(conn, employee_ids=[employee_id], start_date=work_date, end_date=work_date)
        self.send_json({
            "ok": True,
            "changed": changed,
            "changed_count": changed,
            "affected_people": sorted(affected_people),
            "affected_dates": sorted(affected_dates),
        })

    def api_resolve_time(self):
        payload = self.read_json()
        action = str(payload.get("action") or "manual").strip()
        raw_report_id = int(payload.get("raw_report_id") or 0)
        reason = str(payload.get("reason") or "").strip()
        if not raw_report_id:
            return self.send_json({"ok": False, "error": "缺少原始日报ID"}, status=400)
        with connect() as conn:
            rr = conn.execute("SELECT * FROM raw_reports WHERE id = ?", (raw_report_id,)).fetchone()
            if not rr:
                return self.send_json({"ok": False, "error": "原始日报不存在"}, status=404)
            now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
            if action == "ignore":
                if not reason:
                    return self.send_json({"ok": False, "error": "忽略时间异常必须填写原因"}, status=400)
                conn.execute(
                    """
                    UPDATE raw_reports
                    SET resolution_status = 'ignored', resolution_note = ?, resolved_at = ?
                    WHERE id = ?
                    """,
                    (reason, now, raw_report_id),
                )
                mark_related_anomalies(conn, rr["employee_id"], rr["report_date"], "ignored", reason)
                rebuild_person_day_summary(conn, employee_ids=[rr["employee_id"]], start_date=rr["report_date"], end_date=rr["report_date"])
            elif action == "keep":
                return self.send_json({"ok": True, "kept": True})
            else:
                reason = reason or "处理时间异常"
                parsed_hours = self._work_hours_from_original_time(rr["original_time_range"] or "")
                if parsed_hours and action == "confirm":
                    payload["hours"] = parsed_hours
                payload["employee_id"] = rr["employee_id"]
                payload["date"] = rr["report_date"]
                payload["raw_report_id"] = raw_report_id
                raw_project_name = normalize_project_name(rr["original_project_name"] or "", project_alias_lookup(conn))
                raw_project_parts = split_project_parts(raw_project_name)
                if action == "confirm" and len(raw_project_parts) > 1 and parsed_hours:
                    self._create_split_allocations_from_raw_report(conn, rr, raw_project_parts, parsed_hours, payload, reason)
                else:
                    self._create_allocation_from_payload(conn, payload, reason)
                conn.execute(
                    """
                    UPDATE raw_reports
                    SET resolution_status = 'resolved', resolution_note = ?, resolved_at = ?
                    WHERE id = ?
                    """,
                    (reason, now, raw_report_id),
                )
                mark_related_anomalies(conn, rr["employee_id"], rr["report_date"], "resolved", reason)
                rebuild_person_day_summary(conn, employee_ids=[rr["employee_id"]], start_date=rr["report_date"], end_date=rr["report_date"])
        self.send_json({"ok": True})

    def _work_hours_from_original_time(self, value):
        text = str(value or "").strip()
        pattern = re.compile(
            r"(?P<start>\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2})\s*至\s*"
            r"(?P<end>\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2})"
        )
        segments = []
        for match in pattern.finditer(text):
            start = pd.to_datetime(match.group("start"), errors="coerce")
            end = pd.to_datetime(match.group("end"), errors="coerce")
            if pd.isna(start) or pd.isna(end) or end <= start:
                continue
            segments.append((start.to_pydatetime(), end.to_pydatetime()))
        if segments:
            return work_hours_for_segments(segments)
        _, _, parsed_hours = parse_period(text)
        return parsed_hours

    def _deactivate_raw_report_allocations(self, conn, raw_report_id, reason):
        rows = conn.execute(
            """
            SELECT id, employee_id, work_date, project_id, allocated_hours
            FROM work_allocations
            WHERE raw_report_id = ?
              AND COALESCE(is_active, 1) = 1
            """,
            (raw_report_id,),
        ).fetchall()
        if not rows:
            return 0
        now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            """
            UPDATE work_allocations
            SET is_active = 0,
                allocation_status = 'cancelled',
                updated_at = ?
            WHERE raw_report_id = ?
              AND COALESCE(is_active, 1) = 1
            """,
            (now, raw_report_id),
        )
        for row in rows:
            conn.execute(
                """
                INSERT INTO adjustment_history (
                    allocation_id, raw_report_id, employee_id, work_date, project_id,
                    old_hours, new_hours, adjustment_reason, operator, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, 'system', ?)
                """,
                (row["id"], raw_report_id, row["employee_id"], row["work_date"], row["project_id"], row["allocated_hours"], reason, now),
            )
        return len(rows)

    def _create_split_allocations_from_raw_report(self, conn, rr, project_parts, total_hours, payload, reason):
        employee_id = int(rr["employee_id"] or 0)
        work_date = str(rr["report_date"] or "").strip()
        raw_report_id = int(rr["id"] or 0)
        hours = round(float(total_hours or 0), 2)
        if not employee_id or not work_date or not project_parts or hours <= 0:
            raise ValueError("人员、日期、项目和工时必须填写")
        self._deactivate_raw_report_allocations(conn, raw_report_id, reason)
        content = payload.get("content") or rr["original_content"] or ""
        now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
        allocated = distribute_evenly(hours, len(project_parts))
        created = []
        for project_name, alloc_hours in zip(project_parts, allocated):
            if not project_name or alloc_hours <= 0:
                continue
            upsert_project(conn, project_name, "")
            project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (project_name,)).fetchone()
            validate_day_hours(conn, employee_id, work_date, alloc_hours)
            conn.execute(
                """
                INSERT INTO work_allocations (
                    import_batch_id, raw_report_id, employee_id, project_id, work_date, allocated_hours,
                    allocation_method, allocation_status, is_manual, confirmed_at, work_content, remark,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'average', 'pending_confirmation', 1, NULL, ?, ?, ?, ?)
                """,
                (
                    rr["import_batch_id"],
                    raw_report_id,
                    employee_id,
                    project["id"],
                    work_date,
                    alloc_hours,
                    content,
                    reason,
                    now,
                    now,
                ),
            )
            allocation_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
            conn.execute(
                """
                INSERT INTO adjustment_history (
                    allocation_id, raw_report_id, employee_id, work_date, project_id,
                    old_hours, new_hours, adjustment_reason, operator, created_at
                )
                VALUES (?, ?, ?, ?, ?, 0, ?, ?, 'system', ?)
                """,
                (allocation_id, raw_report_id, employee_id, work_date, project["id"], alloc_hours, reason, now),
            )
            created.append(allocation_id)
        if not created:
            raise ValueError("未能生成项目分配")
        cancel_confirmation_for_day(conn, employee_id, work_date, reason)
        return created

    def _create_allocation_from_payload(self, conn, payload, reason):
        employee_id = int(payload.get("employee_id") or 0)
        work_date = str(payload.get("date") or payload.get("work_date") or "").strip()
        project_name = str(payload.get("project_name") or "").strip()
        hours = round(float(payload.get("hours") or 0), 2)
        if not employee_id or not work_date or not project_name or hours <= 0:
            raise ValueError("人员、日期、项目和工时必须填写")
        upsert_project(conn, project_name, "")
        project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (project_name,)).fetchone()
        validate_day_hours(conn, employee_id, work_date, hours)
        now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            """
            INSERT INTO work_allocations (
                raw_report_id, employee_id, project_id, work_date, allocated_hours,
                allocation_method, allocation_status, is_manual, confirmed_at, work_content, remark,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'manual_time_fix', 'confirmed', 1, ?, ?, ?, ?, ?)
            """,
            (payload.get("raw_report_id"), employee_id, project["id"], work_date, hours, now, payload.get("content") or "", reason, now, now),
        )
        allocation_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        conn.execute(
            """
            INSERT INTO adjustment_history (
                allocation_id, raw_report_id, employee_id, work_date, project_id,
                old_hours, new_hours, adjustment_reason, operator, created_at
            )
            VALUES (?, ?, ?, ?, ?, 0, ?, ?, 'system', ?)
            """,
            (allocation_id, payload.get("raw_report_id"), employee_id, work_date, project["id"], hours, reason, now),
        )
        cancel_confirmation_for_day(conn, employee_id, work_date, reason)
        return allocation_id

    def _confirmable(self, row, allow_actual=False):
        blocking = {"invalid_time", "unmatched_project", "pending_split", "missing_report", "pending_import"}
        if row["report_status"] in blocking:
            return False, row["report_status"]
        if float(row["missing_hours"] or 0) > 0 and not allow_actual:
            return False, "missing_hours"
        return True, ""

    def api_confirm_day(self):
        payload = self.read_json()
        employee_id = int(payload.get("employee_id") or 0)
        work_date = str(payload.get("date") or payload.get("work_date") or "").strip()
        operator = str(payload.get("operator") or "system").strip()
        reason = str(payload.get("reason") or "").strip()
        allow_actual = bool(payload.get("confirm_actual"))
        if not employee_id or not work_date:
            return self.send_json({"ok": False, "error": "缺少人员或日期"}, status=400)
        with connect() as conn:
            rebuild_person_day_summary(conn, employee_ids=[employee_id], start_date=work_date, end_date=work_date)
            row = conn.execute("SELECT * FROM person_day_summary WHERE employee_id = ? AND work_date = ?", (employee_id, work_date)).fetchone()
            ok, why = self._confirmable(row, allow_actual)
            if not ok:
                return self.send_json({"ok": False, "error": f"不满足确认条件: {why}"}, status=400)
            now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                """
                UPDATE person_day_summary
                SET confirmation_status = 'confirmed', confirmed_by = ?, confirmed_at = ?, updated_at = ?
                WHERE employee_id = ? AND work_date = ?
                """,
                (operator, now, now, employee_id, work_date),
            )
            if allow_actual and reason:
                cancel_confirmation_for_day(conn, employee_id, work_date, f"按实际工时确认: {reason}")
                conn.execute(
                    """
                    UPDATE person_day_summary
                    SET confirmation_status = 'confirmed', confirmed_by = ?, confirmed_at = ?, updated_at = ?
                    WHERE employee_id = ? AND work_date = ?
                    """,
                    (operator, now, now, employee_id, work_date),
                )
        self.send_json({"ok": True, "confirmed": 1})

    def api_confirm_batch(self):
        payload = self.read_json()
        work_date = str(payload.get("date") or "").strip()
        operator = str(payload.get("operator") or "system").strip()
        if not work_date:
            return self.send_json({"ok": False, "error": "缺少日期"}, status=400)
        confirmed = 0
        skipped = []
        with connect() as conn:
            rebuild_person_day_summary(conn, start_date=work_date, end_date=work_date)
            rows = conn.execute(
                """
                SELECT pds.*, e.person_name
                FROM person_day_summary pds
                JOIN employees e ON e.id = pds.employee_id
                WHERE pds.work_date = ?
                """,
                (work_date,),
            ).fetchall()
            now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
            for row in rows:
                ok, why = self._confirmable(row)
                if not ok:
                    skipped.append({"employee_id": row["employee_id"], "person_name": row["person_name"], "reason": why})
                    continue
                conn.execute(
                    """
                    UPDATE person_day_summary
                    SET confirmation_status = 'confirmed', confirmed_by = ?, confirmed_at = ?, updated_at = ?
                    WHERE employee_id = ? AND work_date = ?
                    """,
                    (operator, now, now, row["employee_id"], work_date),
                )
                confirmed += 1
        self.send_json({"ok": True, "confirmed": confirmed, "skipped": skipped})

    def api_work_entries(self, query):
        where, values = query_filters(query)
        params = parse_qs(query)
        limit = min(int(params.get("limit", ["200"])[0] or 200), 1000)
        sql = f"""
            SELECT id, report_date, person_name, position, group_name, project_name,
                   start_time, end_time, hours, submit_time, approval_status
            FROM final_work_entries
            {where}
            ORDER BY report_date DESC, person_name, project_name
            LIMIT ?
        """
        self.api_rows(sql, values + [limit])

    def api_project_daily(self, query):
        where, values = query_filters(query)
        sql = f"""
            WITH filtered AS (
                SELECT * FROM final_work_entries {where} AND project_name NOT LIKE '%、%'
            ),
            person_hours AS (
                SELECT report_date, project_name, person_name, ROUND(SUM(hours), 2) AS person_hours
                FROM filtered
                GROUP BY report_date, project_name, person_name
            )
            SELECT report_date, project_name, COUNT(*) AS people_count,
                   ROUND(SUM(person_hours), 2) AS total_hours,
                   GROUP_CONCAT(person_name || ' ' || person_hours || 'h', '；') AS people_hours
            FROM person_hours
            GROUP BY report_date, project_name
            ORDER BY report_date DESC, total_hours DESC
            LIMIT 300
        """
        self.api_rows(sql, values)

    def api_person_summary_dashboard(self, query):
        where_entries, entry_values, start, end = scoped_where_dates(query, "report_date")
        where_summary, summary_values, _, _ = scoped_where_dates(query, "pds.work_date")
        with connect() as conn:
            rows = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH summary AS (
                        SELECT pds.employee_id,
                               COUNT(CASE WHEN pds.final_expected_hours > 0 THEN 1 END) AS expected_days,
                               COUNT(CASE WHEN pds.has_report = 1 OR pds.allocated_hours > 0 THEN 1 END) AS filled_days,
                               COUNT(CASE WHEN pds.report_status = 'missing_report' THEN 1 END) AS missing_days,
                               COUNT(CASE WHEN pds.report_status = 'full_day_leave' OR pds.status_tags LIKE '%full_day_leave%' THEN 1 END) AS full_leave_days,
                               COUNT(CASE WHEN pds.report_status = 'partial_leave' OR pds.status_tags LIKE '%partial_leave%' THEN 1 END) AS partial_leave_days,
                               COUNT(CASE WHEN pds.report_status = 'compensatory_leave' OR pds.status_tags LIKE '%compensatory_leave%' THEN 1 END) AS compensatory_days,
                               ROUND(SUM(pds.final_expected_hours), 2) AS expected_hours,
                               ROUND(SUM(pds.allocated_hours), 2) AS allocated_hours,
                               COUNT(CASE WHEN pds.report_status NOT IN ('normal', 'exempt') THEN 1 END) AS anomaly_count
                        FROM person_day_summary pds
                        {where_summary}
                        GROUP BY pds.employee_id
                    ),
                    entries AS (
                        SELECT person_name,
                               ROUND(SUM(hours), 2) AS total_hours,
                               ROUND(SUM(CASE WHEN calendar_type IN ('weekend','company_rest_day','statutory_holiday') THEN hours ELSE 0 END), 2) AS non_workday_hours,
                               ROUND(SUM(CASE WHEN is_manual = 1 THEN hours ELSE 0 END), 2) AS manual_hours,
                               COUNT(DISTINCT project_name) AS project_count
                        FROM final_work_entries
                        {where_entries} AND project_name NOT LIKE '%、%'
                        GROUP BY person_name
                    ),
                    standard_entries AS (
                        SELECT person_name,
                               ROUND(SUM(hours), 2) AS standard_hours,
                               COUNT(DISTINCT project_name) AS standard_project_count
                        FROM standard_work_entries
                        {where_entries} AND project_name NOT LIKE '%、%'
                        GROUP BY person_name
                    ),
                    main_project AS (
                        SELECT person_name, project_name, ROUND(SUM(hours), 2) AS project_hours,
                               ROW_NUMBER() OVER (PARTITION BY person_name ORDER BY SUM(hours) DESC) AS rn
                        FROM final_work_entries
                        {where_entries} AND project_name NOT LIKE '%、%'
                        GROUP BY person_name, project_name
                    )
                    SELECT e.person_name, e.department, e.position, e.group_name,
                           COALESCE(s.expected_days, 0) AS expected_days,
                           COALESCE(s.filled_days, 0) AS filled_days,
                           COALESCE(s.missing_days, 0) AS missing_days,
                           COALESCE(s.full_leave_days, 0) AS full_leave_days,
                           COALESCE(s.partial_leave_days, 0) AS partial_leave_days,
                           COALESCE(s.compensatory_days, 0) AS compensatory_days,
                           COALESCE(s.expected_hours, 0) AS expected_hours,
                           COALESCE(en.total_hours, 0) AS allocated_hours,
                           COALESCE(se.standard_hours, 0) AS standard_hours,
                           COALESCE(en.non_workday_hours, 0) AS non_workday_hours,
                           COALESCE(en.manual_hours, 0) AS manual_hours,
                           COALESCE(en.project_count, 0) AS project_count,
                           COALESCE(mp.project_name, '') AS main_project,
                           COALESCE(mp.project_hours, 0) AS main_project_hours,
                           CASE WHEN COALESCE(s.expected_hours, 0) = 0 THEN NULL
                                ELSE ROUND(COALESCE(en.total_hours, 0) * 100.0 / s.expected_hours, 1)
                           END AS completeness_rate,
                           CASE WHEN COALESCE(s.expected_hours, 0) = 0 THEN NULL
                                ELSE ROUND(COALESCE(se.standard_hours, 0) * 100.0 / s.expected_hours, 1)
                           END AS standard_completion_rate,
                           CASE WHEN COALESCE(en.total_hours, 0) = 0 THEN 0
                                ELSE ROUND(COALESCE(mp.project_hours, 0) * 100.0 / en.total_hours, 1)
                           END AS main_project_ratio,
                           COALESCE(s.anomaly_count, 0) AS anomaly_count
                    FROM employees e
                    LEFT JOIN summary s ON s.employee_id = e.id
                    LEFT JOIN entries en ON en.person_name = e.person_name
                    LEFT JOIN standard_entries se ON se.person_name = e.person_name
                    LEFT JOIN main_project mp ON mp.person_name = e.person_name AND mp.rn = 1
                    WHERE e.active = 1
                    ORDER BY allocated_hours DESC, e.person_name
                    """,
                    summary_values + entry_values + entry_values + entry_values,
                )
            )
        self.send_json({"ok": True, "start": start, "end": end, "rows": rows})

    def api_project_summary_dashboard(self, query):
        where, values, start, end = scoped_where_dates(query, "report_date")
        params = parse_qs(query)
        confirmed_only = params.get("confirmed", ["0"])[0] in {"1", "true", "yes"}
        confirmed_clause = " AND confirmation_status = 'confirmed'" if confirmed_only else ""
        metric = normalize_metric(params.get("metric", ["actual"])[0])
        source_table = metric_source_table(metric)
        with connect() as conn:
            summary = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH filtered AS (
                        SELECT *
                        FROM {source_table}
                        {where}
                          AND project_name NOT LIKE '%、%'
                          {confirmed_clause}
                    )
                    SELECT COUNT(DISTINCT project_name) AS project_count,
                           ROUND(COALESCE(SUM(hours), 0), 2) AS total_hours,
                           COUNT(DISTINCT person_name) AS people_count,
                           ROUND(COALESCE(SUM(hours), 0) / NULLIF(COUNT(DISTINCT person_name), 0), 2) AS avg_hours_per_person,
                           ROUND(COALESCE(SUM(hours), 0) / NULLIF(COUNT(DISTINCT project_name), 0), 2) AS avg_hours_per_project
                    FROM filtered
                    """,
                    values,
                )
            )[0]
            rows = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH filtered AS (
                        SELECT *
                        FROM {source_table}
                        {where}
                          AND project_name NOT LIKE '%、%'
                          {confirmed_clause}
                    ),
                    actual_project AS (
                        SELECT project_name,
                               ROUND(SUM(hours), 2) AS actual_hours
                        FROM final_work_entries
                        {where}
                          AND project_name NOT LIKE '%、%'
                          {confirmed_clause}
                        GROUP BY project_name
                    ),
                    standard_project AS (
                        SELECT project_name,
                               ROUND(SUM(hours), 2) AS standard_hours
                        FROM standard_work_entries
                        {where}
                          AND project_name NOT LIKE '%、%'
                          {confirmed_clause}
                        GROUP BY project_name
                    ),
                    project_total AS (
                        SELECT project_name,
                               ROUND(SUM(hours), 2) AS total_hours,
                               ROUND(SUM(hours) / 8.0, 2) AS person_days,
                               COUNT(DISTINCT person_name) AS people_count,
                               COUNT(DISTINCT report_date) AS active_days,
                               ROUND(SUM(CASE WHEN calendar_type IN ('weekend','company_rest_day','statutory_holiday') THEN hours ELSE 0 END), 2) AS non_workday_hours,
                               ROUND(SUM(CASE WHEN calendar_type NOT IN ('weekend','company_rest_day','statutory_holiday') THEN hours ELSE 0 END), 2) AS workday_hours,
                               ROUND(SUM(CASE WHEN is_manual = 1 THEN hours ELSE 0 END), 2) AS manual_hours,
                               MAX(report_date) AS last_date
                        FROM filtered
                        GROUP BY project_name
                    ),
                    main_people AS (
                        SELECT project_name, person_name, ROUND(SUM(hours), 2) AS person_hours,
                               ROW_NUMBER() OVER (PARTITION BY project_name ORDER BY SUM(hours) DESC) AS rn
                        FROM filtered
                        GROUP BY project_name, person_name
                    )
                    SELECT pt.*,
                           COALESCE(ap.actual_hours, 0) AS actual_hours,
                           COALESCE(sp.standard_hours, 0) AS standard_hours,
                           ROUND(COALESCE(ap.actual_hours, 0) - COALESCE(sp.standard_hours, 0), 2) AS diff_hours,
                           COALESCE(mp.person_name, '') AS main_person,
                           COALESCE(mp.person_hours, 0) AS main_person_hours,
                           0 AS anomaly_count
                    FROM project_total pt
                    LEFT JOIN actual_project ap ON ap.project_name = pt.project_name
                    LEFT JOIN standard_project sp ON sp.project_name = pt.project_name
                    LEFT JOIN main_people mp ON mp.project_name = pt.project_name AND mp.rn = 1
                    ORDER BY pt.total_hours DESC, pt.project_name
                    """,
                    values + values + values,
                )
            )
        self.send_json({"ok": True, "start": start, "end": end, "metric": metric, "confirmed_only": confirmed_only, "summary": summary, "rows": rows})

    def api_project_total(self, query):
        where, values = query_filters(query)
        sql = f"""
            WITH filtered AS (
                SELECT * FROM final_work_entries {where} AND project_name NOT LIKE '%、%'
            ),
            person_hours AS (
                SELECT project_name, person_name, ROUND(SUM(hours), 2) AS person_hours,
                       COUNT(DISTINCT report_date) AS day_count,
                       MAX(report_date) AS last_date
                FROM filtered
                GROUP BY project_name, person_name
            ),
            project_hours AS (
                SELECT project_name, ROUND(SUM(person_hours), 2) AS total_hours,
                       COUNT(*) AS people_count, SUM(day_count) AS person_day_count,
                       MAX(last_date) AS last_date
                FROM person_hours
                GROUP BY project_name
            ),
            project_dates AS (
                SELECT project_name, MIN(report_date) AS start_date,
                       MAX(report_date) AS end_date, COUNT(DISTINCT report_date) AS active_days
                FROM filtered
                GROUP BY project_name
            )
            SELECT ph.project_name, ph.total_hours, ph.people_count,
                   pd.active_days, pd.start_date, pd.end_date, ph.last_date,
                   (
                       SELECT GROUP_CONCAT(person_name || '|' || person_hours || '|' ||
                              ROUND(person_hours * 100.0 / NULLIF(ph.total_hours, 0), 1), '；')
                       FROM (
                           SELECT person_name, person_hours
                           FROM person_hours p2
                           WHERE p2.project_name = ph.project_name
                           ORDER BY person_hours DESC
                           LIMIT 8
                       )
                   ) AS people_mix
            FROM project_hours ph
            JOIN project_dates pd ON pd.project_name = ph.project_name
            ORDER BY ph.total_hours DESC, ph.project_name
            LIMIT 200
        """
        self.api_rows(sql, values)

    def api_project_total_detail(self, query):
        params = parse_qs(query)
        project_name = params.get("project", [""])[0].strip()
        if not project_name:
            return self.send_json({"ok": False, "error": "缺少项目名称"}, status=400)

        metric = normalize_metric(params.get("metric", ["actual"])[0])
        where, values = metric_query_filters(query, metric)
        source_table = metric_source_table(metric)
        detail_values = values + [project_name]
        with connect() as conn:
            summary = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH filtered AS (
                        SELECT * FROM {source_table} {where}
                          AND project_name NOT LIKE '%、%' AND project_name = ?
                    )
                    SELECT ROUND(COALESCE(SUM(hours), 0), 2) AS total_hours,
                           COUNT(DISTINCT person_name) AS people_count,
                           COUNT(DISTINCT report_date) AS active_days,
                           ROUND(COALESCE(SUM(hours), 0) / NULLIF(COUNT(DISTINCT report_date), 0), 2) AS daily_avg_hours,
                           ROUND(COALESCE(SUM(hours), 0) / NULLIF(COUNT(DISTINCT person_name), 0), 2) AS avg_hours_per_person,
                           MAX(report_date) AS last_date
                    FROM filtered
                    """,
                    detail_values,
                )
            )[0]
            people = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH filtered AS (
                        SELECT * FROM {source_table} {where}
                          AND project_name NOT LIKE '%、%' AND project_name = ?
                    ),
                    daily AS (
                        SELECT person_name, position, group_name, report_date,
                               ROUND(SUM(hours), 2) AS day_hours
                        FROM filtered
                        GROUP BY person_name, position, group_name, report_date
                    )
                    SELECT person_name, position, group_name,
                           COUNT(*) AS day_count, ROUND(SUM(day_hours), 2) AS total_hours,
                           MAX(report_date) AS last_date,
                           GROUP_CONCAT(report_date || ' ' || day_hours || 'h', '；') AS date_hours
                    FROM daily
                    GROUP BY person_name, position, group_name
                    ORDER BY total_hours DESC, person_name
                    """,
                    detail_values,
                )
            )
            days = rows_to_dicts(
                conn.execute(
                    f"""
                    SELECT report_date,
                           ROUND(SUM(hours), 2) AS total_hours,
                           COUNT(DISTINCT person_name) AS people_count
                    FROM {source_table}
                    {where} AND project_name NOT LIKE '%、%' AND project_name = ?
                    GROUP BY report_date
                    ORDER BY report_date DESC
                    LIMIT 120
                    """,
                    detail_values,
                )
            )
            diaries = rows_to_dicts(
                conn.execute(
                    f"""
                    SELECT report_date, person_name, position, group_name,
                           ROUND(SUM(hours), 2) AS total_hours,
                           GROUP_CONCAT(NULLIF(work_summary, ''), CHAR(10) || '---' || CHAR(10)) AS summaries
                    FROM {source_table}
                    {where} AND project_name NOT LIKE '%、%' AND project_name = ?
                    GROUP BY report_date, person_name, position, group_name
                    ORDER BY report_date DESC, person_name
                    LIMIT 500
                    """,
                    detail_values,
                )
            )
        self.send_json({"ok": True, "metric": metric, "project_name": project_name, "summary": summary, "people": people, "days": days, "diaries": diaries})

    def api_person_projects(self, query):
        where, values = query_filters(query)
        sql = f"""
            WITH filtered AS (
                SELECT * FROM final_work_entries {where} AND project_name NOT LIKE '%、%'
            ),
            daily AS (
                SELECT person_name, position, group_name, project_name, report_date, ROUND(SUM(hours), 2) AS day_hours
                FROM filtered
                GROUP BY person_name, position, group_name, project_name, report_date
            )
            SELECT person_name, position, group_name, project_name,
                   COUNT(*) AS day_count, ROUND(SUM(day_hours), 2) AS total_hours,
                   GROUP_CONCAT(report_date || ' ' || day_hours || 'h', '；') AS date_hours
            FROM daily
            GROUP BY person_name, position, group_name, project_name
            ORDER BY person_name, total_hours DESC
            LIMIT 300
        """
        self.api_rows(sql, values)

    def api_person_project_matrix(self, query):
        params = parse_qs(query)
        start, end = date_range_from_query(query)
        person = params.get("person", [""])[0].strip()
        project = params.get("project", [""])[0].strip()
        metric = normalize_metric(params.get("metric", ["actual"])[0])
        where, values = metric_query_filters(query, metric)
        source_table = metric_source_table(metric)
        summary_clauses = ["1=1"]
        summary_values = []
        if start:
            summary_clauses.append("pds.work_date >= ?")
            summary_values.append(start)
        if end:
            summary_clauses.append("pds.work_date <= ?")
            summary_values.append(end)
        if person:
            summary_clauses.append("e.person_name LIKE ?")
            summary_values.append(f"%{person}%")
        if project:
            summary_clauses.append(
                f"""
                EXISTS (
                    SELECT 1
                    FROM {source_table} f
                    WHERE f.person_name = e.person_name
                      AND f.report_date = pds.work_date
                      AND f.hours > 0
                      AND f.project_name NOT LIKE '%、%'
                      AND f.project_name LIKE ?
                )
                """
            )
            summary_values.append(f"%{project}%")
        summary_where = " WHERE " + " AND ".join(summary_clauses)
        with connect() as conn:
            matrix_rows = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH filtered AS (
                        SELECT * FROM {source_table} {where} AND project_name NOT LIKE '%、%'
                    )
                    SELECT person_name, position, group_name, project_name,
                           ROUND(SUM(hours), 2) AS total_hours,
                           COUNT(DISTINCT report_date) AS day_count,
                           MAX(report_date) AS last_date
                    FROM filtered
                    GROUP BY person_name, position, group_name, project_name
                    ORDER BY person_name, total_hours DESC
                    """,
                    values,
                )
            )
            import_count = conn.execute("SELECT COUNT(*) AS c FROM import_batches").fetchone()["c"]
            raw_count = conn.execute("SELECT COUNT(*) AS c FROM raw_reports").fetchone()["c"]
            allocation_scope = conn.execute(
                f"""
                SELECT COUNT(*) AS count, ROUND(COALESCE(SUM(hours), 0), 2) AS hours
                FROM final_work_entries {where} AND project_name NOT LIKE '%、%'
                """,
                values,
            ).fetchone()
            standard_scope = conn.execute(
                f"""
                SELECT COUNT(*) AS count, ROUND(COALESCE(SUM(hours), 0), 2) AS hours
                FROM standard_work_entries {where} AND project_name NOT LIKE '%、%'
                """,
                values,
            ).fetchone()
            people = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH filtered AS (
                        SELECT * FROM {source_table} {where} AND project_name NOT LIKE '%、%'
                    ),
                    person_project AS (
                        SELECT person_name, position, group_name, project_name,
                               ROUND(SUM(hours), 2) AS project_hours,
                               COUNT(DISTINCT report_date) AS project_days,
                               MAX(report_date) AS project_last_date
                        FROM filtered
                        GROUP BY person_name, position, group_name, project_name
                    ),
                    standard_filtered AS (
                        SELECT * FROM standard_work_entries {where} AND project_name NOT LIKE '%、%'
                    ),
                    standard_person AS (
                        SELECT person_name, ROUND(SUM(hours), 2) AS standard_hours
                        FROM standard_filtered
                        GROUP BY person_name
                    ),
                    actual_filtered AS (
                        SELECT * FROM final_work_entries {where} AND project_name NOT LIKE '%、%'
                    ),
                    actual_person AS (
                        SELECT person_name, ROUND(SUM(hours), 2) AS actual_hours
                        FROM actual_filtered
                        GROUP BY person_name
                    ),
                    person_actual AS (
                        SELECT person_name, position, group_name,
                               ROUND(SUM(project_hours), 2) AS total_hours,
                               COUNT(*) AS project_count,
                               SUM(project_days) AS person_project_days,
                               MAX(project_last_date) AS last_date
                        FROM person_project
                        GROUP BY person_name, position, group_name
                    ),
                    summary AS (
                        SELECT e.person_name, e.position, e.group_name,
                               ROUND(SUM(pds.final_expected_hours), 2) AS expected_hours,
                               ROUND(SUM(CASE
                                   WHEN pds.final_expected_hours > pds.allocated_hours
                                   THEN pds.final_expected_hours - pds.allocated_hours
                                   ELSE 0
                               END), 2) AS missing_hours,
                               COUNT(CASE
                                   WHEN pds.report_status IN ('pending_import','missing_report')
                                   THEN 1
                               END) AS missing_days,
                               COUNT(CASE
                                   WHEN pds.report_status IN ('pending_import','missing_report','pending_split','unmatched_project','invalid_time')
                                   THEN 1
                               END) AS anomaly_days,
                               COUNT(CASE WHEN pds.final_expected_hours > 0 THEN 1 END) AS expected_days
                        FROM person_day_summary pds
                        JOIN employees e ON e.id = pds.employee_id
                        {summary_where}
                        GROUP BY e.person_name, e.position, e.group_name
                    ),
                    names AS (
                        SELECT person_name FROM summary
                        UNION
                        SELECT person_name FROM person_actual
                    )
                    SELECT n.person_name,
                           COALESCE(s.position, pa.position, '') AS position,
                           COALESCE(s.group_name, pa.group_name, '') AS group_name,
                            COALESCE(s.expected_hours, 0) AS expected_hours,
                            COALESCE(pa.total_hours, 0) AS total_hours,
                            COALESCE(ap.actual_hours, 0) AS actual_hours,
                            COALESCE(sp.standard_hours, 0) AS standard_hours,
                            ROUND(COALESCE(ap.actual_hours, 0) - COALESCE(sp.standard_hours, 0), 2) AS diff_hours,
                            COALESCE(s.missing_hours, 0) AS missing_hours,
                           COALESCE(s.missing_days, 0) AS missing_days,
                           COALESCE(s.anomaly_days, 0) AS anomaly_days,
                            CASE
                                WHEN COALESCE(s.expected_hours, 0) > 0
                                THEN ROUND(COALESCE(pa.total_hours, 0) * 100.0 / s.expected_hours, 1)
                                ELSE 0
                            END AS completion_rate,
                            CASE
                                WHEN COALESCE(s.expected_hours, 0) > 0
                                THEN ROUND(COALESCE(ap.actual_hours, 0) * 100.0 / s.expected_hours, 1)
                                ELSE 0
                            END AS actual_completion_rate,
                            CASE
                                WHEN COALESCE(s.expected_hours, 0) > 0
                                THEN ROUND(COALESCE(sp.standard_hours, 0) * 100.0 / s.expected_hours, 1)
                               ELSE 0
                           END AS standard_completion_rate,
                           COALESCE(pa.project_count, 0) AS project_count,
                           COALESCE(pa.person_project_days, 0) AS person_project_days,
                           COALESCE(pa.last_date, '') AS last_date,
                           (
                               SELECT GROUP_CONCAT(project_name || '|' || project_hours || '|' ||
                                      ROUND(project_hours * 100.0 / NULLIF(pa.total_hours, 0), 1), '；')
                               FROM (
                                   SELECT project_name, project_hours
                                   FROM person_project pp
                                   WHERE pp.person_name = n.person_name
                                   ORDER BY project_hours DESC
                                   LIMIT 8
                               )
                           ) AS project_mix
                    FROM names n
                     LEFT JOIN summary s ON s.person_name = n.person_name
                     LEFT JOIN person_actual pa ON pa.person_name = n.person_name
                     LEFT JOIN standard_person sp ON sp.person_name = n.person_name
                     LEFT JOIN actual_person ap ON ap.person_name = n.person_name
                     ORDER BY COALESCE(s.expected_hours, 0) DESC, COALESCE(pa.total_hours, 0) DESC, n.person_name
                     LIMIT 200
                     """,
                    values + values + values + summary_values,
                 )
             )
        project_names = sorted({row["project_name"] for row in matrix_rows})
        max_hours = max([float(row["total_hours"] or 0) for row in matrix_rows] or [0])
        self.send_json(
            {
                "ok": True,
                "projects": project_names,
                "people": people,
                "matrix": matrix_rows,
                "max_hours": max_hours,
                "metric": metric,
                "data_status": {
                    "import_batches": import_count,
                    "raw_reports": raw_count,
                    "allocation_count": allocation_scope["count"] if allocation_scope else 0,
                    "actual_hours": allocation_scope["hours"] if allocation_scope else 0,
                    "standard_count": standard_scope["count"] if standard_scope else 0,
                    "standard_hours": standard_scope["hours"] if standard_scope else 0,
                },
            }
        )

    def api_person_project_detail(self, query):
        params = parse_qs(query)
        person_name = params.get("person", [""])[0].strip()
        if not person_name:
            return self.send_json({"ok": False, "error": "缺少人员名称"}, status=400)

        metric = normalize_metric(params.get("metric", ["actual"])[0])
        where, values = metric_query_filters(query, metric)
        source_table = metric_source_table(metric)
        detail_values = values + [person_name]
        start, end = date_range_from_query(query)
        summary_clauses = ["e.person_name = ?"]
        summary_values = [person_name]
        if start:
            summary_clauses.append("pds.work_date >= ?")
            summary_values.append(start)
        if end:
            summary_clauses.append("pds.work_date <= ?")
            summary_values.append(end)
        summary_where = " WHERE " + " AND ".join(summary_clauses)
        with connect() as conn:
            summary = conn.execute(
                f"""
                WITH standard AS (
                    SELECT person_name, ROUND(SUM(hours), 2) AS standard_hours
                    FROM standard_work_entries {where}
                      AND project_name NOT LIKE '%、%' AND person_name = ?
                    GROUP BY person_name
                )
                SELECT e.person_name, e.position, e.group_name,
                       ROUND(COALESCE(SUM(pds.final_expected_hours), 0), 2) AS expected_hours,
                       ROUND(COALESCE(SUM(pds.allocated_hours), 0), 2) AS actual_hours,
                       COALESCE(st.standard_hours, 0) AS standard_hours,
                       ROUND(COALESCE(SUM(CASE
                           WHEN pds.final_expected_hours > pds.allocated_hours
                           THEN pds.final_expected_hours - pds.allocated_hours
                           ELSE 0
                       END), 0), 2) AS missing_hours,
                       CASE
                           WHEN ROUND(COALESCE(SUM(pds.final_expected_hours), 0), 2) > 0
                           THEN ROUND(ROUND(COALESCE(SUM(pds.allocated_hours), 0), 2) * 100.0 / ROUND(COALESCE(SUM(pds.final_expected_hours), 0), 2), 1)
                           ELSE 0
                       END AS completion_rate,
                       COUNT(CASE WHEN pds.final_expected_hours > 0 THEN 1 END) AS expected_days,
                       COUNT(CASE WHEN pds.report_status IN ('pending_import','missing_report') THEN 1 END) AS missing_days,
                       COUNT(CASE WHEN pds.report_status NOT IN ('normal','exempt','full_day_leave','compensatory_leave') THEN 1 END) AS anomaly_days
                FROM person_day_summary pds
                JOIN employees e ON e.id = pds.employee_id
                LEFT JOIN standard st ON st.person_name = e.person_name
                {summary_where}
                GROUP BY e.person_name, e.position, e.group_name
                """,
                detail_values + summary_values,
            ).fetchone()
            projects = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH filtered AS (
                        SELECT * FROM {source_table} {where}
                          AND project_name NOT LIKE '%、%' AND person_name = ?
                    ),
                    daily AS (
                        SELECT project_name, report_date, ROUND(SUM(hours), 2) AS day_hours
                        FROM filtered
                        GROUP BY project_name, report_date
                    ),
                    standard_daily AS (
                        SELECT project_name, report_date, ROUND(SUM(hours), 2) AS standard_day_hours
                        FROM standard_work_entries {where}
                          AND project_name NOT LIKE '%、%' AND person_name = ?
                        GROUP BY project_name, report_date
                    ),
                    actual_daily AS (
                        SELECT project_name, report_date, ROUND(SUM(hours), 2) AS actual_day_hours
                        FROM final_work_entries {where}
                          AND project_name NOT LIKE '%、%' AND person_name = ?
                        GROUP BY project_name, report_date
                    )
                     SELECT project_name, COUNT(*) AS day_count,
                            ROUND(SUM(day_hours), 2) AS total_hours,
                            ROUND(COALESCE((SELECT SUM(actual_day_hours) FROM actual_daily ad WHERE ad.project_name = daily.project_name), 0), 2) AS actual_hours,
                            ROUND(COALESCE((SELECT SUM(standard_day_hours) FROM standard_daily sd WHERE sd.project_name = daily.project_name), 0), 2) AS standard_hours,
                            ROUND(COALESCE((SELECT SUM(actual_day_hours) FROM actual_daily ad WHERE ad.project_name = daily.project_name), 0)
                                  - COALESCE((SELECT SUM(standard_day_hours) FROM standard_daily sd WHERE sd.project_name = daily.project_name), 0), 2) AS diff_hours,
                            MIN(report_date) AS start_date, MAX(report_date) AS end_date,
                            GROUP_CONCAT(report_date || ' ' || day_hours || 'h', '；') AS date_hours
                     FROM daily
                    GROUP BY project_name
                    ORDER BY total_hours DESC, project_name
                    """,
                    detail_values + detail_values + detail_values,
                 )
             )
            day_clauses = ["e.person_name = ?"]
            day_values = [person_name]
            allocation_clauses = ["f.person_name = ?", "f.project_name NOT LIKE '%、%'"]
            allocation_values = [person_name]
            if start:
                day_clauses.append("pds.work_date >= ?")
                day_values.append(start)
                allocation_clauses.append("f.report_date >= ?")
                allocation_values.append(start)
            if end:
                day_clauses.append("pds.work_date <= ?")
                day_values.append(end)
                allocation_clauses.append("f.report_date <= ?")
                allocation_values.append(end)
            days = rows_to_dicts(
                conn.execute(
                    f"""
                    WITH day_status AS (
                        SELECT pds.work_date AS report_date,
                               pds.final_expected_hours,
                               pds.allocated_hours,
                               pds.report_status,
                               pds.status_tags
                        FROM person_day_summary pds
                        JOIN employees e ON e.id = pds.employee_id
                        WHERE {' AND '.join(day_clauses)}
                    ),
                    allocation_daily AS (
                        SELECT f.report_date, f.project_name,
                               ROUND(SUM(f.hours), 2) AS project_hours,
                               GROUP_CONCAT(NULLIF(f.work_summary, ''), CHAR(10) || '---' || CHAR(10)) AS summaries
                        FROM final_work_entries f
                        WHERE {' AND '.join(allocation_clauses)}
                        GROUP BY f.report_date, f.project_name
                    ),
                    allocation_by_day AS (
                        SELECT report_date,
                               ROUND(SUM(project_hours), 2) AS total_hours,
                               GROUP_CONCAT(project_name || ' ' || project_hours || 'h', '；') AS project_name,
                               GROUP_CONCAT(NULLIF(summaries, ''), CHAR(10) || '---' || CHAR(10)) AS summaries
                        FROM allocation_daily
                        GROUP BY report_date
                    ),
                    standard_by_day AS (
                        SELECT f.report_date,
                               ROUND(SUM(f.hours), 2) AS standard_hours,
                               GROUP_CONCAT(f.project_name || ' ' || f.hours || 'h', '；') AS standard_project_name
                        FROM standard_work_entries f
                        WHERE {' AND '.join(allocation_clauses)}
                        GROUP BY f.report_date
                    )
                    SELECT ds.report_date,
                           COALESCE(ab.project_name, '-') AS project_name,
                           COALESCE(sb.standard_project_name, '-') AS standard_project_name,
                           ROUND(COALESCE(ds.final_expected_hours, 0), 2) AS final_expected_hours,
                           ROUND(COALESCE(ab.total_hours, 0), 2) AS total_hours,
                           ROUND(COALESCE(sb.standard_hours, 0), 2) AS standard_hours,
                           ds.report_status,
                           ds.status_tags,
                           COALESCE(ab.summaries, '') AS summaries
                    FROM day_status ds
                    LEFT JOIN allocation_by_day ab ON ab.report_date = ds.report_date
                    LEFT JOIN standard_by_day sb ON sb.report_date = ds.report_date
                    ORDER BY ds.report_date DESC
                    LIMIT 500
                    """,
                    day_values + allocation_values + allocation_values,
                )
            )
            anomaly_values = [person_name]
            anomaly_clauses = ["(target LIKE ? OR issue LIKE ?)"]
            anomaly_values = [f"%{person_name}%", f"%{person_name}%"]
            if start:
                anomaly_clauses.append("(work_date = '' OR work_date >= ?)")
                anomaly_values.append(start)
            if end:
                anomaly_clauses.append("(work_date = '' OR work_date <= ?)")
                anomaly_values.append(end)
            anomalies = rows_to_dicts(
                conn.execute(
                    f"""
                    SELECT created_at, work_date, location, issue, target, status
                    FROM anomalies
                    WHERE {' AND '.join(anomaly_clauses)}
                    ORDER BY COALESCE(work_date, created_at) DESC
                    LIMIT 20
                    """,
                    anomaly_values,
                )
            )
        summary_dict = dict(summary) if summary else {
            "person_name": person_name,
            "expected_hours": 0,
            "actual_hours": sum(float(row.get("total_hours") or 0) for row in projects),
            "missing_hours": 0,
            "standard_hours": sum(float(row.get("standard_hours") or 0) for row in projects),
            "expected_days": 0,
            "missing_days": 0,
            "anomaly_days": 0,
        }
        expected = float(summary_dict.get("expected_hours") or 0)
        actual = float(summary_dict.get("actual_hours") or 0)
        standard = float(summary_dict.get("standard_hours") or 0)
        summary_dict["diff_hours"] = round(actual - standard, 2)
        summary_dict["completion_rate"] = round(actual * 100 / expected, 1) if expected else 0
        summary_dict["project_count"] = len(projects)
        self.send_json({"ok": True, "person_name": person_name, "metric": metric, "summary": summary_dict, "projects": projects, "days": days, "anomalies": anomalies})

    def api_person_daily(self, query):
        where, values = query_filters(query)
        sql = f"""
            SELECT report_date, person_name, position, group_name, project_name,
                   ROUND(SUM(hours), 2) AS total_hours
                FROM final_work_entries
            {where} AND project_name NOT LIKE '%、%'
            GROUP BY report_date, person_name, position, group_name, project_name
            ORDER BY report_date DESC, person_name, total_hours DESC
            LIMIT 300
        """
        self.api_rows(sql, values)

    def api_project_progress(self, query):
        where, values = query_filters(query)
        semantic_where = where.replace("hours > 0", "1=1")
        sql = f"""
            SELECT report_date, project_name, work_type, COUNT(*) AS item_count,
                   GROUP_CONCAT(management_summary, CHAR(10) || '---' || CHAR(10)) AS summaries
            FROM semantic_analysis
            {semantic_where}
            GROUP BY report_date, project_name, work_type
            ORDER BY report_date DESC, project_name, item_count DESC
            LIMIT 300
        """
        self.api_rows(sql, values)

    def api_risks(self, query):
        where, values = query_filters(query)
        semantic_where = where.replace("hours > 0", "(risk_text != '' OR customer_action != '')")
        sql = f"""
            SELECT report_date, project_name, person_name, work_type,
                   risk_text, customer_action, followup_questions
            FROM semantic_analysis
            {semantic_where}
            ORDER BY report_date DESC, project_name, person_name
            LIMIT 300
        """
        self.api_rows(sql, values)

    def api_daily_analysis(self, query):
        with connect() as conn:
            rebuild_semantic_analysis(conn)
        where, values = query_filters(query)
        semantic_where = where.replace("hours > 0", "1=1")
        sql = f"""
            SELECT report_date, project_name, person_name, module_name, work_type, status, progress,
                   management_summary, risk_text, customer_action, next_action,
                   followup_questions, severity, analysis_source, analysis_model
            FROM semantic_analysis
            {semantic_where}
            ORDER BY report_date DESC, project_name, person_name
            LIMIT 500
        """
        self.api_rows(sql, values)

    def api_daily_review_items(self, query):
        params = parse_qs(query)
        start, end = date_range_from_query(query)
        clauses = [
            "pds.report_status = 'normal'",
            "COALESCE(pds.has_report, 0) = 1",
            "COALESCE(ra.raw_content, '') != ''",
        ]
        values = []
        if start:
            clauses.append("pds.work_date >= ?")
            values.append(start)
        if end:
            clauses.append("pds.work_date <= ?")
            values.append(end)
        person = params.get("person", [""])[0].strip()
        project = params.get("project", [""])[0].strip()
        status = params.get("status", ["needs"])[0].strip() or "needs"
        if person:
            clauses.append("COALESCE(e.person_name, '') LIKE ?")
            values.append(f"%{person}%")
        if project:
            clauses.append(
                """(
                    COALESCE(aa.project_names, '') LIKE ?
                    OR COALESCE(ra.raw_project_names, '') LIKE ?
                )"""
            )
            values.extend([f"%{project}%", f"%{project}%"])
        where = " AND ".join(clauses)
        sql = f"""
            WITH raw_distinct AS (
                SELECT employee_id, report_date,
                       TRIM(COALESCE(original_content, '')) AS original_content,
                       TRIM(COALESCE(original_project_name, '')) AS original_project_name,
                       TRIM(COALESCE(original_time_range, '')) AS original_time_range
                FROM raw_reports
                WHERE employee_id IS NOT NULL
                  AND COALESCE(report_date, '') != ''
                GROUP BY employee_id, report_date, original_content, original_project_name, original_time_range
            ),
            raw_agg AS (
                SELECT employee_id, report_date,
                       GROUP_CONCAT(NULLIF(original_content, ''), CHAR(10)) AS raw_content,
                       GROUP_CONCAT(DISTINCT NULLIF(original_project_name, '')) AS raw_project_names,
                       GROUP_CONCAT(DISTINCT NULLIF(original_time_range, '')) AS original_time_range
                FROM raw_distinct
                GROUP BY employee_id, report_date
            ),
            alloc_agg AS (
                SELECT wa.employee_id, wa.work_date,
                       GROUP_CONCAT(DISTINCT p.project_name) AS project_names,
                       ROUND(COALESCE(SUM(CASE WHEN wa.allocation_status = 'confirmed' THEN wa.allocated_hours ELSE 0 END), 0), 2) AS hours
                FROM work_allocations wa
                LEFT JOIN projects p ON p.id = wa.project_id
                WHERE COALESCE(wa.is_active, 1) = 1
                GROUP BY wa.employee_id, wa.work_date
            )
            SELECT -(100000000 + pds.id) AS id,
                   -(100000000 + pds.id) AS entry_id,
                   pds.id AS daily_summary_id,
                   pds.work_date AS report_date,
                   COALESCE(e.person_name, '') AS person_name,
                   COALESCE(e.position, '') AS position,
                   COALESCE(e.group_name, e.department, '') AS group_name,
                   COALESCE(
                       NULLIF(aa.project_names, ''),
                       NULLIF(ra.raw_project_names, ''),
                       '-'
                   ) AS project_name,
                   ROUND(COALESCE(aa.hours, pds.allocated_hours, 0), 2) AS hours,
                   COALESCE(ra.raw_content, '') AS work_summary,
                   '' AS output_content,
                   '' AS tomorrow_plan,
                   COALESCE(ra.raw_content, '') AS raw_content,
                   COALESCE(ra.raw_project_names, '') AS raw_title,
                   COALESCE(ra.original_time_range, '') AS original_time_range,
                   COALESCE(r.ai_work_type, '') AS ai_work_type,
                   COALESCE(r.ai_score, 0) AS ai_score,
                   COALESCE(r.ai_level, '') AS ai_level,
                   COALESCE(r.ai_problems, '') AS ai_problems,
                   COALESCE(r.ai_followup_question, '') AS ai_followup_question,
                   COALESCE(r.ai_summary, '') AS ai_summary,
                   COALESCE(r.ai_source, '') AS ai_source,
                   COALESCE(r.manual_work_type, '') AS manual_work_type,
                   COALESCE(r.manual_score, 0) AS manual_score,
                   COALESCE(r.manual_comment, '') AS manual_comment,
                   COALESCE(r.is_low_quality, 0) AS is_low_quality,
                   COALESCE(r.needs_followup, 0) AS needs_followup,
                   COALESCE(r.review_status, 'unreviewed') AS review_status
            FROM person_day_summary pds
            JOIN employees e ON e.id = pds.employee_id
            LEFT JOIN raw_agg ra ON ra.employee_id = pds.employee_id AND ra.report_date = pds.work_date
            LEFT JOIN alloc_agg aa ON aa.employee_id = pds.employee_id AND aa.work_date = pds.work_date
            LEFT JOIN daily_review_results r ON r.entry_id = -(100000000 + pds.id)
            WHERE {where}
            ORDER BY pds.work_date DESC, person_name, pds.id
        """

        def row_needs_review(row):
            score = int(row.get("manual_score") or row.get("ai_score") or 0)
            work_type = row.get("manual_work_type") or row.get("ai_work_type") or ""
            return (
                score == 0
                or score < 60
                or work_type == "无法判断"
                or int(row.get("is_low_quality") or 0) == 1
                or int(row.get("needs_followup") or 0) == 1
                or bool(row.get("ai_followup_question"))
            )

        def row_is_reviewed(row):
            return row.get("review_status") == "reviewed"

        def row_matches_status(row):
            score = int(row.get("manual_score") or row.get("ai_score") or 0)
            work_type = row.get("manual_work_type") or row.get("ai_work_type") or ""
            if status == "all":
                return True
            if status == "needs":
                return (not row_is_reviewed(row)) and row_needs_review(row)
            if status == "reviewed":
                return row_is_reviewed(row)
            if status == "unreviewed":
                return not row_is_reviewed(row)
            if status == "low_quality":
                return int(row.get("is_low_quality") or 0) == 1 or (score > 0 and score < 60)
            if status == "followup":
                return int(row.get("needs_followup") or 0) == 1 or bool(row.get("ai_followup_question"))
            if status == "unclear":
                return work_type == "无法判断"
            return True

        with connect() as conn:
            all_rows = rows_to_dicts(conn.execute(sql, values))
            missing_rows = [
                row for row in all_rows
                if not row.get("ai_summary")
                and not row.get("ai_work_type")
                and not row.get("manual_work_type")
                and int(row.get("manual_score") or row.get("ai_score") or 0) == 0
            ]
            if missing_rows:
                for row in missing_rows:
                    upsert_daily_review_ai(conn, row, fallback_daily_review(row))
                conn.commit()
                all_rows = rows_to_dicts(conn.execute(sql, values))
        work_type_filter = params.get("work_type", [""])[0].strip()
        if work_type_filter:
            all_rows = [
                row for row in all_rows
                if (row.get("manual_work_type") or row.get("ai_work_type") or "") == work_type_filter
            ]
        rows = [row for row in all_rows if row_matches_status(row)]
        rows.sort(
            key=lambda row: (
                0 if row_needs_review(row) else 1,
                str(row.get("report_date") or ""),
                str(row.get("person_name") or ""),
                int(row.get("entry_id") or 0),
            ),
            reverse=False,
        )
        rows.sort(key=lambda row: str(row.get("report_date") or ""), reverse=True)
        analyzed = sum(1 for row in all_rows if int(row.get("manual_score") or row.get("ai_score") or 0) > 0 or row.get("ai_summary"))
        low_quality = 0
        unclear = 0
        categories = {}
        for row in all_rows:
            score = int(row.get("manual_score") or row.get("ai_score") or 0)
            work_type = row.get("manual_work_type") or row.get("ai_work_type") or "未分析"
            categories[work_type] = categories.get(work_type, 0) + 1
            if row.get("is_low_quality") or (score > 0 and score < 60):
                low_quality += 1
            if work_type == "无法判断":
                unclear += 1
        followup = sum(1 for row in all_rows if row.get("needs_followup") or row.get("ai_followup_question"))
        scored = [int(row.get("manual_score") or row.get("ai_score") or 0) for row in all_rows if int(row.get("manual_score") or row.get("ai_score") or 0) > 0]
        summary = {
            "total": len(all_rows),
            "displayed": len(rows),
            "analyzed": analyzed,
            "unreviewed": sum(1 for row in all_rows if not row_is_reviewed(row)),
            "needs_review": sum(1 for row in all_rows if (not row_is_reviewed(row)) and row_needs_review(row)),
            "low_quality": low_quality,
            "unclear": unclear,
            "followup": followup,
            "avg_score": round(sum(scored) / len(scored), 1) if scored else 0,
            "categories": categories,
        }
        self.send_json({"ok": True, "summary": summary, "rows": rows, "all_rows": all_rows, "work_types": REVIEW_WORK_TYPES})
    def api_daily_review_ai_suggest(self):
        payload = self.read_json()
        entry_ids = [int(value) for value in payload.get("entry_ids", []) if str(value).lstrip("-").isdigit()]
        if not entry_ids:
            return self.send_json({"ok": False, "error": "请选择需要 AI 预判的日报"}, status=400)
        entry_ids = entry_ids[:200]
        config = load_ai_config()
        processed = 0
        errors = []
        with connect() as conn:
            rows = []
            summary_ids = [abs(value) - DAILY_REVIEW_PDS_OFFSET for value in entry_ids if abs(value) > DAILY_REVIEW_PDS_OFFSET]
            raw_ids = [abs(value) for value in entry_ids if abs(value) <= DAILY_REVIEW_PDS_OFFSET]
            if summary_ids:
                placeholders = ",".join("?" for _ in summary_ids)
                rows.extend(rows_to_dicts(
                    conn.execute(
                        f"""
                        WITH raw_distinct AS (
                            SELECT employee_id, report_date,
                                   TRIM(COALESCE(original_content, '')) AS original_content,
                                   TRIM(COALESCE(original_project_name, '')) AS original_project_name
                            FROM raw_reports
                            WHERE employee_id IS NOT NULL
                              AND COALESCE(report_date, '') != ''
                            GROUP BY employee_id, report_date, original_content, original_project_name
                        ),
                        raw_agg AS (
                            SELECT employee_id, report_date,
                                   GROUP_CONCAT(NULLIF(original_content, ''), CHAR(10)) AS raw_content,
                                   GROUP_CONCAT(DISTINCT NULLIF(original_project_name, '')) AS raw_project_names
                            FROM raw_distinct
                            GROUP BY employee_id, report_date
                        ),
                        alloc_agg AS (
                            SELECT wa.employee_id, wa.work_date,
                                   GROUP_CONCAT(DISTINCT p.project_name) AS project_names,
                                   ROUND(COALESCE(SUM(CASE WHEN wa.allocation_status = 'confirmed' THEN wa.allocated_hours ELSE 0 END), 0), 2) AS hours
                            FROM work_allocations wa
                            LEFT JOIN projects p ON p.id = wa.project_id
                            WHERE COALESCE(wa.is_active, 1) = 1
                            GROUP BY wa.employee_id, wa.work_date
                        )
                        SELECT -(100000000 + pds.id) AS id, '' AS content_hash, pds.work_date AS report_date,
                               COALESCE(e.person_name, '') AS person_name,
                               COALESCE(e.position, '') AS position,
                               COALESCE(e.group_name, e.department, '') AS group_name,
                               COALESCE(NULLIF(aa.project_names, ''), NULLIF(ra.raw_project_names, ''), '') AS project_name,
                               ROUND(COALESCE(aa.hours, pds.allocated_hours, 0), 2) AS hours,
                               COALESCE(ra.raw_content, '') AS work_summary,
                               '' AS output_content,
                               '' AS tomorrow_plan,
                               COALESCE(ra.raw_content, '') AS raw_content
                        FROM person_day_summary pds
                        JOIN employees e ON e.id = pds.employee_id
                        LEFT JOIN raw_agg ra ON ra.employee_id = pds.employee_id AND ra.report_date = pds.work_date
                        LEFT JOIN alloc_agg aa ON aa.employee_id = pds.employee_id AND aa.work_date = pds.work_date
                        WHERE pds.id IN ({placeholders})
                        ORDER BY pds.work_date DESC, person_name, project_name
                        """,
                        summary_ids,
                    )
                ))
            if raw_ids:
                placeholders = ",".join("?" for _ in raw_ids)
                rows.extend(rows_to_dicts(
                    conn.execute(
                        f"""
                        SELECT -rr.id AS id, rr.source_hash AS content_hash, rr.report_date,
                               COALESCE(e.person_name, rr.employee_name, '') AS person_name,
                               COALESCE(e.position, '') AS position,
                               COALESCE(e.group_name, e.department, '') AS group_name,
                               COALESCE(
                                   NULLIF(GROUP_CONCAT(DISTINCT p.project_name), ''),
                                   NULLIF(rr.original_project_name, ''),
                                   ''
                               ) AS project_name,
                               ROUND(COALESCE(SUM(
                                   CASE
                                       WHEN COALESCE(wa.is_active, 1) = 1
                                        AND COALESCE(wa.allocation_status, '') = 'confirmed'
                                       THEN wa.allocated_hours
                                       ELSE 0
                                   END
                               ), 0), 2) AS hours,
                               COALESCE(rr.original_content, '') AS work_summary,
                               '' AS output_content,
                               '' AS tomorrow_plan,
                               COALESCE(rr.original_content, '') AS raw_content
                        FROM raw_reports rr
                        LEFT JOIN employees e ON e.id = rr.employee_id
                        LEFT JOIN work_allocations wa ON wa.raw_report_id = rr.id
                        LEFT JOIN projects p ON p.id = wa.project_id
                        WHERE rr.id IN ({placeholders})
                        GROUP BY rr.id
                        ORDER BY rr.report_date DESC, person_name, project_name
                        """,
                        raw_ids,
                    )
                ))
            for row in rows:
                try:
                    result = analyze_daily_review_ai(row, config) if config.get("enabled") else fallback_daily_review(row)
                except Exception as exc:
                    result = fallback_daily_review(row)
                    if len(errors) < 5:
                        errors.append(f"{row.get('report_date')} {row.get('person_name')}: {exc}")
                upsert_daily_review_ai(conn, row, result)
                processed += 1
        self.send_json({"ok": True, "processed": processed, "errors": errors})

    def api_daily_review_save(self):
        payload = self.read_json()
        rows = payload.get("rows") or []
        if not isinstance(rows, list):
            return self.send_json({"ok": False, "error": "批改数据格式不正确"}, status=400)
        saved = 0
        with connect() as conn:
            for item in rows:
                if isinstance(item, dict):
                    saved += save_daily_review_manual(conn, item)
        self.send_json({"ok": True, "saved": saved})

    def api_ai_analyze_date(self):
        payload = self.read_json()
        report_date = str(payload.get("date") or "").strip()
        if not report_date:
            with connect() as conn:
                report_date = latest_report_date(conn)
        if not report_date:
            return self.send_json({"ok": False, "error": "没有可分析的日期"}, status=400)
        result = analyze_rows_with_ai(date=report_date, missing_only=bool(payload.get("missing_only", True)))
        self.send_json(result)

    def api_ai_analyze_missing(self):
        result = analyze_rows_with_ai(date="", missing_only=True)
        self.send_json(result)

    def api_ai_manual_package(self, query):
        params = parse_qs(query)
        report_date = params.get("date", [""])[0]
        if not report_date and params.get("scope", [""])[0] == "date":
            with connect() as conn:
                report_date = latest_report_date(conn)
        text = manual_ai_package_text(date=report_date, missing_only=True)
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", "attachment; filename=ai_analysis_package.txt")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def api_ai_manual_import(self):
        payload = self.read_json()
        text = str(payload.get("text") or "").strip()
        if not text:
            return self.send_json({"ok": False, "error": "请先粘贴 AI 返回的 JSON"}, status=400)
        result = import_manual_ai_results(text)
        self.send_json(result)

    def api_split_items(self, query):
        params = parse_qs(query)
        report_date = params.get("date", [""])[0]
        where = "WHERE hours > 0 AND project_name LIKE '%、%'"
        values = []
        if report_date:
            where += " AND report_date = ?"
            values.append(report_date)
        sql = f"""
            SELECT id, report_date, person_name, position, group_name, project_name,
                   start_time, end_time, hours
                FROM final_work_entries
            {where}
            ORDER BY report_date DESC, person_name, project_name
        """
        self.api_rows(sql, values)

    def api_work_calendar(self, query):
        params = parse_qs(query)
        start = params.get("start", [""])[0].strip()
        end = params.get("end", [""])[0].strip()
        where = "WHERE 1=1"
        values = []
        if start:
            where += " AND work_date >= ?"
            values.append(start)
        if end:
            where += " AND work_date <= ?"
            values.append(end)
        with connect() as conn:
            rows = rows_to_dicts(
                conn.execute(
                    f"""
                    SELECT work_date, calendar_type, is_workday, base_expected_hours,
                           source_type, holiday_name, remark, updated_at
                    FROM work_calendar
                    {where}
                    ORDER BY work_date
                    """,
                    values,
                )
            )
            summary_rows = conn.execute(
                """
                SELECT calendar_type, is_workday, base_expected_hours, COUNT(*) AS count
                FROM work_calendar
                GROUP BY calendar_type, is_workday, base_expected_hours
                ORDER BY calendar_type
                """
            ).fetchall()
        summary = {
            "extra_workday_count": 0,
            "rest_day_count": 0,
            "manual_count": 0,
            "total_special_count": len(rows),
            "groups": [dict(row) for row in summary_rows],
        }
        for item in summary_rows:
            if item["calendar_type"] == "company_extra_workday" and int(item["is_workday"]) == 1 and float(item["base_expected_hours"] or 0) == 8:
                summary["extra_workday_count"] = item["count"]
            if item["calendar_type"] == "company_rest_day" and int(item["is_workday"]) == 0 and float(item["base_expected_hours"] or 0) == 0:
                summary["rest_day_count"] = item["count"]
            if str(item["calendar_type"] or "").startswith(("manual", "admin")):
                summary["manual_count"] += item["count"]
        self.send_json(
            {
                "ok": True,
                "rules": {
                    "default_workday": "周一至周五为工作日，基础应填8小时",
                    "default_rest_day": "周六、周日为非工作日，基础应填0小时",
                    "special_priority": "work_calendar 特殊日期优先于默认星期规则",
                },
                "summary": summary,
                "rows": rows,
            }
        )

    def api_data_quality(self):
        with connect() as conn:
            checks = [
                {
                    "key": "pending_allocations",
                    "name": "待确认工时分配",
                    "severity": "warning",
                    "count": conn.execute(
                        """
                        SELECT COUNT(*) FROM work_allocations
                        WHERE COALESCE(is_active, 1) = 1
                          AND allocation_status <> 'confirmed'
                        """
                    ).fetchone()[0],
                    "action": "在日报处理中确认分配后才进入看板统计",
                },
                {
                    "key": "pending_in_final_view",
                    "name": "看板视图误含待确认分配",
                    "severity": "error",
                    "count": conn.execute(
                        """
                        SELECT COUNT(*) FROM final_work_entries
                        WHERE approval_status <> 'confirmed'
                        """
                    ).fetchone()[0],
                    "action": "重建看板视图",
                },
                {
                    "key": "orphan_allocations",
                    "name": "孤立工时分配",
                    "severity": "error",
                    "count": conn.execute(
                        """
                        SELECT COUNT(*)
                        FROM work_allocations wa
                        LEFT JOIN employees e ON e.id = wa.employee_id
                        LEFT JOIN projects p ON p.id = wa.project_id
                        LEFT JOIN raw_reports rr ON rr.id = wa.raw_report_id
                        WHERE COALESCE(wa.is_active, 1) = 1
                          AND (
                            e.id IS NULL OR p.id IS NULL
                            OR (wa.raw_report_id IS NOT NULL AND rr.id IS NULL)
                          )
                        """
                    ).fetchone()[0],
                    "action": "核对批次删除和基础档案",
                },
                {
                    "key": "raw_without_allocation",
                    "name": "原始日报未生成真实工时",
                    "severity": "error",
                    "count": conn.execute(
                        """
                        SELECT COUNT(*)
                        FROM raw_reports rr
                        WHERE NOT EXISTS (
                            SELECT 1
                            FROM work_allocations wa
                            WHERE wa.employee_id = rr.employee_id
                              AND wa.work_date = rr.report_date
                              AND COALESCE(wa.is_active, 1) = 1
                              AND COALESCE(wa.allocated_hours, 0) > 0
                        )
                          AND COALESCE(rr.resolution_status, 'pending') != 'ignored'
                        """
                    ).fetchone()[0],
                    "action": "进入日报处理修正时间或项目，或确认当天已有有效工时",
                },
                {
                    "key": "confirmed_without_standard",
                    "name": "真实工时未生成标准工时",
                    "severity": "error",
                    "count": conn.execute(
                        """
                        SELECT COUNT(*)
                        FROM work_allocations wa
                        JOIN person_day_summary pds
                          ON pds.employee_id = wa.employee_id
                         AND pds.work_date = wa.work_date
                        LEFT JOIN standard_work_allocations swa
                          ON swa.source_allocation_id = wa.id
                        WHERE COALESCE(wa.is_active, 1) = 1
                          AND wa.allocation_status = 'confirmed'
                          AND wa.allocated_hours > 0
                          AND pds.final_expected_hours > 0
                          AND swa.id IS NULL
                        """
                    ).fetchone()[0],
                    "action": "重算标准工时分摊",
                },
                {
                    "key": "orphan_batch_refs",
                    "name": "批次删除后残留引用",
                    "severity": "error",
                    "count": conn.execute(
                        """
                        SELECT
                          (SELECT COUNT(*) FROM raw_reports rr LEFT JOIN import_batches ib ON ib.id = rr.import_batch_id WHERE rr.import_batch_id IS NOT NULL AND ib.id IS NULL)
                          +
                          (SELECT COUNT(*) FROM work_allocations wa LEFT JOIN import_batches ib ON ib.id = wa.import_batch_id WHERE wa.import_batch_id IS NOT NULL AND ib.id IS NULL)
                          +
                          (SELECT COUNT(*) FROM anomalies a LEFT JOIN import_batches ib ON ib.id = a.batch_id WHERE a.batch_id IS NOT NULL AND ib.id IS NULL)
                        """
                    ).fetchone()[0],
                    "action": "核查批次删除逻辑并清理残留派生数据",
                },
                {
                    "key": "standard_mismatch",
                    "name": "标准工时分摊不一致",
                    "severity": "warning",
                    "count": conn.execute(
                        """
                        SELECT COUNT(*) FROM (
                            SELECT pds.employee_id, pds.work_date
                            FROM person_day_summary pds
                            JOIN standard_work_allocations swa
                              ON swa.employee_id = pds.employee_id
                             AND swa.work_date = pds.work_date
                            JOIN work_allocations wa ON wa.id = swa.source_allocation_id
                            WHERE COALESCE(wa.is_active, 1) = 1
                              AND wa.allocation_status = 'confirmed'
                            GROUP BY pds.employee_id, pds.work_date
                            HAVING ABS(SUM(swa.standard_hours) - MAX(pds.final_expected_hours)) > 0.05
                        )
                        """
                    ).fetchone()[0],
                    "action": "重算标准工时分摊",
                },
                {
                    "key": "legacy_shortage_anomalies",
                    "name": "旧少于8小时异常记录",
                    "severity": "warning",
                    "count": conn.execute(
                        "SELECT COUNT(*) FROM anomalies WHERE issue LIKE '当日工时少于 8 小时:%'"
                    ).fetchone()[0],
                    "action": "清理旧口径异常记录",
                },
            ]
        self.send_json({"ok": True, "checks": checks})

    def api_data_quality_repair(self):
        with connect() as conn:
            legacy_deleted = conn.execute(
                "DELETE FROM anomalies WHERE issue LIKE '当日工时少于 8 小时:%'"
            ).rowcount
            rebuild_person_day_summary(conn)
            rebuild_standard_work_allocations(conn)
            rebuild_final_work_entries_view(conn)
            conn.commit()
        self.send_json({"ok": True, "legacy_shortage_anomalies_deleted": legacy_deleted})

    def api_attendance_list(self, query):
        params = parse_qs(query)
        start = params.get("start", [""])[0].strip()
        end = params.get("end", [""])[0].strip()
        person = params.get("person", [""])[0].strip()
        exception_type = params.get("type", [""])[0].strip()
        clauses = ["COALESCE(lr.is_active, 1) = 1"]
        values = []
        if start:
            clauses.append("COALESCE(lr.work_date, lr.report_date) >= ?")
            values.append(start)
        if end:
            clauses.append("COALESCE(lr.work_date, lr.report_date) <= ?")
            values.append(end)
        if person:
            clauses.append("COALESCE(e.person_name, lr.person_name) LIKE ?")
            values.append(f"%{person}%")
        if exception_type:
            clauses.append("lr.exception_type = ?")
            values.append(exception_type)
        where = " AND ".join(clauses)
        with connect() as conn:
            rows = rows_to_dicts(
                conn.execute(
                    f"""
                    SELECT lr.id,
                           COALESCE(lr.work_date, lr.report_date) AS work_date,
                           COALESCE(e.person_name, lr.person_name) AS person_name,
                           e.department,
                           e.position,
                           lr.exception_type,
                           ROUND(COALESCE(lr.hours, 0), 2) AS hours,
                           lr.reason,
                           lr.remark,
                           lr.updated_at
                    FROM leave_records lr
                    LEFT JOIN employees e ON e.id = lr.employee_id
                    WHERE {where}
                    ORDER BY work_date DESC, person_name, lr.id DESC
                    LIMIT 500
                    """,
                    values,
                )
            )
            summary = rows_to_dicts(
                conn.execute(
                    f"""
                    SELECT lr.exception_type, COUNT(*) AS count, ROUND(COALESCE(SUM(lr.hours), 0), 2) AS hours
                    FROM leave_records lr
                    LEFT JOIN employees e ON e.id = lr.employee_id
                    WHERE {where}
                    GROUP BY lr.exception_type
                    ORDER BY lr.exception_type
                    """,
                    values,
                )
            )
        self.send_json({"ok": True, "rows": rows, "summary": summary})

    def api_attendance_exceptions(self, query):
        params = parse_qs(query)
        start = params.get("start", [""])[0].strip()
        end = params.get("end", [""])[0].strip()
        person = params.get("person", [""])[0].strip()
        exception_type = params.get("type", [""])[0].strip()
        pds_exception_types = {
            "missing_report",
            "pending_import",
            "pending_split",
            "unmatched_project",
            "invalid_time",
            "non_workday_report",
        }
        pds_clauses = [
            "(pds.report_status IN ("
            "'missing_report', 'pending_import', 'pending_split', "
            "'unmatched_project', 'invalid_time', 'non_workday_report'"
            ") "
            "OR pds.status_tags LIKE '%non_workday_report%')"
        ]
        leave_clauses = ["COALESCE(lr.is_active, 1) = 1"]
        pds_values = []
        leave_values = []
        if start:
            pds_clauses.append("pds.work_date >= ?")
            pds_values.append(start)
            leave_clauses.append("COALESCE(lr.work_date, lr.report_date) >= ?")
            leave_values.append(start)
        if end:
            pds_clauses.append("pds.work_date <= ?")
            pds_values.append(end)
            leave_clauses.append("COALESCE(lr.work_date, lr.report_date) <= ?")
            leave_values.append(end)
        if person:
            pds_clauses.append("e.person_name LIKE ?")
            pds_values.append(f"%{person}%")
            leave_clauses.append("COALESCE(e.person_name, lr.person_name) LIKE ?")
            leave_values.append(f"%{person}%")
        if exception_type:
            if exception_type in pds_exception_types:
                if exception_type == "non_workday_report":
                    pds_clauses.append("(pds.report_status = ? OR pds.status_tags LIKE ?)")
                    pds_values.extend([exception_type, "%non_workday_report%"])
                else:
                    pds_clauses.append("pds.report_status = ?")
                    pds_values.append(exception_type)
                leave_clauses.append("1=0")
            else:
                pds_clauses.append("1=0")
                leave_clauses.append("lr.exception_type = ?")
                leave_values.append(exception_type)
        with connect() as conn:
            if start or end:
                ensure_person_day_summary(conn, start or end, end or start)
            rows = rows_to_dicts(
                conn.execute(
                    f"""
                    SELECT *
                    FROM (
                        SELECT pds.id,
                               pds.work_date,
                               e.person_name,
                               e.department,
                               e.position,
                               pds.report_status AS exception_type,
                                ROUND(CASE
                                    WHEN pds.report_status = 'pending_split' THEN pds.allocated_hours
                                    WHEN pds.report_status = 'non_workday_report' OR pds.status_tags LIKE '%non_workday_report%' THEN pds.allocated_hours
                                    ELSE pds.final_expected_hours
                                END, 2) AS hours,
                                CASE
                                    WHEN pds.report_status = 'missing_report' THEN '应填未填日报'
                                    WHEN pds.report_status = 'pending_import' THEN '日报尚未导入'
                                    WHEN pds.report_status = 'pending_split' THEN '项目工时分配待确认'
                                    WHEN pds.report_status = 'unmatched_project' THEN '项目未匹配'
                                    WHEN pds.report_status = 'invalid_time' THEN '时间异常'
                                    WHEN pds.report_status = 'non_workday_report' OR pds.status_tags LIKE '%non_workday_report%' THEN '非工作日有日报'
                                    ELSE pds.report_status
                                END AS reason,
                               pds.status_tags AS remark,
                               pds.updated_at
                        FROM person_day_summary pds
                        JOIN employees e ON e.id = pds.employee_id
                        WHERE {' AND '.join(pds_clauses)}
                        UNION ALL
                        SELECT lr.id,
                               COALESCE(lr.work_date, lr.report_date) AS work_date,
                               COALESCE(e.person_name, lr.person_name) AS person_name,
                               e.department,
                               e.position,
                               lr.exception_type,
                               ROUND(COALESCE(lr.hours, 0), 2) AS hours,
                               lr.reason,
                               lr.remark,
                               lr.updated_at
                        FROM leave_records lr
                        LEFT JOIN employees e ON e.id = lr.employee_id
                        WHERE {' AND '.join(leave_clauses)}
                    )
                    ORDER BY work_date DESC, person_name, exception_type
                    LIMIT 500
                    """,
                    pds_values + leave_values,
                )
            )
        self.send_json({"ok": True, "rows": rows})

    def api_save_work_calendar(self):
        payload = self.read_json()
        work_date = str(payload.get("work_date") or "").strip()
        if not work_date:
            return self.send_json({"ok": False, "error": "缺少日期"}, status=400)
        try:
            datetime.strptime(work_date, "%Y-%m-%d")
        except ValueError:
            return self.send_json({"ok": False, "error": "日期格式应为 YYYY-MM-DD"}, status=400)
        is_workday = 1 if int(payload.get("is_workday", 0) or 0) else 0
        base_expected_hours = float(payload.get("base_expected_hours", 8 if is_workday else 0) or 0)
        calendar_type = str(payload.get("calendar_type") or ("manual_workday" if is_workday else "manual_rest_day")).strip()
        remark = str(payload.get("remark") or "系统设置手动维护").strip()
        now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
        with connect() as conn:
            conn.execute(
                """
                INSERT INTO work_calendar (
                    work_date, calendar_type, is_workday, base_expected_hours,
                    source_type, holiday_name, remark, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'manual_override', '', ?, ?, ?)
                ON CONFLICT(work_date) DO UPDATE SET
                    calendar_type = excluded.calendar_type,
                    is_workday = excluded.is_workday,
                    base_expected_hours = excluded.base_expected_hours,
                    source_type = 'manual_override',
                    remark = excluded.remark,
                    updated_at = excluded.updated_at
                """,
                (work_date, calendar_type, is_workday, base_expected_hours, remark, now, now),
            )
            rebuild_person_day_summary(conn, start_date=work_date, end_date=work_date)
            calendar = calendar_for_date(conn, work_date)
        self.send_json({"ok": True, "calendar": calendar})

    def api_split_log(self):
        payload = self.read_json()
        allocation_id = int(payload.get("id") or 0)
        splits = payload.get("splits") or []
        if not allocation_id or not splits:
            return self.send_json({"ok": False, "error": "缺少待拆分记录或拆分项目"}, status=400)

        with connect() as conn:
            aliases = project_alias_lookup(conn)
            cleaned = []
            for item in splits:
                project = normalize_project_name(item.get("project_name", ""), aliases)
                hours = float(item.get("hours") or 0)
                if not project or hours <= 0:
                    return self.send_json({"ok": False, "error": "拆分项目和工时必须填写，且工时大于 0"}, status=400)
                if "、" in project:
                    return self.send_json({"ok": False, "error": "拆分后的项目仍包含多个项目，请继续拆成单项目"}, status=400)
                cleaned.append({"project_name": project, "hours": round(hours, 2)})

            row = conn.execute("SELECT * FROM final_work_entries WHERE id = ?", (allocation_id,)).fetchone()
            if not row:
                return self.send_json({"ok": False, "error": "待拆分记录不存在"}, status=404)
            original_hours = round(float(row["hours"] or 0), 2)
            split_hours = round(sum(item["hours"] for item in cleaned), 2)
            if abs(split_hours - original_hours) > 0.01:
                return self.send_json(
                    {"ok": False, "error": f"拆分工时合计 {split_hours} 必须等于原工时 {original_hours}"},
                    status=400,
                )

            reason = str(payload.get("reason") or "人工拆分组合项目").strip()
            adjust_work_allocation(conn, allocation_id, cleaned[0]["hours"], cleaned[0]["project_name"], reason, "system")
            base = conn.execute("SELECT * FROM work_allocations WHERE id = ?", (allocation_id,)).fetchone()
            now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
            for item in cleaned[1:]:
                upsert_project(conn, item["project_name"], row["project_type"])
                project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (item["project_name"],)).fetchone()
                validate_day_hours(conn, base["employee_id"], base["work_date"], item["hours"])
                conn.execute(
                    """
                INSERT INTO work_allocations (
                        import_batch_id, raw_report_id, employee_id, project_id, work_date, allocated_hours,
                        allocation_method, allocation_status, is_manual, confirmed_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'manual', 'confirmed', 1, ?, ?, ?)
                    """,
                    (
                        base["import_batch_id"],
                        base["raw_report_id"],
                        base["employee_id"],
                        project["id"],
                        base["work_date"],
                        item["hours"],
                        now,
                        now,
                        now,
                    ),
                )
                new_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
                adjust_work_allocation(conn, new_id, item["hours"], item["project_name"], reason, "system")
            mark_related_anomalies(conn, base["employee_id"], base["work_date"], "resolved", reason)
            cancel_confirmation_for_day(conn, base["employee_id"], base["work_date"], reason)
            rebuild_person_day_summary(conn, employee_ids=[base["employee_id"]], start_date=base["work_date"], end_date=base["work_date"])
        self.send_json({"ok": True, "count": len(cleaned), "hours": split_hours})

    def api_confirm_allocation(self):
        payload = self.read_json()
        employee_id = int(payload.get("employee_id") or 0)
        work_date = str(payload.get("date") or payload.get("work_date") or "").strip()
        reason = str(payload.get("reason") or "").strip() or "确认系统默认分配"
        if not employee_id or not work_date:
            return self.send_json({"ok": False, "error": "缺少人员或日期"}, status=400)
        with connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM work_allocations
                WHERE employee_id = ?
                  AND work_date = ?
                  AND COALESCE(is_active, 1) = 1
                  AND (allocation_status != 'confirmed' OR allocation_method = 'average')
                """,
                (employee_id, work_date),
            ).fetchall()
            if not rows:
                return self.send_json({"ok": False, "error": "没有需要确认的系统默认分配"}, status=400)
            now = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
            for row in rows:
                conn.execute(
                    """
                    UPDATE work_allocations
                    SET allocation_method = CASE WHEN allocation_method = 'average' THEN 'confirmed_average' ELSE allocation_method END,
                        allocation_status = 'confirmed',
                        confirmed_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (now, now, row["id"]),
                )
                conn.execute(
                    """
                    INSERT INTO adjustment_history (
                        allocation_id, raw_report_id, employee_id, work_date, project_id,
                        old_hours, new_hours, adjustment_reason, operator, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'system', ?)
                    """,
                    (
                        row["id"],
                        row["raw_report_id"],
                        row["employee_id"],
                        row["work_date"],
                        row["project_id"],
                        row["allocated_hours"],
                        row["allocated_hours"],
                        reason,
                        now,
                    ),
                )
            mark_related_anomalies(conn, employee_id, work_date, "resolved", reason)
            rebuild_person_day_summary(conn, employee_ids=[employee_id], start_date=work_date, end_date=work_date)
        self.send_json({"ok": True, "confirmed": len(rows)})

    def api_adjust_allocation(self):
        payload = self.read_json()
        allocation_id = int(payload.get("allocation_id") or payload.get("id") or 0)
        if not allocation_id:
            return self.send_json({"ok": False, "error": "缺少工时分配记录ID"}, status=400)
        reason = str(payload.get("reason") or "").strip()
        operator = str(payload.get("operator") or "system").strip()
        new_hours = payload.get("hours", payload.get("new_hours"))
        new_project = str(payload.get("project_name") or payload.get("new_project_name") or "").strip() or None
        with connect() as conn:
            result = adjust_work_allocation(conn, allocation_id, new_hours, new_project, reason, operator)
            row = conn.execute("SELECT employee_id, work_date FROM work_allocations WHERE id = ?", (allocation_id,)).fetchone()
            if row:
                cancel_confirmation_for_day(conn, row["employee_id"], row["work_date"], reason or "调整工时分配")
                rebuild_person_day_summary(conn, employee_ids=[row["employee_id"]], start_date=row["work_date"], end_date=row["work_date"])
        self.send_json({"ok": True, **result})

    def api_save_leave(self):
        payload = self.read_json()
        report_date = str(payload.get("report_date") or "").strip()
        person_name = str(payload.get("person_name") or "").strip()
        reason = str(payload.get("reason") or "请假").strip() or "请假"
        action = str(payload.get("action") or "save").strip()
        exception_type = str(payload.get("exception_type") or payload.get("type") or "full_day_leave").strip()
        remark = str(payload.get("remark") or "").strip()
        source_import_batch_id = int(payload.get("source_import_batch_id") or 0) or None
        source_raw_report_id = int(payload.get("source_raw_report_id") or 0) or None
        source_type = str(payload.get("source_type") or "").strip() or ("daily_action" if source_import_batch_id or source_raw_report_id else "manual")
        hours_value = payload.get("hours")
        hours = None if hours_value in (None, "") else float(hours_value)
        if not report_date or not person_name:
            return self.send_json({"ok": False, "error": "缺少日期或人员"}, status=400)
        with connect() as conn:
            try:
                employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
                if action == "cancel" or exception_type == "cancel":
                    deleted = delete_leave_record(conn, report_date, person_name)
                    if employee:
                        cancel_confirmation_for_day(conn, employee["id"], report_date, reason or "取消特殊考勤")
                        rebuild_person_day_summary(conn, employee_ids=[employee["id"]], start_date=report_date, end_date=report_date)
                    attendance = attendance_for_date(conn, report_date)
                    return self.send_json({"ok": True, "deleted": deleted, "date": report_date, "attendance": attendance})
                upsert_leave_record(
                    conn,
                    report_date,
                    person_name,
                    reason,
                    exception_type,
                    hours,
                    source_import_batch_id=source_import_batch_id,
                    source_raw_report_id=source_raw_report_id,
                    source_type=source_type,
                    remark=remark,
                )
            except ValueError as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=400)
            clear_missing_anomaly(conn, report_date, person_name)
            attendance = attendance_for_date(conn, report_date)
        self.send_json({"ok": True, "date": report_date, "attendance": attendance})

    def api_delete_leave(self, query):
        params = parse_qs(query)
        record_id = int(params.get("id", ["0"])[0] or 0)
        report_date = params.get("date", [""])[0].strip()
        person_name = params.get("person", [""])[0].strip()
        if not record_id and (not report_date or not person_name):
            return self.send_json({"ok": False, "error": "缺少日期或人员"}, status=400)
        with connect() as conn:
            if record_id:
                row = conn.execute(
                    """
                    SELECT id, employee_id, person_name, COALESCE(work_date, report_date) AS work_date
                    FROM leave_records
                    WHERE id = ? AND COALESCE(is_active, 1) = 1
                    """,
                    (record_id,),
                ).fetchone()
                if not row:
                    return self.send_json({"ok": False, "error": "特殊考勤记录不存在"}, status=404)
                deleted = conn.execute(
                    """
                    UPDATE leave_records
                    SET is_active = 0,
                        remark = CASE
                            WHEN COALESCE(remark, '') = '' THEN '人工删除特殊考勤'
                            ELSE remark || '；人工删除特殊考勤'
                        END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"), record_id),
                ).rowcount
                employee_id = row["employee_id"]
                if not employee_id:
                    employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (row["person_name"],)).fetchone()
                    employee_id = employee["id"] if employee else None
                if employee_id:
                    rebuild_person_day_summary(conn, employee_ids=[employee_id], start_date=row["work_date"], end_date=row["work_date"])
                report_date = row["work_date"]
            else:
                deleted = delete_leave_record(conn, report_date, person_name)
            attendance = attendance_for_date(conn, report_date)
        self.send_json({"ok": True, "deleted": deleted, "date": report_date, "attendance": attendance})

    def api_employees(self, query):
        params = parse_qs(query)
        include_inactive = params.get("include_inactive", ["0"])[0] == "1"
        where = "" if include_inactive else "WHERE active = 1"
        sql = f"""
            SELECT e.id, e.person_name, e.employee_status, e.department, e.position, e.group_name,
                   e.phone, e.office_location, e.hire_date, e.resignation_date, e.birth_date,
                   e.needs_daily_report, e.active, e.updated_at,
                   ROUND(COALESCE(SUM(w.hours), 0), 2) AS total_hours,
                   ROUND(COALESCE(SUM(w.hours), 0) / 8.0, 2) AS total_days,
                   COUNT(DISTINCT CASE WHEN w.project_name != '' THEN w.project_name END) AS project_count,
                   MAX(w.report_date) AS last_report_date
            FROM employees e
            LEFT JOIN final_work_entries w ON w.person_name = e.person_name
            {where.replace("active", "e.active")}
            GROUP BY e.id
            ORDER BY e.active DESC, e.department, e.person_name
        """
        self.api_rows(sql)

    def api_save_employees(self):
        payload = self.read_json()
        rows = payload if isinstance(payload, list) else payload.get("rows", [])
        with connect() as conn:
            for row in rows:
                upsert_employee(
                    conn,
                    str(row.get("person_name") or row.get("姓名") or row.get("提交人") or "").strip(),
                    str(row.get("position") or row.get("职位") or row.get("岗位") or "").strip(),
                    str(row.get("group_name") or row.get("组别") or row.get("department") or row.get("部门") or "").strip(),
                    str(row.get("employee_status") or row.get("员工状态") or "").strip(),
                    str(row.get("department") or row.get("部门") or row.get("group_name") or row.get("组别") or "").strip(),
                    str(row.get("phone") or row.get("手机号") or "").strip(),
                    str(row.get("office_location") or row.get("办公地点") or "").strip(),
                    str(row.get("hire_date") or row.get("入职时间") or "").strip(),
                    str(row.get("resignation_date") or row.get("离职日期") or row.get("离职时间") or "").strip(),
                    str(row.get("birth_date") or row.get("出生日期") or row.get("生日") or "").strip(),
                    parse_flag(row.get("needs_daily_report", row.get("是否应填日报", row.get("是否需填日报", 1))), 1),
                )
            apply_employee_profiles(conn)
        self.send_json({"ok": True, "count": len(rows)})

    def api_delete_employee(self, query):
        params = parse_qs(query)
        person_name = params.get("person", [""])[0].strip()
        if not person_name:
            return self.send_json({"ok": False, "error": "缺少人员名称"}, status=400)
        with connect() as conn:
            deleted = delete_employee(conn, person_name)
        self.send_json({"ok": True, "deleted": deleted, "person_name": person_name})

    def api_save_project_aliases(self):
        payload = self.read_json()
        rows = payload if isinstance(payload, list) else payload.get("rows", [])
        with connect() as conn:
            for row in rows:
                upsert_project_alias(
                    conn,
                    str(row.get("alias_name") or row.get("原始名称") or "").strip(),
                    str(row.get("standard_name") or row.get("标准项目名称") or "").strip(),
                    int(row.get("active", 1) or 0),
                )
            normalize_existing_project_names(conn)
            rebuild_semantic_analysis(conn)
        self.send_json({"ok": True, "count": len(rows)})

    def api_performance_fixed_projects(self, query=""):
        selected = expand_project_names(load_performance_fixed_projects())
        params = parse_qs(query)
        metric = normalize_metric(params.get("metric", ["standard"])[0])
        source_table = metric_source_table(metric)
        where, values, start, end = scoped_where_dates(query, "report_date")
        with connect() as conn:
            aliases = project_alias_lookup(conn)
            raw_rows = conn.execute(
                f"""
                SELECT project_name, ROUND(SUM(hours), 2) AS total_hours
                FROM {source_table}
                {where}
                  AND project_name != ''
                  AND project_name NOT LIKE '%、%'
                GROUP BY project_name
                ORDER BY total_hours DESC, project_name
                """,
                values,
            ).fetchall()
            totals = {}
            for row in raw_rows:
                normalized = normalize_project_name(row["project_name"], aliases)
                totals[normalized] = round(float(totals.get(normalized, 0) or 0) + float(row["total_hours"] or 0), 2)
            project_names = [
                name
                for name, _ in sorted(totals.items(), key=lambda item: (-abs(float(item[1] or 0)), item[0]))
            ]
        rows = [
            {
                "project_name": name,
                "selected": name in selected,
                "custom": False,
            }
            for name in project_names
        ]
        self.send_json({"ok": True, "rows": rows, "selected": selected, "start": start, "end": end, "metric": metric})

    def api_save_performance_fixed_projects(self):
        payload = self.read_json()
        projects = payload if isinstance(payload, list) else payload.get("projects", [])
        with connect() as conn:
            aliases = project_alias_lookup(conn)
        selected = save_performance_fixed_projects(
            normalize_project_name(project, aliases)
            for project in projects
        )
        self.send_json({"ok": True, "count": len(selected), "selected": selected})

    def api_delete_project_alias(self, query):
        params = parse_qs(query)
        alias_id = int(params.get("id", ["0"])[0] or 0)
        if not alias_id:
            return self.send_json({"ok": False, "error": "缺少项目别名ID"}, status=400)
        with connect() as conn:
            deleted = conn.execute("DELETE FROM project_aliases WHERE id = ?", (alias_id,)).rowcount
            normalize_existing_project_names(conn)
            rebuild_semantic_analysis(conn)
        if not deleted:
            return self.send_json({"ok": False, "error": "项目别名不存在"}, status=404)
        self.send_json({"ok": True, "deleted": deleted, "id": alias_id})

    def api_export(self, query=""):
        output = export_filtered_workbook(query)
        body = output.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def api_export_performance_score(self, query=""):
        output = export_performance_score_workbook(query)
        body = output.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(output.name)}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    init_db()
    with connect() as conn:
        normalize_existing_project_names(conn)
    port = int(os.environ.get("PORT", "8766"))
    host = os.environ.get("HOST", "0.0.0.0")
    if AUTH_ENABLED and host not in {"127.0.0.1", "localhost", "::1"} and using_default_auth_password():
        raise SystemExit("公网启动前必须设置环境变量 AUTH_PASSWORD，不能使用默认密码。")
    server = ThreadingHTTPServer((host, port), Handler)
    lan_ip = socket.gethostbyname(socket.gethostname())
    print(f"Daily report system started: http://127.0.0.1:{port}")
    print(f"LAN URL: http://{lan_ip}:{port}")
    db_text = str(DATA_DIR / "daily_reports.sqlite3").encode("unicode_escape").decode("ascii")
    print(f"Database: {db_text}")
    if AUTH_ENABLED:
        print(f"Auth: enabled, username={AUTH_USERNAME}")
        if using_default_auth_password():
            print("Auth warning: using default local password; set AUTH_PASSWORD before public deployment.")
    else:
        print("Auth: disabled")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Service stopped")
        return 0


if __name__ == "__main__":
    sys.exit(main())



