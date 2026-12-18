import hashlib
import os
import re
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
_configured_data_dir = os.environ.get("DATA_DIR", "").strip()
if _configured_data_dir:
    _configured_data_path = Path(_configured_data_dir).expanduser()
    if not _configured_data_path.is_absolute():
        _configured_data_path = BASE_DIR / _configured_data_path
    DATA_DIR = _configured_data_path.resolve()
else:
    DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "daily_reports.sqlite3"

COMPANY_EXTRA_WORKDAYS = {
    "2025-12-06", "2025-12-20", "2025-12-27",
    "2026-01-17", "2026-01-31", "2026-02-07", "2026-02-27", "2026-02-28",
    "2026-03-13", "2026-03-14", "2026-03-28", "2026-04-11", "2026-04-25",
    "2026-05-09", "2026-05-23", "2026-06-06", "2026-06-27", "2026-07-04",
    "2026-07-18", "2026-08-01", "2026-08-15", "2026-08-29", "2026-09-12",
    "2026-09-20", "2026-10-10", "2026-10-24", "2026-11-07", "2026-11-21",
    "2026-12-05", "2026-12-19",
    "2027-01-09", "2027-01-16", "2027-01-30", "2027-02-13", "2027-02-27",
    "2027-03-13", "2027-03-27",
}

COMPANY_REST_DAYS = {
    "2026-01-01", "2026-01-02", "2026-01-03",
    "2026-02-14", "2026-02-15", "2026-02-16", "2026-02-17", "2026-02-18",
    "2026-02-19", "2026-02-20", "2026-02-21", "2026-02-22", "2026-02-23",
    "2026-04-04", "2026-04-05", "2026-04-06",
    "2026-05-01", "2026-05-02", "2026-05-03", "2026-05-04", "2026-05-05",
    "2026-06-19", "2026-06-20", "2026-06-21",
    "2026-09-25", "2026-09-26", "2026-09-27",
    "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04", "2026-10-05",
    "2026-10-06", "2026-10-07",
    "2027-01-01", "2027-01-02", "2027-01-03",
    "2027-02-15", "2027-02-16", "2027-02-17", "2027-02-18", "2027-02-19",
    "2027-02-20", "2027-02-21", "2027-02-22", "2027-02-23",
}


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), factory=ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS employees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                person_name TEXT NOT NULL UNIQUE,
                employee_status TEXT NOT NULL DEFAULT '',
                department TEXT NOT NULL DEFAULT '',
                position TEXT NOT NULL DEFAULT '',
                group_name TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                office_location TEXT NOT NULL DEFAULT '',
                hire_date TEXT NOT NULL DEFAULT '',
                resignation_date TEXT NOT NULL DEFAULT '',
                birth_date TEXT NOT NULL DEFAULT '',
                needs_daily_report INTEGER NOT NULL DEFAULT 1,
                active INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT NOT NULL UNIQUE,
                project_type TEXT NOT NULL DEFAULT '',
                owner TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '进行中',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS project_aliases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alias_name TEXT NOT NULL UNIQUE,
                standard_name TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS import_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                total_rows INTEGER NOT NULL DEFAULT 0,
                inserted_count INTEGER NOT NULL DEFAULT 0,
                updated_count INTEGER NOT NULL DEFAULT 0,
                skipped_count INTEGER NOT NULL DEFAULT 0,
                anomaly_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT '成功'
            );

            CREATE TABLE IF NOT EXISTS anomalies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER NOT NULL,
                employee_id INTEGER,
                work_date TEXT NOT NULL DEFAULT '',
                location TEXT NOT NULL DEFAULT '',
                source_row INTEGER,
                issue TEXT NOT NULL DEFAULT '',
                target TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(batch_id) REFERENCES import_batches(id),
                FOREIGN KEY(employee_id) REFERENCES employees(id)
            );

            CREATE TABLE IF NOT EXISTS semantic_analysis (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_id INTEGER NOT NULL UNIQUE,
                report_date TEXT NOT NULL DEFAULT '',
                person_name TEXT NOT NULL DEFAULT '',
                project_name TEXT NOT NULL DEFAULT '',
                module_name TEXT NOT NULL DEFAULT '',
                work_type TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '',
                progress TEXT NOT NULL DEFAULT '',
                risk_text TEXT NOT NULL DEFAULT '',
                customer_action TEXT NOT NULL DEFAULT '',
                next_action TEXT NOT NULL DEFAULT '',
                management_summary TEXT NOT NULL DEFAULT '',
                followup_questions TEXT NOT NULL DEFAULT '',
                severity TEXT NOT NULL DEFAULT '',
                analysis_source TEXT NOT NULL DEFAULT 'rules',
                analysis_model TEXT NOT NULL DEFAULT '',
                analysis_content_hash TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS leave_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                report_date TEXT NOT NULL,
                person_name TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '请假',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(report_date, person_name)
            );

            CREATE TABLE IF NOT EXISTS auth_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL DEFAULT 'viewer',
                password_hash TEXT NOT NULL,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_batches_imported_at ON import_batches(imported_at);
            CREATE INDEX IF NOT EXISTS idx_semantic_date ON semantic_analysis(report_date);
            CREATE INDEX IF NOT EXISTS idx_semantic_project ON semantic_analysis(project_name);
            CREATE INDEX IF NOT EXISTS idx_semantic_type ON semantic_analysis(work_type);
            CREATE INDEX IF NOT EXISTS idx_leave_records_date ON leave_records(report_date);
            CREATE INDEX IF NOT EXISTS idx_leave_records_person ON leave_records(person_name);
            CREATE INDEX IF NOT EXISTS idx_auth_accounts_active ON auth_accounts(active);
            """
        )
        ensure_schema(conn)
        ensure_phase1_schema(conn)
        ensure_phase2_schema(conn)
        seed_project_aliases(conn)


def ensure_schema(conn):
    employee_columns = {row["name"] for row in conn.execute("PRAGMA table_info(employees)").fetchall()}
    employee_additions = {
        "employee_status": "TEXT NOT NULL DEFAULT ''",
        "department": "TEXT NOT NULL DEFAULT ''",
        "phone": "TEXT NOT NULL DEFAULT ''",
        "office_location": "TEXT NOT NULL DEFAULT ''",
        "hire_date": "TEXT NOT NULL DEFAULT ''",
        "resignation_date": "TEXT NOT NULL DEFAULT ''",
        "birth_date": "TEXT NOT NULL DEFAULT ''",
        "needs_daily_report": "INTEGER NOT NULL DEFAULT 1",
    }
    for name, definition in employee_additions.items():
        if name not in employee_columns:
            conn.execute(f"ALTER TABLE employees ADD COLUMN {name} {definition}")

    columns = {row["name"] for row in conn.execute("PRAGMA table_info(semantic_analysis)").fetchall()}
    additions = {
        "entry_id": "INTEGER NOT NULL DEFAULT 0",
        "analysis_source": "TEXT NOT NULL DEFAULT 'rules'",
        "analysis_model": "TEXT NOT NULL DEFAULT ''",
        "analysis_content_hash": "TEXT NOT NULL DEFAULT ''",
    }
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE semantic_analysis ADD COLUMN {name} {definition}")
    if "log_id" in columns and "entry_id" in {row["name"] for row in conn.execute("PRAGMA table_info(semantic_analysis)").fetchall()}:
        conn.execute("UPDATE semantic_analysis SET entry_id = log_id WHERE COALESCE(entry_id, 0) = 0")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_semantic_entry ON semantic_analysis(entry_id)")


def table_exists(conn, table_name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone() is not None


def table_columns(conn, table_name):
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}


def backup_database(reason):
    if not DB_PATH.exists():
        return ""
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    safe_reason = re.sub(r"[^a-zA-Z0-9_]+", "_", reason).strip("_") or "backup"
    target = backup_dir / f"daily_reports_before_{safe_reason}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.sqlite3"
    shutil.copy2(DB_PATH, target)
    return str(target)


def ensure_phase2_schema(conn):
    ensure_work_calendar_schema(conn)
    seed_attendance_work_calendar(conn)
    ensure_person_day_summary_schema(conn)
    ensure_work_allocations_schema(conn)
    ensure_standard_work_allocations_schema(conn)
    ensure_leave_records_schema(conn)
    cleanup_legacy_auto_partial_leave_records(conn)
    ensure_anomalies_schema(conn)
    resolve_attendance_exception_anomalies(conn)
    rebuild_standard_work_allocations(conn)
    rebuild_final_work_entries_view(conn)


def ensure_work_calendar_schema(conn):
    if not table_exists(conn, "work_calendar"):
        conn.execute(
            """
            CREATE TABLE work_calendar (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                work_date TEXT NOT NULL UNIQUE,
                calendar_type TEXT NOT NULL DEFAULT '',
                is_workday INTEGER NOT NULL DEFAULT 1,
                base_expected_hours REAL NOT NULL DEFAULT 8,
                source_type TEXT NOT NULL DEFAULT '',
                holiday_name TEXT NOT NULL DEFAULT '',
                remark TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
    columns = table_columns(conn, "work_calendar")
    if "id" not in columns or "base_expected_hours" not in columns:
        now = now_text()
        existing_rows = [dict(row) for row in conn.execute("SELECT * FROM work_calendar").fetchall()]
        conn.execute("ALTER TABLE work_calendar RENAME TO work_calendar_legacy")
        conn.execute(
            """
            CREATE TABLE work_calendar (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                work_date TEXT NOT NULL UNIQUE,
                calendar_type TEXT NOT NULL DEFAULT '',
                is_workday INTEGER NOT NULL DEFAULT 1,
                base_expected_hours REAL NOT NULL DEFAULT 8,
                source_type TEXT NOT NULL DEFAULT '',
                holiday_name TEXT NOT NULL DEFAULT '',
                remark TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        for row in existing_rows:
            is_workday = int(row.get("is_workday", 1) or 0)
            expected = row.get("base_expected_hours", row.get("expected_hours", 8 if is_workday else 0))
            calendar_type = row.get("calendar_type") or ("manual_workday" if is_workday else "manual_rest_day")
            conn.execute(
                """
                INSERT OR IGNORE INTO work_calendar (
                    work_date, calendar_type, is_workday, base_expected_hours, source_type,
                    holiday_name, remark, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row.get("work_date", ""),
                    calendar_type,
                    is_workday,
                    float(expected or 0),
                    row.get("source_type") or "legacy",
                    row.get("holiday_name", ""),
                    row.get("remark", ""),
                    row.get("created_at", now),
                    row.get("updated_at", now),
                ),
            )
        conn.execute("DROP TABLE work_calendar_legacy")
    else:
        additions = {
            "calendar_type": "TEXT NOT NULL DEFAULT ''",
            "source_type": "TEXT NOT NULL DEFAULT ''",
            "holiday_name": "TEXT NOT NULL DEFAULT ''",
            "remark": "TEXT NOT NULL DEFAULT ''",
            "created_at": "TEXT NOT NULL DEFAULT ''",
            "updated_at": "TEXT NOT NULL DEFAULT ''",
        }
        columns = table_columns(conn, "work_calendar")
        for name, definition in additions.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE work_calendar ADD COLUMN {name} {definition}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_work_calendar_date ON work_calendar(work_date)")


def seed_attendance_work_calendar(conn):
    now = now_text()
    protected_sources = {"manual", "admin", "manual_override"}

    def upsert_seed(work_date, calendar_type, is_workday, base_expected_hours, remark):
        existing = conn.execute("SELECT calendar_type, source_type FROM work_calendar WHERE work_date = ?", (work_date,)).fetchone()
        if existing:
            existing_source = (existing["source_type"] or "").lower()
            existing_type = (existing["calendar_type"] or "").lower()
            if existing_source in protected_sources or existing_type.startswith(("manual", "admin")):
                return
            conn.execute(
                """
                UPDATE work_calendar
                SET calendar_type = ?, is_workday = ?, base_expected_hours = ?,
                    source_type = 'attendance_rule_seed', remark = ?, updated_at = ?
                WHERE work_date = ?
                """,
                (calendar_type, int(is_workday), float(base_expected_hours), remark, now, work_date),
            )
            return
        conn.execute(
            """
            INSERT INTO work_calendar (
                work_date, calendar_type, is_workday, base_expected_hours, source_type,
                holiday_name, remark, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'attendance_rule_seed', '', ?, ?, ?)
            """,
            (work_date, calendar_type, int(is_workday), float(base_expected_hours), remark, now, now),
        )

    for work_date in sorted(COMPANY_EXTRA_WORKDAYS):
        upsert_seed(work_date, "company_extra_workday", 1, 8.0, "固定班制必须打卡日")
    for work_date in sorted(COMPANY_REST_DAYS):
        upsert_seed(work_date, "company_rest_day", 0, 0.0, "固定班制无需打卡日")


def ensure_person_day_summary_schema(conn):
    additions = {
        "calendar_type": "TEXT NOT NULL DEFAULT ''",
        "base_expected_hours": "REAL NOT NULL DEFAULT 0",
        "exemption_hours": "REAL NOT NULL DEFAULT 0",
        "overtime_hours": "REAL NOT NULL DEFAULT 0",
        "final_expected_hours": "REAL NOT NULL DEFAULT 0",
        "has_import_batch": "INTEGER NOT NULL DEFAULT 0",
        "has_report": "INTEGER NOT NULL DEFAULT 0",
        "missing_hours": "REAL NOT NULL DEFAULT 0",
        "status_tags": "TEXT NOT NULL DEFAULT ''",
        "confirmed_by": "TEXT NOT NULL DEFAULT ''",
        "confirmed_at": "TEXT NOT NULL DEFAULT ''",
    }
    columns = table_columns(conn, "person_day_summary")
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE person_day_summary ADD COLUMN {name} {definition}")


def ensure_work_allocations_schema(conn):
    additions = {
        "import_batch_id": "INTEGER",
        "is_active": "INTEGER NOT NULL DEFAULT 1",
        "work_content": "TEXT NOT NULL DEFAULT ''",
        "remark": "TEXT NOT NULL DEFAULT ''",
    }
    columns = table_columns(conn, "work_allocations")
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE work_allocations ADD COLUMN {name} {definition}")


def ensure_standard_work_allocations_schema(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS standard_work_allocations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_allocation_id INTEGER NOT NULL UNIQUE,
            employee_id INTEGER NOT NULL,
            work_date TEXT NOT NULL,
            project_id INTEGER NOT NULL,
            actual_hours REAL NOT NULL DEFAULT 0,
            actual_ratio REAL NOT NULL DEFAULT 0,
            expected_hours REAL NOT NULL DEFAULT 0,
            standard_hours REAL NOT NULL DEFAULT 0,
            calc_status TEXT NOT NULL DEFAULT 'generated',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(source_allocation_id) REFERENCES work_allocations(id),
            FOREIGN KEY(employee_id) REFERENCES employees(id),
            FOREIGN KEY(project_id) REFERENCES projects(id)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_standard_work_employee_date ON standard_work_allocations(employee_id, work_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_standard_work_project_date ON standard_work_allocations(project_id, work_date)")


def ensure_leave_records_schema(conn):
    additions = {
        "employee_id": "INTEGER",
        "work_date": "TEXT NOT NULL DEFAULT ''",
        "exception_type": "TEXT NOT NULL DEFAULT 'full_day_leave'",
        "hours": "REAL NOT NULL DEFAULT 8",
        "remark": "TEXT NOT NULL DEFAULT ''",
        "is_active": "INTEGER NOT NULL DEFAULT 1",
        "source_import_batch_id": "INTEGER",
        "source_raw_report_id": "INTEGER",
        "source_type": "TEXT NOT NULL DEFAULT ''",
    }
    columns = table_columns(conn, "leave_records")
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE leave_records ADD COLUMN {name} {definition}")
    conn.execute("UPDATE leave_records SET work_date = report_date WHERE COALESCE(work_date, '') = ''")
    conn.execute(
        """
        UPDATE leave_records
        SET employee_id = (SELECT id FROM employees WHERE employees.person_name = leave_records.person_name)
        WHERE employee_id IS NULL
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_leave_records_employee_date ON leave_records(employee_id, work_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_leave_records_source_batch ON leave_records(source_import_batch_id)")


def cleanup_legacy_auto_partial_leave_records(conn):
    rows = conn.execute(
        """
        SELECT id, employee_id, work_date, report_date, person_name
        FROM leave_records
        WHERE COALESCE(is_active, 1) = 1
          AND exception_type = 'partial_leave'
          AND ABS(COALESCE(hours, 0) - 4.0) < 0.001
          AND reason = '未填日报处理'
          AND COALESCE(remark, '') = ''
        """
    ).fetchall()
    if not rows:
        return 0
    now = now_text()
    ids = [row["id"] for row in rows]
    conn.execute(
        f"""
        UPDATE leave_records
        SET is_active = 0,
            remark = '旧逻辑自动生成的部分请假，已停用',
            updated_at = ?
        WHERE id IN ({','.join('?' for _ in ids)})
        """,
        [now, *ids],
    )
    affected = {
        (row["employee_id"], row["work_date"] or row["report_date"])
        for row in rows
        if row["employee_id"] and (row["work_date"] or row["report_date"])
    }
    for employee_id, work_date in affected:
        rebuild_person_day_summary(conn, employee_ids=[employee_id], start_date=work_date, end_date=work_date)
    return len(rows)


def resolve_attendance_exception_anomalies(conn):
    if not table_exists(conn, "anomalies"):
        return 0
    rows = conn.execute(
        """
        SELECT employee_id, work_date, report_date
        FROM leave_records
        WHERE COALESCE(is_active, 1) = 1
          AND exception_type IN ('full_day_leave', 'compensatory_leave', 'exempt')
        """
    ).fetchall()
    changed = 0
    now = now_text()
    for row in rows:
        employee_id = row["employee_id"]
        work_date = row["work_date"] or row["report_date"]
        if not employee_id or not work_date:
            continue
        changed += conn.execute(
            """
            UPDATE anomalies
            SET status = 'resolved',
                resolved_at = ?,
                resolved_by = 'system',
                resolution_note = CASE
                    WHEN COALESCE(resolution_note, '') = '' THEN '考勤例外已处理'
                    ELSE resolution_note
                END
            WHERE employee_id = ?
              AND work_date = ?
              AND COALESCE(status, 'pending') IN ('pending', 'processing')
            """,
            (now, employee_id, work_date),
        ).rowcount
    return changed


def ensure_anomalies_schema(conn):
    additions = {
        "status": "TEXT NOT NULL DEFAULT 'pending'",
        "business_key": "TEXT NOT NULL DEFAULT ''",
        "resolved_at": "TEXT NOT NULL DEFAULT ''",
        "resolved_by": "TEXT NOT NULL DEFAULT ''",
        "resolution_note": "TEXT NOT NULL DEFAULT ''",
    }
    columns = table_columns(conn, "anomalies")
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE anomalies ADD COLUMN {name} {definition}")
    conn.execute(
        """
        UPDATE anomalies
        SET business_key = location || '|' || COALESCE(work_date, '') || '|' || COALESCE(employee_id, '') || '|' || issue || '|' || target
        WHERE COALESCE(business_key, '') = ''
        """
    )
    conn.execute(
        """
        DELETE FROM anomalies
        WHERE id NOT IN (
            SELECT MIN(id)
            FROM anomalies
            GROUP BY business_key, COALESCE(status, 'pending')
        )
        """
    )
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_anomalies_active_key ON anomalies(business_key, status)")


def rebuild_final_work_entries_view(conn):
    conn.execute("DROP VIEW IF EXISTS final_work_entries")
    conn.execute("DROP VIEW IF EXISTS standard_work_entries")
    conn.execute(
        """
        CREATE VIEW final_work_entries AS
        SELECT
            wa.id AS id,
            wa.raw_report_id AS raw_report_id,
            COALESCE(rr.source_hash, 'manual') || '|' || wa.id AS content_hash,
            wa.work_date AS report_date,
            e.person_name AS person_name,
            e.position AS position,
            e.group_name AS group_name,
            p.project_name AS project_name,
            p.project_type AS project_type,
            CASE
                WHEN instr(COALESCE(rr.original_time_range, ''), ' - ') > 0 THEN substr(rr.original_time_range, 1, instr(rr.original_time_range, ' - ') - 1)
                ELSE ''
            END AS start_time,
            CASE
                WHEN instr(COALESCE(rr.original_time_range, ''), ' - ') > 0 THEN substr(rr.original_time_range, instr(rr.original_time_range, ' - ') + 3)
                ELSE ''
            END AS end_time,
            wa.allocated_hours AS hours,
            '' AS submit_time,
            wa.allocation_status AS approval_status,
            COALESCE(NULLIF(rr.original_content, ''), wa.work_content) AS work_summary,
            '' AS output_content,
            '' AS tomorrow_plan,
            COALESCE(rr.original_content, '') AS raw_content,
            COALESCE(rr.original_project_name, p.project_name) AS raw_title,
            wa.allocation_method AS allocation_method,
            wa.is_manual AS is_manual,
            wa.confirmed_at AS confirmed_at,
            COALESCE(pds.calendar_type, '') AS calendar_type,
            COALESCE(pds.confirmation_status, '') AS confirmation_status
        FROM work_allocations wa
        LEFT JOIN raw_reports rr ON rr.id = wa.raw_report_id
        JOIN employees e ON e.id = wa.employee_id
        JOIN projects p ON p.id = wa.project_id
        LEFT JOIN person_day_summary pds ON pds.employee_id = wa.employee_id AND pds.work_date = wa.work_date
        WHERE wa.allocated_hours > 0
          AND COALESCE(wa.is_active, 1) = 1
          AND wa.allocation_status = 'confirmed'
        """
    )
    conn.execute(
        """
        CREATE VIEW standard_work_entries AS
        SELECT
            swa.id AS id,
            swa.source_allocation_id AS source_allocation_id,
            wa.raw_report_id AS raw_report_id,
            COALESCE(rr.source_hash, 'manual') || '|standard|' || swa.id AS content_hash,
            swa.work_date AS report_date,
            e.person_name AS person_name,
            e.position AS position,
            e.group_name AS group_name,
            p.project_name AS project_name,
            p.project_type AS project_type,
            '' AS start_time,
            '' AS end_time,
            swa.standard_hours AS hours,
            swa.actual_hours AS actual_hours,
            swa.actual_ratio AS actual_ratio,
            swa.expected_hours AS expected_hours,
            '' AS submit_time,
            wa.allocation_status AS approval_status,
            COALESCE(NULLIF(rr.original_content, ''), wa.work_content) AS work_summary,
            '' AS output_content,
            '' AS tomorrow_plan,
            COALESCE(rr.original_content, '') AS raw_content,
            COALESCE(rr.original_project_name, p.project_name) AS raw_title,
            wa.allocation_method AS allocation_method,
            wa.is_manual AS is_manual,
            wa.confirmed_at AS confirmed_at,
            COALESCE(pds.calendar_type, '') AS calendar_type,
            COALESCE(pds.confirmation_status, '') AS confirmation_status
        FROM standard_work_allocations swa
        JOIN work_allocations wa ON wa.id = swa.source_allocation_id
        LEFT JOIN raw_reports rr ON rr.id = wa.raw_report_id
        JOIN employees e ON e.id = swa.employee_id
        JOIN projects p ON p.id = swa.project_id
        LEFT JOIN person_day_summary pds ON pds.employee_id = swa.employee_id AND pds.work_date = swa.work_date
        WHERE swa.standard_hours > 0
          AND COALESCE(wa.is_active, 1) = 1
          AND wa.allocation_status = 'confirmed'
        """
    )


def date_range(start_date, end_date):
    start = datetime.strptime(start_date, "%Y-%m-%d").date()
    end = datetime.strptime(end_date, "%Y-%m-%d").date()
    days = []
    current = start
    while current <= end:
        days.append(current.isoformat())
        current += timedelta(days=1)
    return days


def row_value(row, key, default=None):
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        if hasattr(row, "keys") and key not in row.keys():
            return default
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default


def employee_in_service_on_date(employee, work_date):
    if not employee or not work_date:
        return False
    status = str(row_value(employee, "employee_status", "") or "").strip()
    if status == "停用":
        return False
    hire_date = str(row_value(employee, "hire_date", "") or "").strip()
    resignation_date = str(row_value(employee, "resignation_date", "") or "").strip()
    if hire_date and hire_date > work_date:
        return False
    if resignation_date:
        return work_date <= resignation_date
    try:
        active = int(row_value(employee, "active", 1) or 0)
    except (TypeError, ValueError):
        active = 1
    if not active:
        return False
    if status == "离职":
        return False
    return True


def employee_requires_daily_report_on_date(employee, work_date):
    if not employee_in_service_on_date(employee, work_date):
        return False
    status = str(row_value(employee, "employee_status", "") or "").strip()
    resignation_date = str(row_value(employee, "resignation_date", "") or "").strip()
    if status == "离职" and resignation_date and work_date <= resignation_date:
        return True
    try:
        return bool(int(row_value(employee, "needs_daily_report", 1) or 0))
    except (TypeError, ValueError):
        return True


def calendar_for_date(conn, work_date):
    row = conn.execute("SELECT * FROM work_calendar WHERE work_date = ?", (work_date,)).fetchone()
    if row:
        data = dict(row)
        if "base_expected_hours" not in data:
            data["base_expected_hours"] = data.get("expected_hours", 8 if data.get("is_workday") else 0)
        return {
            "work_date": work_date,
            "calendar_type": data.get("calendar_type") or ("manual_workday" if data.get("is_workday") else "manual_rest_day"),
            "is_workday": int(data.get("is_workday", 0) or 0),
            "base_expected_hours": float(data.get("base_expected_hours") or 0),
            "source_type": data.get("source_type") or "",
            "holiday_name": data.get("holiday_name") or "",
            "remark": data.get("remark") or "",
            "is_exception": 1,
        }
    weekday = datetime.strptime(work_date, "%Y-%m-%d").date().weekday()
    is_workday = 1 if weekday < 5 else 0
    return {
        "work_date": work_date,
        "calendar_type": "normal_workday" if is_workday else "weekend",
        "is_workday": is_workday,
        "base_expected_hours": 8.0 if is_workday else 0.0,
        "source_type": "default_five_two",
        "holiday_name": "",
        "remark": "",
        "is_exception": 0,
    }


def upsert_attendance_calendar(conn, entries):
    now = now_text()
    result = {"inserted": 0, "updated": 0, "skipped": 0, "conflicts": []}
    protected_sources = {"manual", "admin", "manual_override"}
    for entry in entries:
        work_date = entry["work_date"]
        existing = conn.execute("SELECT * FROM work_calendar WHERE work_date = ?", (work_date,)).fetchone()
        source_type = entry.get("source_type") or "attendance_screenshot"
        if existing:
            existing_source = (existing["source_type"] or "").lower() if "source_type" in existing.keys() else ""
            existing_type = (existing["calendar_type"] or "").lower() if "calendar_type" in existing.keys() else ""
            if existing_source in protected_sources or existing_type.startswith(("manual", "admin")):
                result["skipped"] += 1
                result["conflicts"].append({"work_date": work_date, "reason": "manual_override"})
                continue
            conn.execute(
                """
                UPDATE work_calendar
                SET calendar_type = ?, is_workday = ?, base_expected_hours = ?, source_type = ?,
                    holiday_name = ?, remark = ?, updated_at = ?
                WHERE work_date = ?
                """,
                (
                    entry["calendar_type"],
                    int(entry["is_workday"]),
                    float(entry["base_expected_hours"]),
                    source_type,
                    entry.get("holiday_name", ""),
                    entry.get("remark", ""),
                    now,
                    work_date,
                ),
            )
            result["updated"] += 1
        else:
            conn.execute(
                """
                INSERT INTO work_calendar (
                    work_date, calendar_type, is_workday, base_expected_hours, source_type,
                    holiday_name, remark, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_date,
                    entry["calendar_type"],
                    int(entry["is_workday"]),
                    float(entry["base_expected_hours"]),
                    source_type,
                    entry.get("holiday_name", ""),
                    entry.get("remark", ""),
                    now,
                    now,
                ),
            )
            result["inserted"] += 1
    return result


def ensure_phase1_schema(conn):
    if not table_exists(conn, "schema_migrations"):
        conn.execute(
            """
            CREATE TABLE schema_migrations (
                name TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL,
                backup_path TEXT NOT NULL DEFAULT ''
            )
            """
        )
    if not table_exists(conn, "raw_reports"):
        backup_path = backup_database("phase1_schema")
        conn.execute(
            """
            INSERT OR IGNORE INTO schema_migrations (name, applied_at, backup_path)
            VALUES ('phase1_schema', ?, ?)
            """,
            (now_text(), backup_path),
        )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS raw_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            import_batch_id INTEGER,
            source_file_name TEXT NOT NULL DEFAULT '',
            source_row_number INTEGER,
            employee_name TEXT NOT NULL DEFAULT '',
            employee_id INTEGER,
            report_date TEXT NOT NULL DEFAULT '',
            original_project_name TEXT NOT NULL DEFAULT '',
            original_time_range TEXT NOT NULL DEFAULT '',
            original_content TEXT NOT NULL DEFAULT '',
            original_status TEXT NOT NULL DEFAULT '',
            resolution_status TEXT NOT NULL DEFAULT 'pending',
            resolution_note TEXT NOT NULL DEFAULT '',
            resolved_at TEXT NOT NULL DEFAULT '',
            source_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            FOREIGN KEY(import_batch_id) REFERENCES import_batches(id),
            FOREIGN KEY(employee_id) REFERENCES employees(id)
        );

        CREATE TABLE IF NOT EXISTS person_day_summary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id INTEGER NOT NULL,
            work_date TEXT NOT NULL,
            expected_hours REAL NOT NULL DEFAULT 8,
            detected_hours REAL NOT NULL DEFAULT 0,
            allocated_hours REAL NOT NULL DEFAULT 0,
            unallocated_hours REAL NOT NULL DEFAULT 0,
            leave_hours REAL NOT NULL DEFAULT 0,
            overtime_hours REAL NOT NULL DEFAULT 0,
            report_status TEXT NOT NULL DEFAULT '',
            confirmation_status TEXT NOT NULL DEFAULT '自动',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(employee_id, work_date),
            FOREIGN KEY(employee_id) REFERENCES employees(id)
        );

        CREATE TABLE IF NOT EXISTS work_allocations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            import_batch_id INTEGER,
            raw_report_id INTEGER,
            employee_id INTEGER NOT NULL,
            project_id INTEGER NOT NULL,
            work_date TEXT NOT NULL,
            allocated_hours REAL NOT NULL DEFAULT 0,
            allocation_method TEXT NOT NULL DEFAULT 'imported',
            allocation_status TEXT NOT NULL DEFAULT 'confirmed',
            is_manual INTEGER NOT NULL DEFAULT 0,
            confirmed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(import_batch_id) REFERENCES import_batches(id),
            FOREIGN KEY(raw_report_id) REFERENCES raw_reports(id),
            FOREIGN KEY(employee_id) REFERENCES employees(id),
            FOREIGN KEY(project_id) REFERENCES projects(id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_allocations_unique_final
        ON work_allocations(raw_report_id, employee_id, project_id, allocation_method, is_manual);

        CREATE TABLE IF NOT EXISTS adjustment_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            allocation_id INTEGER,
            raw_report_id INTEGER,
            employee_id INTEGER,
            work_date TEXT NOT NULL DEFAULT '',
            project_id INTEGER,
            old_project_id INTEGER,
            new_project_id INTEGER,
            old_hours REAL NOT NULL DEFAULT 0,
            new_hours REAL NOT NULL DEFAULT 0,
            adjustment_reason TEXT NOT NULL DEFAULT '',
            operator TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(allocation_id) REFERENCES work_allocations(id),
            FOREIGN KEY(raw_report_id) REFERENCES raw_reports(id),
            FOREIGN KEY(employee_id) REFERENCES employees(id),
            FOREIGN KEY(project_id) REFERENCES projects(id),
            FOREIGN KEY(old_project_id) REFERENCES projects(id),
            FOREIGN KEY(new_project_id) REFERENCES projects(id)
        );

        CREATE TABLE IF NOT EXISTS daily_review_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id INTEGER NOT NULL UNIQUE,
            report_date TEXT NOT NULL DEFAULT '',
            person_name TEXT NOT NULL DEFAULT '',
            project_name TEXT NOT NULL DEFAULT '',
            ai_work_type TEXT NOT NULL DEFAULT '',
            ai_score INTEGER NOT NULL DEFAULT 0,
            ai_level TEXT NOT NULL DEFAULT '',
            ai_problems TEXT NOT NULL DEFAULT '',
            ai_followup_question TEXT NOT NULL DEFAULT '',
            ai_summary TEXT NOT NULL DEFAULT '',
            ai_source TEXT NOT NULL DEFAULT '',
            analysis_model TEXT NOT NULL DEFAULT '',
            manual_work_type TEXT NOT NULL DEFAULT '',
            manual_score INTEGER NOT NULL DEFAULT 0,
            manual_comment TEXT NOT NULL DEFAULT '',
            is_low_quality INTEGER NOT NULL DEFAULT 0,
            needs_followup INTEGER NOT NULL DEFAULT 0,
            review_status TEXT NOT NULL DEFAULT 'unreviewed',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS work_calendar (
            work_date TEXT PRIMARY KEY,
            is_workday INTEGER NOT NULL DEFAULT 1,
            expected_hours REAL NOT NULL DEFAULT 8,
            holiday_name TEXT NOT NULL DEFAULT '',
            remark TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_raw_reports_date ON raw_reports(report_date);
        CREATE INDEX IF NOT EXISTS idx_raw_reports_employee ON raw_reports(employee_id);
        CREATE INDEX IF NOT EXISTS idx_person_day_date ON person_day_summary(work_date);
        CREATE INDEX IF NOT EXISTS idx_allocations_date ON work_allocations(work_date);
        CREATE INDEX IF NOT EXISTS idx_allocations_employee ON work_allocations(employee_id);
        CREATE INDEX IF NOT EXISTS idx_allocations_project ON work_allocations(project_id);
        CREATE INDEX IF NOT EXISTS idx_adjustment_history_date ON adjustment_history(work_date);
        CREATE INDEX IF NOT EXISTS idx_daily_review_entry ON daily_review_results(entry_id);
        CREATE INDEX IF NOT EXISTS idx_daily_review_status ON daily_review_results(review_status);
        """
    )
    review_columns = {row["name"] for row in conn.execute("PRAGMA table_info(daily_review_results)").fetchall()}
    review_additions = {
        "ai_source": "TEXT NOT NULL DEFAULT ''",
        "analysis_model": "TEXT NOT NULL DEFAULT ''",
        "manual_comment": "TEXT NOT NULL DEFAULT ''",
        "is_low_quality": "INTEGER NOT NULL DEFAULT 0",
        "needs_followup": "INTEGER NOT NULL DEFAULT 0",
        "review_status": "TEXT NOT NULL DEFAULT 'unreviewed'",
    }
    for name, definition in review_additions.items():
        if name not in review_columns:
            conn.execute(f"ALTER TABLE daily_review_results ADD COLUMN {name} {definition}")
    adjustment_columns = {row["name"] for row in conn.execute("PRAGMA table_info(adjustment_history)").fetchall()}
    adjustment_additions = {
        "raw_report_id": "INTEGER",
        "old_project_id": "INTEGER",
        "new_project_id": "INTEGER",
        "is_active": "INTEGER NOT NULL DEFAULT 1",
        "invalidated_at": "TEXT NOT NULL DEFAULT ''",
        "invalidated_reason": "TEXT NOT NULL DEFAULT ''",
    }
    for name, definition in adjustment_additions.items():
        if name not in adjustment_columns:
            conn.execute(f"ALTER TABLE adjustment_history ADD COLUMN {name} {definition}")
    raw_columns = {row["name"] for row in conn.execute("PRAGMA table_info(raw_reports)").fetchall()}
    raw_additions = {
        "resolution_status": "TEXT NOT NULL DEFAULT 'pending'",
        "resolution_note": "TEXT NOT NULL DEFAULT ''",
        "resolved_at": "TEXT NOT NULL DEFAULT ''",
    }
    for name, definition in raw_additions.items():
        if name not in raw_columns:
            conn.execute(f"ALTER TABLE raw_reports ADD COLUMN {name} {definition}")
    anomaly_columns = {row["name"] for row in conn.execute("PRAGMA table_info(anomalies)").fetchall()}
    anomaly_additions = {
        "employee_id": "INTEGER",
        "work_date": "TEXT NOT NULL DEFAULT ''",
    }
    for name, definition in anomaly_additions.items():
        if name not in anomaly_columns:
            conn.execute(f"ALTER TABLE anomalies ADD COLUMN {name} {definition}")
    conn.execute("DROP VIEW IF EXISTS final_work_entries")
    conn.execute(
        """
        CREATE VIEW final_work_entries AS
        SELECT
            wa.id AS id,
            wa.raw_report_id AS raw_report_id,
            lower(hex(randomblob(0))) || rr.source_hash || '|' || wa.id AS content_hash,
            wa.work_date AS report_date,
            e.person_name AS person_name,
            e.position AS position,
            e.group_name AS group_name,
            p.project_name AS project_name,
            p.project_type AS project_type,
            CASE
                WHEN instr(rr.original_time_range, ' - ') > 0 THEN substr(rr.original_time_range, 1, instr(rr.original_time_range, ' - ') - 1)
                ELSE ''
            END AS start_time,
            CASE
                WHEN instr(rr.original_time_range, ' - ') > 0 THEN substr(rr.original_time_range, instr(rr.original_time_range, ' - ') + 3)
                ELSE ''
            END AS end_time,
            wa.allocated_hours AS hours,
            '' AS submit_time,
            wa.allocation_status AS approval_status,
            rr.original_content AS work_summary,
            '' AS output_content,
            '' AS tomorrow_plan,
            rr.original_content AS raw_content,
            rr.original_project_name AS raw_title,
            wa.allocation_method AS allocation_method,
            wa.is_manual AS is_manual,
            wa.confirmed_at AS confirmed_at
        FROM work_allocations wa
        JOIN raw_reports rr ON rr.id = wa.raw_report_id
        JOIN employees e ON e.id = wa.employee_id
        JOIN projects p ON p.id = wa.project_id
        WHERE wa.allocated_hours > 0
          AND wa.allocation_status = 'confirmed'
        """
    )


def reapply_active_adjustments_for_scope(conn, employee_ids=None, start_date=None, end_date=None):
    if not employee_ids or not start_date or not end_date:
        return {"confirmed": 0, "restored": 0}
    ids = sorted({int(value) for value in employee_ids if value})
    if not ids:
        return {"confirmed": 0, "restored": 0}
    placeholders = ",".join("?" for _ in ids)
    history_rows = conn.execute(
        f"""
        SELECT *
        FROM adjustment_history
        WHERE COALESCE(is_active, 1) = 1
          AND employee_id IN ({placeholders})
          AND work_date >= ?
          AND work_date <= ?
          AND project_id IS NOT NULL
        ORDER BY created_at, id
        """,
        [*ids, start_date, end_date],
    ).fetchall()
    latest_by_project = {}
    for row in history_rows:
        employee_id = row["employee_id"]
        work_date = row["work_date"]
        old_project_id = row["old_project_id"] if "old_project_id" in row.keys() else None
        new_project_id = row["new_project_id"] if "new_project_id" in row.keys() else None
        if old_project_id and new_project_id and old_project_id != new_project_id:
            latest_by_project[(employee_id, work_date, old_project_id)] = None
        latest_by_project[(employee_id, work_date, row["project_id"])] = row
    rows = [
        row for row in latest_by_project.values()
        if row
        and float(row["new_hours"] or 0) > 0
        and "删除" not in str(row["adjustment_reason"] or "")
    ]
    now = now_text()
    confirmed = 0
    restored = 0
    for row in rows:
        employee_id = row["employee_id"]
        work_date = row["work_date"]
        project_id = row["project_id"]
        hours = round(float(row["new_hours"] or 0), 2)
        reason = row["adjustment_reason"] or "恢复人工处理结果"
        existing = conn.execute(
            """
            SELECT id, allocation_method, allocation_status, allocated_hours, is_manual
            FROM work_allocations
            WHERE employee_id = ?
              AND work_date = ?
              AND project_id = ?
              AND COALESCE(is_active, 1) = 1
            ORDER BY COALESCE(is_manual, 0), id DESC
            LIMIT 1
            """,
            (employee_id, work_date, project_id),
        ).fetchone()
        if existing:
            method = existing["allocation_method"] or ""
            next_method = "confirmed_average" if method == "average" else method
            conn.execute(
                """
                UPDATE work_allocations
                SET allocated_hours = ?,
                    allocation_method = ?,
                    allocation_status = 'confirmed',
                    confirmed_at = COALESCE(NULLIF(confirmed_at, ''), ?),
                    updated_at = ?
                WHERE id = ?
                """,
                (hours, next_method, now, now, existing["id"]),
            )
            confirmed += 1
            continue
        duplicate_manual = conn.execute(
            """
            SELECT id
            FROM work_allocations
            WHERE raw_report_id IS NULL
              AND employee_id = ?
              AND work_date = ?
              AND project_id = ?
              AND COALESCE(is_manual, 0) = 1
              AND COALESCE(is_active, 1) = 1
            LIMIT 1
            """,
            (employee_id, work_date, project_id),
        ).fetchone()
        if duplicate_manual:
            continue
        conn.execute(
            """
            INSERT INTO work_allocations (
                import_batch_id, raw_report_id, employee_id, project_id, work_date,
                allocated_hours, allocation_method, allocation_status, is_manual,
                confirmed_at, work_content, remark, created_at, updated_at
            )
            VALUES (NULL, NULL, ?, ?, ?, ?, 'manual_restore', 'confirmed', 1, ?, '', ?, ?, ?)
            """,
            (employee_id, project_id, work_date, hours, now, reason, now, now),
        )
        restored += 1
    return {"confirmed": confirmed, "restored": restored}


def upsert_phase1_import_records(conn, records, batch_id, filename, rebuild_scope=None):
    inserted_raw = duplicate_raw = allocated = invalid = manual_confirm = 0
    now = now_text()
    current_import_projects = {}
    existing_source_hashes = {row["source_hash"] for row in conn.execute("SELECT source_hash FROM raw_reports").fetchall()}
    skipped_existing_sources = set()
    for record in records:
        person_name = record.get("person_name", "")
        project_name = record.get("project_name", "")
        employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
        if not employee:
            invalid += 1
            continue
        source_hash = hashlib.sha256(
            "|".join(
                [
                    person_name,
                    record.get("report_date", ""),
                    record.get("original_project_name", project_name),
                    record.get("original_time_range", ""),
                    record.get("raw_content", ""),
                ]
            ).strip().encode("utf-8")
        ).hexdigest()
        project_key = project_name
        if source_hash in existing_source_hashes:
            if source_hash not in skipped_existing_sources:
                duplicate_raw += 1
                skipped_existing_sources.add(source_hash)
            continue
        same_source_in_current_import = source_hash in current_import_projects
        if same_source_in_current_import and project_key in current_import_projects[source_hash]:
            duplicate_raw += 1
            continue
        current_import_projects.setdefault(source_hash, set()).add(project_key)
        before = conn.execute(
            """
            SELECT id
            FROM raw_reports
            WHERE employee_id = ?
              AND report_date = ?
              AND original_project_name = ?
              AND original_time_range = ?
              AND original_content = ?
            """,
            (
                employee["id"],
                record.get("report_date", ""),
                record.get("original_project_name", project_name),
                record.get("original_time_range") or " - ".join([value for value in [record.get("start_time", ""), record.get("end_time", "")] if value]),
                record.get("raw_content", ""),
            ),
        ).fetchone()
        if before and not same_source_in_current_import:
            duplicate_raw += 1
            continue
        if not before:
            conn.execute(
                """
                INSERT INTO raw_reports (
                    import_batch_id, source_file_name, source_row_number, employee_name,
                    employee_id, report_date, original_project_name, original_time_range,
                    original_content, original_status, source_hash, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_hash) DO NOTHING
                """,
                (
                    batch_id,
                    filename or "",
                    record.get("source_row"),
                    person_name,
                    employee["id"],
                    record.get("report_date", ""),
                    record.get("original_project_name", project_name),
                    record.get("original_time_range") or " - ".join([value for value in [record.get("start_time", ""), record.get("end_time", "")] if value]),
                    record.get("raw_content", ""),
                    record.get("approval_status", ""),
                    source_hash,
                    now,
                ),
            )
            inserted_raw += 1
        raw = conn.execute("SELECT id FROM raw_reports WHERE source_hash = ?", (source_hash,)).fetchone()

        hours = record.get("hours")
        if hours is None or float(hours or 0) <= 0:
            invalid += 1
            upsert_person_day_status(conn, employee["id"], record.get("report_date", ""), 8.0, 0.0, "时间段异常", "待人工确认")
            continue
        allocation_method = record.get("allocation_method") or ("average" if record.get("allocation_status") == "pending_confirmation" else "time_range")
        allocation_status = record.get("allocation_status") or ("pending_confirmation" if allocation_method == "average" else "confirmed")
        if allocation_status == "pending_confirmation":
            manual_confirm += 1
        if project_name:
            upsert_project(conn, project_name, record.get("project_type", ""))
        project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (project_name,)).fetchone()
        if not project:
            invalid += 1
            add_anomalies(
                conn,
                batch_id,
                [
                    {
                        "location": "项目匹配",
                        "source_row": record.get("source_row"),
                        "issue": f"项目不存在: {project_name}",
                        "target": person_name,
                    }
                ],
            )
            continue
        conn.execute(
            """
            INSERT INTO work_allocations (
                import_batch_id, raw_report_id, employee_id, project_id, work_date, allocated_hours,
                allocation_method, allocation_status, is_manual, confirmed_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            ON CONFLICT(raw_report_id, employee_id, project_id, allocation_method, is_manual) DO UPDATE SET
                allocated_hours = work_allocations.allocated_hours,
                updated_at = work_allocations.updated_at
            """,
            (
                batch_id,
                raw["id"],
                employee["id"],
                project["id"],
                record.get("report_date", ""),
                round(float(hours or 0), 2),
                allocation_method,
                allocation_status,
                now if allocation_status == "confirmed" else None,
                now,
                now,
            ),
        )
        allocated += 1
    if rebuild_scope:
        reapply_active_adjustments_for_scope(
            conn,
            employee_ids=rebuild_scope.get("employee_ids"),
            start_date=rebuild_scope.get("start_date"),
            end_date=rebuild_scope.get("end_date"),
        )
        rebuild_person_day_summary(
            conn,
            employee_ids=rebuild_scope.get("employee_ids"),
            start_date=rebuild_scope.get("start_date"),
            end_date=rebuild_scope.get("end_date"),
        )
    else:
        rebuild_person_day_summary(conn)
    return {
        "inserted_raw": inserted_raw,
        "duplicate_raw": duplicate_raw,
        "allocated": allocated,
        "invalid": invalid,
        "manual_confirm": manual_confirm,
    }


def scoped_employee_date_clause(alias, employee_ids=None, start_date=None, end_date=None):
    clauses = []
    values = []
    if employee_ids:
        ids = sorted({int(value) for value in employee_ids if value})
        if ids:
            clauses.append(f"{alias}.employee_id IN ({','.join('?' for _ in ids)})")
            values.extend(ids)
    if start_date:
        clauses.append(f"{alias}.work_date >= ?")
        values.append(start_date)
    if end_date:
        clauses.append(f"{alias}.work_date <= ?")
        values.append(end_date)
    return (" AND " + " AND ".join(clauses)) if clauses else "", values


def scoped_raw_clause(alias, employee_ids=None, start_date=None, end_date=None):
    clauses = []
    values = []
    if employee_ids:
        ids = sorted({int(value) for value in employee_ids if value})
        if ids:
            clauses.append(f"{alias}.employee_id IN ({','.join('?' for _ in ids)})")
            values.extend(ids)
    if start_date:
        clauses.append(f"{alias}.report_date >= ?")
        values.append(start_date)
    if end_date:
        clauses.append(f"{alias}.report_date <= ?")
        values.append(end_date)
    return (" AND " + " AND ".join(clauses)) if clauses else "", values


def upsert_person_day_status(conn, employee_id, work_date, expected_hours, detected_hours, report_status, confirmation_status):
    if not employee_id or not work_date:
        return
    now = now_text()
    calendar = calendar_for_date(conn, work_date)
    final_expected = float(expected_hours or calendar["base_expected_hours"] or 0)
    detected = round(float(detected_hours or 0), 2)
    missing = final_expected if report_status in {"pending_import", "missing_report"} and detected <= 0 else 0
    conn.execute(
        """
        INSERT INTO person_day_summary (
            employee_id, work_date, expected_hours, calendar_type, base_expected_hours,
            detected_hours, allocated_hours, unallocated_hours, leave_hours,
            exemption_hours, final_expected_hours, has_import_batch, has_report,
            missing_hours, report_status, status_tags, confirmation_status,
            created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, 0, ?, 0, 0, ?, 1, 1, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(employee_id, work_date) DO UPDATE SET
            expected_hours = excluded.expected_hours,
            calendar_type = excluded.calendar_type,
            base_expected_hours = excluded.base_expected_hours,
            detected_hours = excluded.detected_hours,
            unallocated_hours = excluded.unallocated_hours,
            final_expected_hours = excluded.final_expected_hours,
            has_import_batch = excluded.has_import_batch,
            has_report = excluded.has_report,
            missing_hours = excluded.missing_hours,
            report_status = excluded.report_status,
            status_tags = excluded.status_tags,
            confirmation_status = excluded.confirmation_status,
            updated_at = excluded.updated_at
        """,
        (
            employee_id,
            work_date,
            final_expected,
            calendar["calendar_type"],
            calendar["base_expected_hours"],
            detected,
            missing,
            final_expected,
            missing,
            report_status,
            report_status,
            confirmation_status,
            now,
            now,
        ),
    )


def calculate_day_status(
    *,
    needs_daily_report=True,
    date_has_import=False,
    has_report=False,
    allocated=0.0,
    final_expected=8.0,
    calendar_type="normal_workday",
    tags=None,
    invalid_time=False,
    unmatched_project=False,
    pending_split=False,
):
    tags = list(tags or [])
    allocated = round(float(allocated or 0), 2)
    final_expected = round(float(final_expected or 0), 2)
    non_workday_types = {"weekend", "company_rest_day", "statutory_holiday", "manual_rest_day"}
    is_non_workday = calendar_type in non_workday_types
    if not needs_daily_report:
        return "no_report_required", "not_required", tags
    if is_non_workday and allocated > 0:
        tags.append("non_workday_report")
    if invalid_time:
        tags.append("invalid_time")
        return "invalid_time", "pending_confirmation", tags
    if unmatched_project:
        return "unmatched_project", "pending_confirmation", tags
    if pending_split:
        return "pending_split", "pending_confirmation", tags
    if final_expected <= 0 and allocated > 0:
        if is_non_workday:
            return "non_workday_report", "pending_confirmation", tags
        if any(tag in tags for tag in {"full_day_leave", "partial_leave", "hourly_leave", "compensatory_leave", "exempt"}):
            tags.append("leave_day_has_work")
        status = tags[0] if tags else "exempt"
        return status, "not_required", tags
    if final_expected <= 0:
        status = tags[0] if tags else "exempt"
        return status, "not_required", tags
    if not date_has_import:
        return "pending_import", "not_required", tags
    if not has_report and allocated <= 0:
        return "missing_report", "pending_confirmation", tags
    if allocated > final_expected:
        tags.append("actual_exceeds_expected")
    elif allocated < final_expected:
        tags.append("actual_under_expected")
    return "normal", "confirmed", tags


def validate_day_hours(conn, employee_id, work_date, new_hours, exclude_allocation_ids=None):
    if not employee_id or not work_date:
        raise ValueError("缺少人员或日期，无法校验当日工时")
    try:
        new_hours = round(float(new_hours or 0), 2)
    except (TypeError, ValueError) as exc:
        raise ValueError("工时必须是数字") from exc
    if new_hours < 0:
        raise ValueError("工时不能小于 0")
    exclude_allocation_ids = [int(value) for value in (exclude_allocation_ids or []) if value]
    employee = conn.execute(
        """
        SELECT person_name, needs_daily_report, active, employee_status, hire_date, resignation_date
        FROM employees
        WHERE id = ?
        """,
        (employee_id,),
    ).fetchone()
    if not employee:
        raise ValueError("人员不存在，无法校验当日工时")
    calendar = calendar_for_date(conn, work_date)
    leave_rows = conn.execute(
        """
        SELECT exception_type, hours
        FROM leave_records
        WHERE COALESCE(is_active, 1) = 1
          AND (employee_id = ? OR person_name = ?)
          AND (work_date = ? OR report_date = ?)
        """,
        (employee_id, employee["person_name"], work_date, work_date),
    ).fetchall()
    leave_hours = 0.0
    exemption_hours = 0.0
    overtime_hours = 0.0
    for row in leave_rows:
        kind = row["exception_type"] or "full_day_leave"
        hours = float(row["hours"] if row["hours"] is not None else calendar["base_expected_hours"] or 0)
        if kind in {"full_day_leave", "partial_leave", "hourly_leave"}:
            leave_hours += hours
        elif kind in {"compensatory_leave", "exempt"}:
            exemption_hours += hours
        elif kind == "overtime":
            overtime_hours += hours
    final_expected = max(round(float(calendar["base_expected_hours"] or 0) - leave_hours - exemption_hours + overtime_hours, 2), 0.0)
    if not employee_requires_daily_report_on_date(employee, work_date):
        final_expected = 0.0
    clauses = [
        "employee_id = ?",
        "work_date = ?",
        "COALESCE(is_active, 1) = 1",
    ]
    values = [employee_id, work_date]
    if exclude_allocation_ids:
        clauses.append(f"id NOT IN ({','.join('?' for _ in exclude_allocation_ids)})")
        values.extend(exclude_allocation_ids)
    current = conn.execute(
        f"SELECT ROUND(COALESCE(SUM(allocated_hours), 0), 2) AS hours FROM work_allocations WHERE {' AND '.join(clauses)}",
        values,
    ).fetchone()
    existing_hours = round(float(current["hours"] or 0), 2)
    total_hours = round(existing_hours + new_hours, 2)
    if total_hours > 24:
        raise ValueError(f"当日真实工时 {total_hours} 小时异常，不能超过 24 小时")
    return {
        "ok": True,
        "calendar_type": calendar["calendar_type"],
        "final_expected_hours": final_expected,
        "existing_hours": existing_hours,
        "total_hours": total_hours,
        "exceeds_expected": final_expected > 0 and total_hours > final_expected + 0.01,
        "non_workday_report": calendar["calendar_type"] in {"weekend", "company_rest_day", "statutory_holiday", "manual_rest_day"} and new_hours > 0,
    }


def rebuild_person_day_summary(conn, employee_ids=None, start_date=None, end_date=None):
    now = now_text()
    if not start_date or not end_date:
        bounds = conn.execute(
            """
            SELECT MIN(work_date) AS start_date, MAX(work_date) AS end_date
            FROM (
                SELECT report_date AS work_date FROM raw_reports WHERE COALESCE(report_date, '') != ''
                UNION ALL
                SELECT work_date FROM work_allocations WHERE COALESCE(work_date, '') != ''
            )
            """
        ).fetchone()
        start_date = start_date or (bounds["start_date"] if bounds else "")
        end_date = end_date or (bounds["end_date"] if bounds else "")
    if not start_date or not end_date:
        return

    employee_where = ["1=1"]
    employee_values = []
    if employee_ids:
        ids = sorted({int(value) for value in employee_ids if value})
        if ids:
            employee_where.append(f"id IN ({','.join('?' for _ in ids)})")
            employee_values.extend(ids)
    employees = conn.execute(
        f"""
        SELECT id, person_name, department, position, group_name, hire_date, resignation_date,
               needs_daily_report, active, employee_status
        FROM employees
        WHERE {' AND '.join(employee_where)}
        ORDER BY person_name
        """,
        employee_values,
    ).fetchall()
    for work_date in date_range(start_date, end_date):
        date_has_import = conn.execute(
            "SELECT 1 FROM raw_reports WHERE report_date = ? LIMIT 1",
            (work_date,),
        ).fetchone() is not None
        calendar = calendar_for_date(conn, work_date)
        for employee in employees:
            employee_id = employee["id"]
            if not employee_in_service_on_date(employee, work_date):
                conn.execute("DELETE FROM person_day_summary WHERE employee_id = ? AND work_date = ?", (employee_id, work_date))
                continue
            leave_rows = conn.execute(
                """
                SELECT exception_type, hours, reason
                FROM leave_records
                WHERE COALESCE(is_active, 1) = 1
                  AND (employee_id = ? OR person_name = ?)
                  AND (work_date = ? OR report_date = ?)
                """,
                (employee_id, employee["person_name"], work_date, work_date),
            ).fetchall()
            leave_hours = 0.0
            exemption_hours = 0.0
            overtime_hours = 0.0
            tags = []
            for leave in leave_rows:
                kind = leave["exception_type"] or "full_day_leave"
                hours = float(leave["hours"] if leave["hours"] is not None else calendar["base_expected_hours"] or 0)
                if kind in {"full_day_leave", "partial_leave", "hourly_leave"}:
                    leave_hours += hours
                elif kind in {"compensatory_leave", "exempt"}:
                    exemption_hours += hours
                elif kind == "overtime":
                    overtime_hours += hours
                tags.append(kind)
            base_expected = float(calendar["base_expected_hours"] or 0)
            final_expected = max(round(base_expected - leave_hours - exemption_hours + overtime_hours, 2), 0.0)
            needs_report = employee_requires_daily_report_on_date(employee, work_date)
            if not needs_report:
                final_expected = 0.0
            alloc = conn.execute(
                """
            SELECT ROUND(COALESCE(SUM(allocated_hours), 0), 2) AS hours,
                   COUNT(CASE WHEN allocated_hours > 0 THEN 1 END) AS allocation_count,
                   SUM(CASE WHEN allocated_hours > 0 AND allocation_status != 'confirmed' THEN 1 ELSE 0 END) AS pending_count,
                   SUM(CASE WHEN allocated_hours > 0 AND allocation_method = 'average' THEN 1 ELSE 0 END) AS average_count,
                   SUM(CASE WHEN allocated_hours > 0 AND allocation_method = 'time_review' AND allocation_status != 'confirmed' THEN 1 ELSE 0 END) AS time_review_count,
                   SUM(CASE WHEN allocated_hours > 0 AND p.project_name LIKE '%、%' AND wa.allocation_status != 'confirmed' THEN 1 ELSE 0 END) AS split_project_count
                FROM work_allocations wa
                JOIN projects p ON p.id = wa.project_id
                WHERE wa.employee_id = ?
                  AND wa.work_date = ?
                  AND COALESCE(wa.is_active, 1) = 1
                """,
                (employee_id, work_date),
            ).fetchone()
            allocated = round(float(alloc["hours"] or 0), 2)
            has_report = conn.execute(
                "SELECT 1 FROM raw_reports WHERE employee_id = ? AND report_date = ? LIMIT 1",
                (employee_id, work_date),
            ).fetchone() is not None
            missing_time_allocation = conn.execute(
                """
                SELECT 1
                FROM raw_reports rr
                LEFT JOIN work_allocations wa ON wa.raw_report_id = rr.id AND COALESCE(wa.is_active, 1) = 1
                WHERE rr.employee_id = ?
                  AND rr.report_date = ?
                  AND wa.id IS NULL
                  AND COALESCE(rr.resolution_status, 'pending') != 'ignored'
                LIMIT 1
                """,
                (employee_id, work_date),
            ).fetchone() is not None
            confirmed_day_complete = final_expected > 0 and allocated >= round(final_expected - 0.01, 2) and (alloc["pending_count"] or 0) == 0
            invalid_time = bool((missing_time_allocation and not confirmed_day_complete) or (alloc["time_review_count"] or 0))
            unmatched_project = conn.execute(
                """
                SELECT 1 FROM anomalies
                WHERE COALESCE(status, 'pending') IN ('pending', 'processing')
                  AND employee_id = ?
                  AND work_date = ?
                  AND (location LIKE '%项目匹配%' OR issue LIKE '%项目未匹配%')
                LIMIT 1
                """,
                (employee_id, work_date),
            ).fetchone() is not None
            allocation_count = alloc["allocation_count"] or 0
            pending_count = alloc["pending_count"] or 0
            average_count = alloc["average_count"] or 0
            time_review_count = alloc["time_review_count"] or 0
            split_project_count = alloc["split_project_count"] or 0
            pending_split = bool((pending_count - time_review_count) > 0 or average_count or split_project_count or (allocation_count > 1 and average_count))
            if pending_split and pending_count > 0:
                tags.append("pending_confirmation")
            status, confirmation, tags = calculate_day_status(
                needs_daily_report=needs_report,
                date_has_import=date_has_import,
                has_report=has_report,
                allocated=allocated,
                final_expected=final_expected,
                calendar_type=calendar["calendar_type"],
                tags=tags,
                invalid_time=invalid_time,
                unmatched_project=unmatched_project,
                pending_split=pending_split,
            )
            missing = final_expected if status in {"pending_import", "missing_report"} and allocated <= 0 else 0.0
            conn.execute(
                """
                INSERT INTO person_day_summary (
                    employee_id, work_date, expected_hours, calendar_type, base_expected_hours,
                    leave_hours, exemption_hours, overtime_hours, final_expected_hours, detected_hours,
                    allocated_hours, unallocated_hours, missing_hours, has_import_batch,
                    has_report, report_status, status_tags, confirmation_status,
                    confirmed_by, confirmed_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?)
                ON CONFLICT(employee_id, work_date) DO UPDATE SET
                    expected_hours = excluded.expected_hours,
                    calendar_type = excluded.calendar_type,
                    base_expected_hours = excluded.base_expected_hours,
                    leave_hours = excluded.leave_hours,
                    exemption_hours = excluded.exemption_hours,
                    overtime_hours = excluded.overtime_hours,
                    final_expected_hours = excluded.final_expected_hours,
                    detected_hours = excluded.detected_hours,
                    allocated_hours = excluded.allocated_hours,
                    unallocated_hours = excluded.unallocated_hours,
                    missing_hours = excluded.missing_hours,
                    has_import_batch = excluded.has_import_batch,
                    has_report = excluded.has_report,
                    report_status = excluded.report_status,
                    status_tags = excluded.status_tags,
                    confirmation_status = CASE
                        WHEN person_day_summary.confirmation_status = 'confirmed' AND excluded.report_status = 'normal'
                        THEN person_day_summary.confirmation_status
                        ELSE excluded.confirmation_status
                    END,
                    confirmed_by = CASE
                        WHEN person_day_summary.confirmation_status = 'confirmed' AND excluded.report_status = 'normal'
                        THEN person_day_summary.confirmed_by
                        ELSE excluded.confirmed_by
                    END,
                    confirmed_at = CASE
                        WHEN person_day_summary.confirmation_status = 'confirmed' AND excluded.report_status = 'normal'
                        THEN person_day_summary.confirmed_at
                        ELSE excluded.confirmed_at
                    END,
                    updated_at = excluded.updated_at
                """,
                (
                    employee_id,
                    work_date,
                    final_expected,
                    calendar["calendar_type"],
                    base_expected,
                    round(leave_hours, 2),
                    round(exemption_hours, 2),
                    round(overtime_hours, 2),
                    final_expected,
                    allocated,
                    allocated,
                    missing,
                    missing,
                    1 if date_has_import else 0,
                    1 if has_report else 0,
                    status,
                    ",".join(dict.fromkeys(tags)),
                    confirmation,
                    now,
                    now,
                ),
            )
    rebuild_standard_work_allocations(conn, employee_ids=employee_ids, start_date=start_date, end_date=end_date)


def rebuild_standard_work_allocations(conn, employee_ids=None, start_date=None, end_date=None):
    now = now_text()
    if not start_date or not end_date:
        bounds = conn.execute(
            """
            SELECT MIN(work_date) AS start_date, MAX(work_date) AS end_date
            FROM (
                SELECT work_date FROM person_day_summary WHERE COALESCE(work_date, '') != ''
                UNION ALL
                SELECT work_date FROM work_allocations WHERE COALESCE(work_date, '') != ''
            )
            """
        ).fetchone()
        start_date = start_date or (bounds["start_date"] if bounds else "")
        end_date = end_date or (bounds["end_date"] if bounds else "")
    if not start_date or not end_date:
        return

    ids = sorted({int(value) for value in employee_ids or [] if value})
    employee_clause = ""
    wa_employee_clause = ""
    employee_values = []
    if ids:
        employee_clause = f" AND employee_id IN ({','.join('?' for _ in ids)})"
        wa_employee_clause = f" AND wa.employee_id IN ({','.join('?' for _ in ids)})"
        employee_values = ids

    conn.execute(
        f"""
        DELETE FROM standard_work_allocations
        WHERE work_date >= ? AND work_date <= ? {employee_clause}
        """,
        [start_date, end_date, *employee_values],
    )
    rows = conn.execute(
        f"""
        SELECT wa.id AS source_allocation_id,
               wa.employee_id,
               wa.work_date,
               wa.project_id,
               ROUND(wa.allocated_hours, 2) AS actual_hours,
               pds.final_expected_hours AS expected_hours
        FROM work_allocations wa
        JOIN projects p ON p.id = wa.project_id
        JOIN person_day_summary pds ON pds.employee_id = wa.employee_id AND pds.work_date = wa.work_date
        WHERE wa.work_date >= ?
          AND wa.work_date <= ?
          {wa_employee_clause}
          AND COALESCE(wa.is_active, 1) = 1
          AND wa.allocation_status = 'confirmed'
          AND wa.allocated_hours > 0
          AND p.project_name NOT LIKE '%、%'
        ORDER BY wa.employee_id, wa.work_date, wa.id
        """,
        [start_date, end_date, *employee_values],
    ).fetchall()

    grouped = {}
    for row in rows:
        grouped.setdefault((row["employee_id"], row["work_date"]), []).append(row)
    for (employee_id, work_date), items in grouped.items():
        expected = round(float(items[0]["expected_hours"] or 0), 2)
        actual_total = round(sum(float(item["actual_hours"] or 0) for item in items), 2)
        if expected <= 0 or actual_total <= 0:
            continue
        remaining = expected
        for index, item in enumerate(items):
            actual = round(float(item["actual_hours"] or 0), 2)
            ratio = round(actual / actual_total, 6) if actual_total else 0.0
            if index == len(items) - 1:
                standard = round(remaining, 2)
            else:
                standard = round(expected * ratio, 2)
                remaining = round(remaining - standard, 2)
            conn.execute(
                """
                INSERT INTO standard_work_allocations (
                    source_allocation_id, employee_id, work_date, project_id,
                    actual_hours, actual_ratio, expected_hours, standard_hours,
                    calc_status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'generated', ?, ?)
                ON CONFLICT(source_allocation_id) DO UPDATE SET
                    employee_id = excluded.employee_id,
                    work_date = excluded.work_date,
                    project_id = excluded.project_id,
                    actual_hours = excluded.actual_hours,
                    actual_ratio = excluded.actual_ratio,
                    expected_hours = excluded.expected_hours,
                    standard_hours = excluded.standard_hours,
                    calc_status = excluded.calc_status,
                    updated_at = excluded.updated_at
                """,
                (
                    item["source_allocation_id"],
                    employee_id,
                    work_date,
                    item["project_id"],
                    actual,
                    ratio,
                    expected,
                    standard,
                    now,
                    now,
                ),
            )


def record_adjustment_history(conn, report_date, person_name, project_name, old_hours, new_hours, reason, operator="system"):
    employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
    project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (project_name,)).fetchone()
    allocation = None
    if employee and project:
        allocation = conn.execute(
            """
            SELECT id FROM work_allocations
            WHERE employee_id = ? AND project_id = ? AND work_date = ?
            ORDER BY updated_at DESC LIMIT 1
            """,
            (employee["id"], project["id"], report_date),
        ).fetchone()
    conn.execute(
        """
        INSERT INTO adjustment_history (
            allocation_id, raw_report_id, employee_id, work_date, project_id, old_project_id, new_project_id, old_hours, new_hours,
            adjustment_reason, operator, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            allocation["id"] if allocation else None,
            None,
            employee["id"] if employee else None,
            report_date,
            project["id"] if project else None,
            project["id"] if project else None,
            project["id"] if project else None,
            round(float(old_hours or 0), 2),
            round(float(new_hours or 0), 2),
            reason or "",
            operator or "system",
            now_text(),
        ),
    )


def adjust_work_allocation(conn, allocation_id, new_hours=None, new_project_name=None, reason="", operator="system", require_confirmation=True):
    row = conn.execute(
        """
        SELECT wa.*, e.person_name, p.project_name
        FROM work_allocations wa
        JOIN employees e ON e.id = wa.employee_id
        JOIN projects p ON p.id = wa.project_id
        WHERE wa.id = ?
        """,
        (allocation_id,),
    ).fetchone()
    if not row:
        raise ValueError("工时分配记录不存在")
    reason = str(reason or "").strip() or "调整工时分配"

    old_hours = round(float(row["allocated_hours"] or 0), 2)
    target_hours = old_hours if new_hours is None else round(float(new_hours), 2)
    if target_hours < 0:
        raise ValueError("工时不能小于 0")

    old_project_id = row["project_id"]
    new_project_id = old_project_id
    if new_project_name:
        upsert_project(conn, new_project_name, "")
        project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (new_project_name,)).fetchone()
        if not project:
            raise ValueError("目标项目不存在")
        new_project_id = project["id"]

    other = conn.execute(
        """
        SELECT ROUND(COALESCE(SUM(allocated_hours), 0), 2) AS hours
        FROM work_allocations
        WHERE employee_id = ? AND work_date = ? AND id != ?
        """,
        (row["employee_id"], row["work_date"], allocation_id),
    ).fetchone()
    validate_day_hours(conn, row["employee_id"], row["work_date"], target_hours, [allocation_id])

    now = now_text()
    allocation_status = "cancelled" if target_hours <= 0 else ("pending_confirmation" if require_confirmation else "confirmed")
    confirmed_at = None if require_confirmation else now
    conn.execute(
        """
        UPDATE work_allocations
        SET project_id = ?, allocated_hours = ?, allocation_method = 'manual',
            allocation_status = ?, is_manual = 1, is_active = ?, confirmed_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (new_project_id, target_hours, allocation_status, 0 if target_hours <= 0 else 1, confirmed_at, now, allocation_id),
    )
    conn.execute(
        """
        INSERT INTO adjustment_history (
            allocation_id, raw_report_id, employee_id, work_date, project_id,
            old_project_id, new_project_id, old_hours, new_hours,
            adjustment_reason, operator, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            allocation_id,
            row["raw_report_id"],
            row["employee_id"],
            row["work_date"],
            new_project_id,
            old_project_id,
            new_project_id,
            old_hours,
            target_hours,
            reason,
            operator or "system",
            now,
        ),
    )
    rebuild_person_day_summary(conn, employee_ids=[row["employee_id"]], start_date=row["work_date"], end_date=row["work_date"])
    return {
        "allocation_id": allocation_id,
        "old_hours": old_hours,
        "new_hours": target_hours,
        "allocation_status": allocation_status,
        "requires_confirmation": require_confirmation,
    }


def rows_to_dicts(cursor):
    return [dict(row) for row in cursor.fetchall()]


def chunked(values, size=500):
    values = list(values or [])
    for index in range(0, len(values), size):
        yield values[index : index + size]


def upsert_leave_record(
    conn,
    report_date,
    person_name,
    reason="请假",
    exception_type="full_day_leave",
    hours=None,
    source_import_batch_id=None,
    source_raw_report_id=None,
    source_type="manual",
    remark=None,
):
    if not report_date or not person_name:
        return
    now = now_text()
    employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
    employee_id = employee["id"] if employee else None
    calendar = calendar_for_date(conn, report_date)
    if hours is None:
        if exception_type in {"full_day_leave", "compensatory_leave", "exempt"}:
            hours = float(calendar["base_expected_hours"] or 0)
        else:
            raise ValueError("请填写考勤例外小时数")
    normalized_hours = round(float(hours or 0), 2)
    existing = conn.execute(
        """
        SELECT id
        FROM leave_records
        WHERE report_date = ? AND person_name = ?
        ORDER BY COALESCE(is_active, 1) DESC, id DESC
        LIMIT 1
        """,
        (report_date, person_name),
    ).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE leave_records
            SET reason = ?,
                employee_id = ?,
                work_date = ?,
                exception_type = ?,
                hours = ?,
                is_active = 1,
                source_import_batch_id = ?,
                source_raw_report_id = ?,
                source_type = ?,
                remark = COALESCE(?, remark),
                updated_at = ?
            WHERE id = ?
            """,
            (
                reason or "请假",
                employee_id,
                report_date,
                exception_type,
                normalized_hours,
                source_import_batch_id,
                source_raw_report_id,
                source_type or "manual",
                remark,
                now,
                existing["id"],
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO leave_records (
                report_date, person_name, reason, employee_id, work_date,
                exception_type, hours, is_active, source_import_batch_id,
                source_raw_report_id, source_type, remark, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
            """,
            (
                report_date,
                person_name,
                reason or "请假",
                employee_id,
                report_date,
                exception_type,
                normalized_hours,
                source_import_batch_id,
                source_raw_report_id,
                source_type or "manual",
                remark or "",
                now,
                now,
            ),
        )
    if employee_id:
        rebuild_person_day_summary(conn, employee_ids=[employee_id], start_date=report_date, end_date=report_date)


def delete_leave_record(conn, report_date, person_name):
    if not report_date or not person_name:
        return 0
    employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (person_name,)).fetchone()
    count = conn.execute(
        """
        UPDATE leave_records
        SET is_active = 0, updated_at = ?
        WHERE report_date = ? AND person_name = ? AND COALESCE(is_active, 1) = 1
        """,
        (now_text(), report_date, person_name),
    ).rowcount
    if employee:
        rebuild_person_day_summary(conn, employee_ids=[employee["id"]], start_date=report_date, end_date=report_date)
    return count


def employee_lookup(conn):
    rows = conn.execute("SELECT person_name, position, group_name FROM employees WHERE active = 1").fetchall()
    return {
        row["person_name"]: {"position": row["position"], "group_name": row["group_name"]}
        for row in rows
    }


def upsert_employee(
    conn,
    person_name,
    position="",
    group_name="",
    employee_status="",
    department="",
    phone="",
    office_location="",
    hire_date="",
    resignation_date="",
    birth_date="",
    needs_daily_report=None,
):
    if not person_name:
        return
    normalized_status = employee_status or ""
    force_no_report = normalized_status == "停用"
    report_flag = 1 if needs_daily_report is None else (1 if needs_daily_report else 0)
    if force_no_report:
        report_flag = 0
        needs_daily_report = 0
    report_update_sql = (
        "needs_daily_report = excluded.needs_daily_report,"
        if needs_daily_report is not None
        else "needs_daily_report = employees.needs_daily_report,"
    )
    conn.execute(
        f"""
        INSERT INTO employees (
            person_name, employee_status, department, position, group_name, phone,
            office_location, hire_date, resignation_date, birth_date, needs_daily_report, active, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        ON CONFLICT(person_name) DO UPDATE SET
            employee_status = CASE WHEN excluded.employee_status != '' THEN excluded.employee_status ELSE employees.employee_status END,
            department = CASE WHEN excluded.department != '' THEN excluded.department ELSE employees.department END,
            position = CASE WHEN excluded.position != '' THEN excluded.position ELSE employees.position END,
            group_name = CASE WHEN excluded.group_name != '' THEN excluded.group_name ELSE employees.group_name END,
            phone = CASE WHEN excluded.phone != '' THEN excluded.phone ELSE employees.phone END,
            office_location = CASE WHEN excluded.office_location != '' THEN excluded.office_location ELSE employees.office_location END,
            hire_date = CASE WHEN excluded.hire_date != '' THEN excluded.hire_date ELSE employees.hire_date END,
            resignation_date = CASE WHEN excluded.resignation_date != '' THEN excluded.resignation_date ELSE employees.resignation_date END,
            birth_date = CASE WHEN excluded.birth_date != '' THEN excluded.birth_date ELSE employees.birth_date END,
            {report_update_sql}
            active = 1,
            updated_at = excluded.updated_at
        """,
        (
            person_name,
            employee_status or "",
            department or "",
            position or "",
            group_name or department or "",
            phone or "",
            office_location or "",
            hire_date or "",
            resignation_date or "",
            birth_date or "",
            report_flag,
            now_text(),
        ),
    )


def delete_employee(conn, person_name):
    if not person_name:
        return 0
    return conn.execute(
        "UPDATE employees SET active = 0, updated_at = ? WHERE person_name = ?",
        (now_text(), person_name),
    ).rowcount


def upsert_project(conn, project_name, project_type=""):
    if not project_name:
        return
    conn.execute(
        """
        INSERT INTO projects (project_name, project_type, status, updated_at)
        VALUES (?, ?, '进行中', ?)
        ON CONFLICT(project_name) DO UPDATE SET
            project_type = CASE WHEN excluded.project_type != '' THEN excluded.project_type ELSE projects.project_type END,
            updated_at = excluded.updated_at
        """,
        (project_name, project_type or "", now_text()),
    )


def seed_project_aliases(conn):
    defaults = [
        ("北川", "佛山北川"),
        ("宁波夏宝", "浙江夏宝电器"),
        ("德业", "宁波德业"),
    ]
    for alias_name, standard_name in defaults:
        conn.execute(
            """
            INSERT OR IGNORE INTO project_aliases (alias_name, standard_name, active, updated_at)
            VALUES (?, ?, 1, ?)
            """,
            (alias_name, standard_name, now_text()),
        )


def project_alias_lookup(conn):
    rows = conn.execute(
        "SELECT alias_name, standard_name FROM project_aliases WHERE active = 1"
    ).fetchall()
    return {row["alias_name"]: row["standard_name"] for row in rows}


def upsert_project_alias(conn, alias_name, standard_name, active=1):
    if not alias_name or not standard_name:
        return
    conn.execute(
        """
        INSERT INTO project_aliases (alias_name, standard_name, active, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(alias_name) DO UPDATE SET
            standard_name = excluded.standard_name,
            active = excluded.active,
            updated_at = excluded.updated_at
        """,
        (alias_name, standard_name, 1 if active else 0, now_text()),
    )


def create_batch(conn, filename, source_hash):
    cursor = conn.execute(
        """
        INSERT INTO import_batches (filename, source_hash, imported_at, status)
        VALUES (?, ?, ?, '处理中')
        """,
        (filename, source_hash, now_text()),
    )
    return cursor.lastrowid


def finish_batch(conn, batch_id, total_rows, inserted, updated, skipped, anomaly_count, status="成功"):
    conn.execute(
        """
        UPDATE import_batches
        SET total_rows = ?, inserted_count = ?, updated_count = ?, skipped_count = ?,
            anomaly_count = ?, status = ?
        WHERE id = ?
        """,
        (total_rows, inserted, updated, skipped, anomaly_count, status, batch_id),
    )


def add_anomalies(conn, batch_id, anomalies):
    now = now_text()
    for item in anomalies:
        employee_id = item.get("employee_id")
        employee_name = item.get("employee_name") or item.get("person_name")
        if not employee_id and employee_name:
            employee = conn.execute("SELECT id FROM employees WHERE person_name = ?", (employee_name,)).fetchone()
            employee_id = employee["id"] if employee else None
        work_date = item.get("work_date", "")
        location = item.get("location", "")
        issue = item.get("issue", "")
        target = item.get("target", "")
        business_key = item.get("business_key") or "|".join(
            [str(location), str(work_date), str(employee_id or ""), str(issue), str(target)]
        )
        conn.execute(
            """
            INSERT INTO anomalies (
                batch_id, employee_id, work_date, location, source_row, issue, target,
                status, business_key, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(business_key, status) DO UPDATE SET
                batch_id = excluded.batch_id,
                source_row = excluded.source_row,
                created_at = excluded.created_at
            """,
            (
                batch_id,
                employee_id,
                work_date,
                location,
                item.get("source_row"),
                issue,
                target,
                business_key,
                now,
            ),
        )


def apply_employee_profiles(conn):
    return 0


def normalize_existing_project_names(conn):
    aliases = project_alias_lookup(conn)
    names = {row["project_name"] for row in conn.execute("SELECT project_name FROM projects").fetchall()}
    for name in names:
        parts = [part.strip() for part in re.split(r"[,，、/]+", name or "") if part.strip()]
        normalized = "、".join(dict.fromkeys([aliases.get(part, part) for part in parts]))
        if normalized and normalized != name:
            old_project = conn.execute("SELECT * FROM projects WHERE project_name = ?", (name,)).fetchone()
            if not old_project:
                continue
            conn.execute(
                """
                INSERT INTO projects (project_name, project_type, owner, status, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_name) DO UPDATE SET
                    project_type = CASE WHEN excluded.project_type != '' THEN excluded.project_type ELSE projects.project_type END,
                    updated_at = excluded.updated_at
                """,
                (
                    normalized,
                    old_project["project_type"],
                    old_project["owner"],
                    old_project["status"],
                    now_text(),
                ),
            )
            new_project = conn.execute("SELECT id FROM projects WHERE project_name = ?", (normalized,)).fetchone()
            conn.execute(
                "UPDATE work_allocations SET project_id = ?, updated_at = ? WHERE project_id = ?",
                (new_project["id"], now_text(), old_project["id"]),
            )
    rebuild_person_day_summary(conn)
    rebuild_standard_work_allocations(conn)
    rebuild_final_work_entries_view(conn)


def scope_summary(conn, employee_ids, start_date, end_date):
    allocation_clause, allocation_values = scoped_employee_date_clause("wa", employee_ids, start_date, end_date)
    raw_clause, raw_values = scoped_raw_clause("rr", employee_ids, start_date, end_date)
    confirmed = conn.execute(
        f"""
        SELECT COUNT(*) AS count
        FROM work_allocations wa
        WHERE 1=1 {allocation_clause}
          AND wa.allocation_status = 'confirmed'
        """,
        allocation_values,
    ).fetchone()["count"]
    adjustments = conn.execute(
        f"""
        SELECT COUNT(*) AS count
        FROM adjustment_history ah
        WHERE COALESCE(ah.is_active, 1) = 1
          AND ah.employee_id IN ({','.join('?' for _ in employee_ids)})
          AND ah.work_date >= ?
          AND ah.work_date <= ?
        """,
        [*employee_ids, start_date, end_date],
    ).fetchone()["count"] if employee_ids and start_date and end_date else 0
    raw_count = conn.execute(
        f"SELECT COUNT(*) AS count FROM raw_reports rr WHERE 1=1 {raw_clause}",
        raw_values,
    ).fetchone()["count"]
    people_dates = rows_to_dicts(
        conn.execute(
            f"""
            SELECT e.person_name, rr.report_date
            FROM raw_reports rr
            JOIN employees e ON e.id = rr.employee_id
            WHERE 1=1 {raw_clause}
            GROUP BY e.person_name, rr.report_date
            ORDER BY rr.report_date, e.person_name
            """,
            raw_values,
        )
    )
    return {
        "raw_reports": raw_count,
        "confirmed_allocations": confirmed,
        "active_adjustments": adjustments,
        "people_dates": people_dates,
    }


def invalidate_adjustments_for_scope(conn, employee_ids, start_date, end_date, reason):
    if not employee_ids or not start_date or not end_date:
        return 0
    placeholders = ",".join("?" for _ in employee_ids)
    return conn.execute(
        f"""
        UPDATE adjustment_history
        SET is_active = 0,
            invalidated_at = ?,
            invalidated_reason = ?,
            allocation_id = NULL,
            raw_report_id = NULL
        WHERE COALESCE(is_active, 1) = 1
          AND employee_id IN ({placeholders})
          AND work_date >= ?
          AND work_date <= ?
          AND project_id IS NULL
        """,
        [now_text(), reason or "覆盖日期范围重新导入", *employee_ids, start_date, end_date],
    ).rowcount


def clear_report_scope(conn, employee_ids, start_date, end_date, reason="覆盖日期范围重新导入"):
    if not employee_ids or not start_date or not end_date:
        return {
            "invalidated_adjustments": 0,
            "deleted_raw_reports": 0,
            "deleted_allocations": 0,
            "preserved_manual_allocations": 0,
            "deleted_anomalies": 0,
            "deleted_semantic": 0,
        }
    ids = sorted({int(value) for value in employee_ids if value})
    placeholders = ",".join("?" for _ in ids)
    allocation_ids = [
        row["id"]
        for row in conn.execute(
            f"""
            SELECT id
            FROM work_allocations
            WHERE employee_id IN ({placeholders})
              AND work_date >= ?
              AND work_date <= ?
            """,
            [*ids, start_date, end_date],
        ).fetchall()
    ]
    preserved_manual_allocations = conn.execute(
        f"""
        UPDATE work_allocations
        SET raw_report_id = NULL,
            updated_at = ?
        WHERE employee_id IN ({placeholders})
          AND work_date >= ?
          AND work_date <= ?
          AND COALESCE(is_manual, 0) = 1
          AND COALESCE(is_active, 1) = 1
        """,
        [now_text(), *ids, start_date, end_date],
    ).rowcount
    raw_ids = [
        row["id"]
        for row in conn.execute(
            f"""
            SELECT id
            FROM raw_reports
            WHERE employee_id IN ({placeholders})
              AND report_date >= ?
              AND report_date <= ?
            """,
            [*ids, start_date, end_date],
        ).fetchall()
    ]
    batch_ids = []
    if raw_ids:
        batch_ids = [
            row["import_batch_id"]
            for row in conn.execute(
                f"SELECT DISTINCT import_batch_id FROM raw_reports WHERE id IN ({','.join('?' for _ in raw_ids)})",
                raw_ids,
            ).fetchall()
            if row["import_batch_id"]
        ]
    invalidated = invalidate_adjustments_for_scope(conn, ids, start_date, end_date, reason)
    deleted_semantic = 0
    if allocation_ids:
        allocation_placeholders = ",".join("?" for _ in allocation_ids)
        conn.execute(
            f"DELETE FROM standard_work_allocations WHERE source_allocation_id IN ({allocation_placeholders})",
            allocation_ids,
        )
        deleted_semantic = conn.execute(
            f"DELETE FROM semantic_analysis WHERE entry_id IN ({allocation_placeholders})",
            allocation_ids,
        ).rowcount
    deleted_allocations = conn.execute(
        f"""
        DELETE FROM work_allocations
        WHERE employee_id IN ({placeholders})
          AND work_date >= ?
          AND work_date <= ?
          AND COALESCE(is_manual, 0) = 0
        """,
        [*ids, start_date, end_date],
    ).rowcount
    deleted_raw = conn.execute(
        f"""
        DELETE FROM raw_reports
        WHERE employee_id IN ({placeholders})
          AND report_date >= ?
          AND report_date <= ?
        """,
        [*ids, start_date, end_date],
    ).rowcount
    deleted_anomalies = conn.execute(
        f"""
        DELETE FROM anomalies
        WHERE employee_id IN ({placeholders})
          AND work_date >= ?
          AND work_date <= ?
        """,
        [*ids, start_date, end_date],
    ).rowcount
    rebuild_person_day_summary(conn, ids, start_date, end_date)
    return {
        "invalidated_adjustments": invalidated,
        "deleted_raw_reports": deleted_raw,
        "deleted_allocations": deleted_allocations,
        "preserved_manual_allocations": preserved_manual_allocations,
        "deleted_anomalies": deleted_anomalies,
        "deleted_semantic": deleted_semantic,
    }


def delete_import_batch(conn, batch_id):
    batch = conn.execute("SELECT * FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
    if not batch:
        return None
    if str(batch["filename"] or "") == "手动补录":
        return delete_manual_import_batch(conn, batch_id)
    affected_pairs = [
        (row["employee_id"], row["report_date"])
        for row in conn.execute(
            """
            SELECT DISTINCT employee_id, report_date
            FROM raw_reports
            WHERE import_batch_id = ?
              AND employee_id IS NOT NULL
              AND COALESCE(report_date, '') != ''
            """,
            (batch_id,),
        ).fetchall()
    ]
    affected_pairs.extend(
        [
            (row["employee_id"], row["work_date"])
            for row in conn.execute(
                """
                SELECT DISTINCT employee_id, work_date
                FROM work_allocations
                WHERE import_batch_id = ?
                  AND employee_id IS NOT NULL
                  AND COALESCE(work_date, '') != ''
                """,
                (batch_id,),
            ).fetchall()
        ]
    )
    batch_dates = [
        row["report_date"]
        for row in conn.execute(
            """
            SELECT DISTINCT report_date
            FROM raw_reports
            WHERE import_batch_id = ?
              AND COALESCE(report_date, '') != ''
            """,
            (batch_id,),
        ).fetchall()
    ]
    if batch_dates:
        for date_chunk in chunked(batch_dates):
            date_placeholders = ",".join("?" for _ in date_chunk)
            affected_pairs.extend(
                [
                    (row["employee_id"], row["work_date"])
                    for row in conn.execute(
                        f"""
                        SELECT DISTINCT employee_id, work_date
                        FROM person_day_summary
                        WHERE work_date IN ({date_placeholders})
                        """,
                        date_chunk,
                    ).fetchall()
                ]
            )
    affected_pairs = sorted(set(affected_pairs))
    raw_ids = [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM raw_reports WHERE import_batch_id = ?",
            (batch_id,),
        ).fetchall()
    ]
    allocation_ids = [
        row["id"]
        for row in conn.execute(
            """
            SELECT wa.id
            FROM work_allocations wa
            LEFT JOIN raw_reports rr ON rr.id = wa.raw_report_id
            WHERE wa.import_batch_id = ?
               OR rr.import_batch_id = ?
            """,
            (batch_id, batch_id),
        ).fetchall()
    ]
    deleted_semantic = 0
    deleted_standard = 0
    if allocation_ids:
        for allocation_chunk in chunked(allocation_ids):
            placeholders = ",".join("?" for _ in allocation_chunk)
            deleted_standard += conn.execute(
                f"DELETE FROM standard_work_allocations WHERE source_allocation_id IN ({placeholders})",
                allocation_chunk,
            ).rowcount
            deleted_semantic += conn.execute(
                f"DELETE FROM semantic_analysis WHERE entry_id IN ({placeholders})",
                allocation_chunk,
            ).rowcount
    invalidated_adjustments = 0
    if allocation_ids:
        for allocation_chunk in chunked(allocation_ids):
            placeholders = ",".join("?" for _ in allocation_chunk)
            invalidated_adjustments += conn.execute(
                f"""
                UPDATE adjustment_history
                SET is_active = 0,
                    invalidated_at = CASE
                        WHEN COALESCE(invalidated_at, '') = '' THEN ?
                        ELSE invalidated_at
                    END,
                    invalidated_reason = CASE
                        WHEN COALESCE(invalidated_reason, '') = '' THEN ?
                        ELSE invalidated_reason
                    END,
                    allocation_id = NULL,
                    raw_report_id = NULL
                WHERE allocation_id IN ({placeholders})
                """,
                [now_text(), "删除导入批次后失效", *allocation_chunk],
            ).rowcount
    if raw_ids:
        for raw_chunk in chunked(raw_ids):
            placeholders = ",".join("?" for _ in raw_chunk)
            invalidated_adjustments += conn.execute(
                f"""
                UPDATE adjustment_history
                SET is_active = 0,
                    invalidated_at = CASE
                        WHEN COALESCE(invalidated_at, '') = '' THEN ?
                        ELSE invalidated_at
                    END,
                    invalidated_reason = CASE
                        WHEN COALESCE(invalidated_reason, '') = '' THEN ?
                        ELSE invalidated_reason
                    END,
                    allocation_id = NULL,
                    raw_report_id = NULL
                WHERE raw_report_id IN ({placeholders})
                """,
                [now_text(), "删除导入批次后失效", *raw_chunk],
            ).rowcount
    deleted_leave_records = 0
    deleted_leave_records += conn.execute(
        """
        UPDATE leave_records
        SET is_active = 0,
            remark = CASE
                WHEN COALESCE(remark, '') = '' THEN '删除导入批次后同步取消'
                ELSE remark || '；删除导入批次后同步取消'
            END,
            updated_at = ?
        WHERE COALESCE(is_active, 1) = 1
          AND source_import_batch_id = ?
        """,
        (now_text(), batch_id),
    ).rowcount
    if raw_ids:
        for raw_chunk in chunked(raw_ids):
            placeholders = ",".join("?" for _ in raw_chunk)
            deleted_leave_records += conn.execute(
                f"""
                UPDATE leave_records
                SET is_active = 0,
                    remark = CASE
                        WHEN COALESCE(remark, '') = '' THEN '删除导入批次后同步取消'
                        ELSE remark || '；删除导入批次后同步取消'
                    END,
                    updated_at = ?
                WHERE COALESCE(is_active, 1) = 1
                  AND source_raw_report_id IN ({placeholders})
                """,
                [now_text(), *raw_chunk],
            ).rowcount
    if batch_dates:
        for date_chunk in chunked(batch_dates):
            placeholders = ",".join("?" for _ in date_chunk)
            deleted_leave_records += conn.execute(
                f"""
                UPDATE leave_records
                SET is_active = 0,
                    remark = CASE
                        WHEN COALESCE(remark, '') = '' THEN '删除导入批次后同步取消'
                        ELSE remark || '；删除导入批次后同步取消'
                    END,
                    updated_at = ?
                WHERE COALESCE(is_active, 1) = 1
                  AND COALESCE(source_type, '') = ''
                  AND (work_date IN ({placeholders}) OR report_date IN ({placeholders}))
                """,
                [now_text(), *date_chunk, *date_chunk],
            ).rowcount
    deleted_allocations = conn.execute(
        "DELETE FROM work_allocations WHERE import_batch_id = ?",
        (batch_id,),
    ).rowcount
    if raw_ids:
        for raw_chunk in chunked(raw_ids):
            placeholders = ",".join("?" for _ in raw_chunk)
            deleted_allocations += conn.execute(
                f"DELETE FROM work_allocations WHERE raw_report_id IN ({placeholders})",
                raw_chunk,
            ).rowcount
    deleted_raw = conn.execute("DELETE FROM raw_reports WHERE import_batch_id = ?", (batch_id,)).rowcount
    deleted_anomalies = conn.execute("DELETE FROM anomalies WHERE batch_id = ?", (batch_id,)).rowcount
    conn.execute("DELETE FROM import_batches WHERE id = ?", (batch_id,))
    deleted_summaries = 0
    rebuilt_summaries = 0
    for employee_id, work_date in affected_pairs:
        remaining = conn.execute(
            """
            SELECT
                EXISTS(
                    SELECT 1 FROM raw_reports
                    WHERE employee_id = ? AND report_date = ?
                ) AS has_raw,
                EXISTS(
                    SELECT 1 FROM work_allocations
                    WHERE employee_id = ? AND work_date = ?
                      AND COALESCE(is_active, 1) = 1
                      AND allocated_hours > 0
                ) AS has_allocation,
                EXISTS(
                    SELECT 1 FROM leave_records
                    WHERE COALESCE(is_active, 1) = 1
                      AND employee_id = ?
                      AND (work_date = ? OR report_date = ?)
                ) AS has_leave
            """,
            (employee_id, work_date, employee_id, work_date, employee_id, work_date, work_date),
        ).fetchone()
        if remaining["has_raw"] or remaining["has_allocation"] or remaining["has_leave"]:
            rebuild_person_day_summary(conn, [employee_id], work_date, work_date)
            rebuilt_summaries += 1
        else:
            deleted_summaries += conn.execute(
                "DELETE FROM person_day_summary WHERE employee_id = ? AND work_date = ?",
                (employee_id, work_date),
            ).rowcount
    return {
        "batch_id": batch_id,
        "deleted_raw_reports": deleted_raw,
        "deleted_allocations": deleted_allocations,
        "invalidated_adjustments": invalidated_adjustments,
        "deleted_adjustments": 0,
        "deleted_anomalies": deleted_anomalies,
        "deleted_leave_records": deleted_leave_records,
        "deleted_semantic": deleted_semantic,
        "deleted_standard_allocations": deleted_standard,
        "deleted_summaries": deleted_summaries,
        "rebuilt_summaries": rebuilt_summaries,
    }


def delete_manual_import_batch(conn, batch_id):
    batch = conn.execute("SELECT * FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
    if not batch:
        return None
    allocation_rows = conn.execute(
        """
        SELECT id, employee_id, work_date
        FROM work_allocations
        WHERE import_batch_id = ?
          AND COALESCE(is_manual, 0) = 1
        """,
        (batch_id,),
    ).fetchall()
    if not allocation_rows:
        allocation_rows = conn.execute(
            """
            SELECT DISTINCT wa.id, wa.employee_id, wa.work_date
            FROM work_allocations wa
            JOIN adjustment_history ah ON ah.allocation_id = wa.id
            WHERE COALESCE(wa.is_manual, 0) = 1
              AND COALESCE(wa.is_active, 1) = 1
              AND ABS(strftime('%s', ah.created_at) - strftime('%s', ?)) <= 2
            """,
            (batch["imported_at"],),
        ).fetchall()
    if not allocation_rows:
        allocation_rows = conn.execute(
            """
            SELECT DISTINCT wa.id, wa.employee_id, wa.work_date
            FROM adjustment_history ah
            JOIN work_allocations wa
              ON wa.employee_id = ah.employee_id
             AND wa.work_date = ah.work_date
             AND ROUND(COALESCE(wa.allocated_hours, 0), 2) = ROUND(COALESCE(ah.new_hours, 0), 2)
            JOIN projects current_project ON current_project.id = wa.project_id
            LEFT JOIN projects history_project
              ON history_project.id = COALESCE(ah.new_project_id, ah.project_id, ah.old_project_id)
            LEFT JOIN project_aliases alias
              ON alias.alias_name = history_project.project_name
             AND COALESCE(alias.active, 1) = 1
            WHERE COALESCE(wa.is_manual, 0) = 1
              AND COALESCE(wa.is_active, 1) = 1
              AND COALESCE(ah.employee_id, 0) != 0
              AND COALESCE(ah.work_date, '') != ''
              AND ABS(strftime('%s', ah.created_at) - strftime('%s', ?)) <= 2
              AND (
                    wa.project_id = COALESCE(ah.new_project_id, ah.project_id, ah.old_project_id)
                 OR current_project.project_name = history_project.project_name
                 OR current_project.project_name = alias.standard_name
              )
            """,
            (batch["imported_at"],),
        ).fetchall()
    allocation_ids = [row["id"] for row in allocation_rows]
    affected_pairs = sorted({
        (row["employee_id"], row["work_date"])
        for row in allocation_rows
        if row["employee_id"] and row["work_date"]
    })
    deleted_standard = 0
    deleted_semantic = 0
    invalidated_adjustments = 0
    if allocation_ids:
        for allocation_chunk in chunked(allocation_ids):
            placeholders = ",".join("?" for _ in allocation_chunk)
            deleted_standard += conn.execute(
                f"DELETE FROM standard_work_allocations WHERE source_allocation_id IN ({placeholders})",
                allocation_chunk,
            ).rowcount
            deleted_semantic += conn.execute(
                f"DELETE FROM semantic_analysis WHERE entry_id IN ({placeholders})",
                allocation_chunk,
            ).rowcount
            invalidated_adjustments += conn.execute(
                f"""
                UPDATE adjustment_history
                SET is_active = 0,
                    invalidated_at = CASE
                        WHEN COALESCE(invalidated_at, '') = '' THEN ?
                        ELSE invalidated_at
                    END,
                    invalidated_reason = CASE
                        WHEN COALESCE(invalidated_reason, '') = '' THEN ?
                        ELSE invalidated_reason
                    END
                WHERE allocation_id IN ({placeholders})
                """,
                [now_text(), "删除手动补录记录后失效", *allocation_chunk],
            ).rowcount
    deleted_allocations = 0
    if allocation_ids:
        for allocation_chunk in chunked(allocation_ids):
            placeholders = ",".join("?" for _ in allocation_chunk)
            deleted_allocations += conn.execute(
                f"""
                UPDATE work_allocations
                SET is_active = 0,
                    allocation_status = 'cancelled',
                    allocated_hours = 0,
                    updated_at = ?
                WHERE id IN ({placeholders})
                  AND COALESCE(is_manual, 0) = 1
                """,
                [now_text(), *allocation_chunk],
            ).rowcount
    else:
        deleted_allocations = conn.execute(
            """
            UPDATE work_allocations
            SET is_active = 0,
                allocation_status = 'cancelled',
                allocated_hours = 0,
                updated_at = ?
            WHERE import_batch_id = ?
              AND COALESCE(is_manual, 0) = 1
            """,
            (now_text(), batch_id),
        ).rowcount
    conn.execute("DELETE FROM import_batches WHERE id = ?", (batch_id,))
    rebuilt_summaries = 0
    deleted_summaries = 0
    for employee_id, work_date in affected_pairs:
        remaining = conn.execute(
            """
            SELECT
                EXISTS(
                    SELECT 1 FROM raw_reports
                    WHERE employee_id = ? AND report_date = ?
                ) AS has_raw,
                EXISTS(
                    SELECT 1 FROM work_allocations
                    WHERE employee_id = ? AND work_date = ?
                      AND COALESCE(is_active, 1) = 1
                      AND allocated_hours > 0
                ) AS has_allocation,
                EXISTS(
                    SELECT 1 FROM leave_records
                    WHERE COALESCE(is_active, 1) = 1
                      AND employee_id = ?
                      AND (work_date = ? OR report_date = ?)
                ) AS has_leave
            """,
            (employee_id, work_date, employee_id, work_date, employee_id, work_date, work_date),
        ).fetchone()
        if remaining["has_raw"] or remaining["has_allocation"] or remaining["has_leave"]:
            rebuild_person_day_summary(conn, [employee_id], work_date, work_date)
            rebuilt_summaries += 1
        else:
            deleted_summaries += conn.execute(
                "DELETE FROM person_day_summary WHERE employee_id = ? AND work_date = ?",
                (employee_id, work_date),
            ).rowcount
            rebuild_person_day_summary(conn, [employee_id], work_date, work_date)
    return {
        "batch_id": batch_id,
        "deleted_raw_reports": 0,
        "deleted_allocations": deleted_allocations,
        "invalidated_adjustments": invalidated_adjustments,
        "deleted_adjustments": 0,
        "deleted_anomalies": 0,
        "deleted_leave_records": 0,
        "deleted_semantic": deleted_semantic,
        "deleted_standard_allocations": deleted_standard,
        "deleted_summaries": deleted_summaries,
        "rebuilt_summaries": rebuilt_summaries,
    }


def upsert_semantic_analysis(conn, analysis):
    conn.execute(
        """
        INSERT INTO semantic_analysis (
            entry_id, report_date, person_name, project_name, module_name, work_type, status,
            progress, risk_text, customer_action, next_action, management_summary,
            followup_questions, severity, analysis_source, analysis_model,
            analysis_content_hash, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(entry_id) DO UPDATE SET
            report_date = excluded.report_date,
            person_name = excluded.person_name,
            project_name = excluded.project_name,
            module_name = excluded.module_name,
            work_type = excluded.work_type,
            status = excluded.status,
            progress = excluded.progress,
            risk_text = excluded.risk_text,
            customer_action = excluded.customer_action,
            next_action = excluded.next_action,
            management_summary = excluded.management_summary,
            followup_questions = excluded.followup_questions,
            severity = excluded.severity,
            analysis_source = excluded.analysis_source,
            analysis_model = excluded.analysis_model,
            analysis_content_hash = excluded.analysis_content_hash,
            updated_at = excluded.updated_at
        """,
        (
            analysis["entry_id"],
            analysis.get("report_date", ""),
            analysis.get("person_name", ""),
            analysis.get("project_name", ""),
            analysis.get("module_name", ""),
            analysis.get("work_type", ""),
            analysis.get("status", ""),
            analysis.get("progress", ""),
            analysis.get("risk_text", ""),
            analysis.get("customer_action", ""),
            analysis.get("next_action", ""),
            analysis.get("management_summary", ""),
            analysis.get("followup_questions", ""),
            analysis.get("severity", ""),
            analysis.get("analysis_source", "rules"),
            analysis.get("analysis_model", ""),
            analysis.get("analysis_content_hash", ""),
            now_text(),
        ),
    )
