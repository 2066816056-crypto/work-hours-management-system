from hashlib import sha256

from db import (
    connect,
    create_batch,
    finish_batch,
    init_db,
    upsert_employee,
    upsert_phase1_import_records,
    upsert_project,
)


EMPLOYEES = [
    ("演示员工A", "交付组", "实施顾问"),
    ("演示员工B", "交付组", "项目专员"),
    ("演示员工C", "交付组", "数据顾问"),
    ("演示员工D", "交付组", "项目助理"),
]
PROJECTS = ["星云 CRM 演示项目", "蓝图数据看板", "远程实施支持"]


def report(row, person, date, project, hours, content, status="confirmed"):
    return {
        "source_row": row,
        "person_name": person,
        "project_name": project,
        "original_project_name": project,
        "original_time_range": "08:30-18:00",
        "report_date": date,
        "raw_content": content,
        "hours": hours,
        "allocation_method": "average" if "、" in project else "time_range",
        "allocation_status": status,
        "approval_status": "已通过",
    }


def main():
    init_db()
    with connect() as conn:
        for name, department, position in EMPLOYEES:
            upsert_employee(
                conn,
                name,
                department=department,
                group_name=department,
                position=position,
                employee_status="在职",
                needs_daily_report=True,
            )
        for project in PROJECTS:
            upsert_project(conn, project, "演示项目")

        records = [
            report(2, "演示员工A", "2026-12-17", "星云 CRM 演示项目", 8, "完成客户资料字段配置，更新交付清单。"),
            report(3, "演示员工B", "2026-12-17", "蓝图数据看板", 7, "完成首页指标卡和筛选条件联调。"),
            report(4, "演示员工C", "2026-12-17", "星云 CRM 演示项目、蓝图数据看板", 8, "完成两个项目的接口联调，待确认工时分配。", "pending_confirmation"),
            report(5, "演示员工D", "2026-12-17", "远程实施支持", 8, "完成上线检查清单和问题跟踪。"),
            report(6, "演示员工A", "2026-12-18", "蓝图数据看板", 8, "完成日报汇总视图，输出本日进展。"),
            report(7, "演示员工B", "2026-12-18", "星云 CRM 演示项目", 8, "完成客户反馈整理，关闭两项待办。"),
            report(8, "演示员工C", "2026-12-18", "远程实施支持", 6, "完成远程支持记录，补充交接说明。"),
        ]
        batch_id = create_batch(conn, "演示日报_20261218.xlsx", sha256(b"demo-daily-report-20261218").hexdigest())
        result = upsert_phase1_import_records(
            conn,
            records,
            batch_id,
            "演示日报_20261218.xlsx",
            rebuild_scope={"start_date": "2026-12-17", "end_date": "2026-12-18"},
        )
        finish_batch(
            conn,
            batch_id,
            len(records),
            result["inserted_raw"],
            0,
            result["duplicate_raw"],
            result["invalid"],
        )
        print({"batch_id": batch_id, **result})


if __name__ == "__main__":
    main()
