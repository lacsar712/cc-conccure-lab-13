# -*- coding: utf-8 -*-
"""乙案红线：无峰完结不得被评定席刷成可评定假绿。

即使库里存在“已完成但无峰值边”的遗留/旁路完结条：
- 评定待办集合（grades_svc.pending_grades）不得收它
- cure_gate.can_grade 必须给出同码 peak_edge_missing
- 破型席完结徽不亮、峰值附页列缺、同条件席不得刷成“已可评”
- grades 正式态写口必须拒收
"""
import pytest


@pytest.fixture
def lab(tmp_path):
    import db
    old = (db.DATA, db.DB_PATH)
    db.DATA = tmp_path
    db.DB_PATH = tmp_path / "conccure.sqlite3"
    db.ensure_db()
    from auth import ensure_users
    ensure_users()
    yield tmp_path
    db.DATA, db.DB_PATH = old


def _legacy_completed_without_peak(break_no: str, field_no: str = "F-BETA") -> int:
    from db import connect, now_iso
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO break_test(break_no, field_no, kn, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (break_no, field_no, 20.0, "已完成", "legacy-no-peak", "legacy", now_iso(), now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid)


def test_beta_no_peak_completion_is_not_gradeable(lab):
    from db import connect, now_iso
    from services import breaks_svc, cure_gate, grades_svc

    item_id = _legacy_completed_without_peak("B-BETA")

    detail = breaks_svc.get_detail(item_id)
    assert detail["peak_edge"] is None
    assert detail["peak_edge_ready"] is False
    assert detail["complete_badge"] is False

    verdict = cure_gate.can_grade("B-BETA")
    assert verdict["ok"] is False
    assert verdict["code"] == cure_gate.PEAK_EDGE_MISSING

    assert all(p["break_no"] != "B-BETA" for p in grades_svc.pending_grades())

    with pytest.raises(ValueError) as exc:
        grades_svc.create_item(
            {"grade_no": "G-BETA", "break_no": "B-BETA", "mpa": 30.0, "status": "已完成", "note": ""},
            "beta-actor",
        )
    assert cure_gate.PEAK_EDGE_MISSING in str(exc.value)

    with pytest.raises(ValueError) as exc2:
        grades_svc.update_status(999997, "已完成", "beta-actor")
    assert "记录不存在" in str(exc2.value)

    # 已有评定条不得被翻成可评定
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO strength_grade(grade_no, break_no, mpa, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("G-BETA-LEGACY", "B-BETA", 30.0, "未评", "legacy", "legacy", now_iso(), now_iso()),
        )
        conn.commit()
        grade_id = int(cur.lastrowid)
    with pytest.raises(ValueError) as exc3:
        grades_svc.update_status(grade_id, "已完成", "beta-actor")
    assert cure_gate.PEAK_EDGE_MISSING in str(exc3.value)

    snap = cure_gate.snapshot()
    checks = {c["title"]: c for c in snap["readiness"]["checks"]}
    for name in ("抗压破型峰值边", "峰值荷载附页", "强度评定待办", "同条件养护可评"):
        assert checks[name]["ok"] is False, name
        assert checks[name].get("code") == cure_gate.PEAK_EDGE_MISSING, name


def test_beta_peak_complete_is_gradeable(lab):
    from services import breaks_svc, cure_gate, grades_svc

    item = breaks_svc.create_item(
        {"break_no": "B-BETA-OK", "field_no": "F-BETA-OK", "kn": 21.0, "status": "未记", "note": ""},
        "beta-actor",
    )
    done = breaks_svc.complete_item(item["id"], {"peak_kn": 35.5}, "beta-actor")
    assert done["status"] == "已完成"

    verdict = cure_gate.can_grade("B-BETA-OK")
    assert verdict["ok"] is True
    assert verdict["code"] == ""

    pending = grades_svc.pending_grades()
    assert any(p["break_no"] == "B-BETA-OK" for p in pending)

    graded = grades_svc.create_item(
        {"grade_no": "G-BETA-OK", "break_no": "B-BETA-OK", "mpa": 32.0, "status": "未评", "note": ""},
        "beta-actor",
    )
    assert graded["break_no"] == "B-BETA-OK"
