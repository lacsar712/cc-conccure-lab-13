# -*- coding: utf-8 -*-
"""三面同码 + 完结 HTTP 写口 + 五页依次可达。

三面：破型席（breaks 列表/详情）、峰值附页（peak 列表）、评定待办（pending）。
五页依次：抗压破型 → 报告签发 → 龄期台账 → 同条件养护 → 试块浇筑。
"""
import pytest


@pytest.fixture
def lab(tmp_path, monkeypatch):
    import db
    old = (db.DATA, db.DB_PATH)
    db.DATA = tmp_path
    db.DB_PATH = tmp_path / "conccure.sqlite3"
    db.ensure_db()
    from auth import ensure_users
    ensure_users()
    monkeypatch.setenv("CONCCURE_DATA", str(tmp_path))
    yield tmp_path
    db.DATA, db.DB_PATH = old


def _token():
    from auth import login
    return login("dispatcher", "conccure")


def _cookies():
    return {"conccure_session": _token()}


def test_surfaces_same_code(lab):
    from services import breaks_svc, cure_gate, grades_svc, fields_svc

    item = breaks_svc.create_item(
        {"break_no": "B-SUR", "field_no": "F-SUR", "kn": 10.0, "status": "未记", "note": ""}, "sur"
    )
    fields_svc.create_item(
        {"field_no": "F-SUR", "pool_no": "P-SUR", "site_c": 20.0, "status": "未齐", "note": ""}, "sur"
    )
    with pytest.raises(ValueError):
        breaks_svc.complete_item(item["id"], {}, "sur")

    # 破型席：完结徽不亮，详情拒因同码
    detail = breaks_svc.get_detail(item["id"])
    assert detail["complete_badge"] is False
    assert cure_gate.PEAK_EDGE_MISSING in detail["complete_reject_reason"]

    # 峰值附页：遗留无峰完结条同码列缺
    from db import connect, now_iso
    with connect() as conn:
        conn.execute(
            "INSERT INTO break_test(break_no, field_no, kn, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("B-SUR-LEGACY", "F-SUR", 10.0, "已完成", "legacy", "legacy", now_iso(), now_iso()),
        )
        conn.commit()
    gaps = cure_gate.peak_gap()
    assert any(g["break_no"] == "B-SUR-LEGACY" and g["code"] == cure_gate.PEAK_EDGE_MISSING for g in gaps)

    # 评定待办：不得收无峰完结
    assert all(p["break_no"] != "B-SUR" for p in grades_svc.pending_grades())

    # 同条件席：不得刷成已可评
    field_rows = [r for r in fields_svc.list_items(500) if r["field_no"] == "F-SUR"]
    assert field_rows
    assert all(r["gradeable"] is False for r in field_rows)
    assert all(r["grade_code"] == cure_gate.PEAK_EDGE_MISSING for r in field_rows)

    # 峰值附页服务可读
    assert breaks_svc.list_peak_edges() == []


def test_http_complete_endpoint_and_reject_detail(lab):
    from http_core import handle

    cookies = _cookies()

    st, body, *_ = handle(
        "POST",
        "/api/breaks",
        {"break_no": "B-HTTP", "field_no": "F-HTTP", "kn": 10.0, "status": "未记", "note": ""},
        cookies,
        {},
    )
    assert st == 200, body

    import json
    item = json.loads(body)["item"]

    st, body, *_ = handle("POST", f"/api/breaks/{item['id']}/complete", {"note": "漏峰值"}, cookies, {})
    assert st == 400, body
    assert "peak_edge_missing" in body.decode("utf-8")

    st, body, *_ = handle("GET", f"/api/breaks/detail?id={item['id']}", None, cookies, {})
    assert st == 200, body
    detail = json.loads(body)
    assert detail["complete_badge"] is False
    assert "peak_edge_missing" in detail["complete_reject_reason"]

    st, body, *_ = handle(
        "POST", f"/api/breaks/{item['id']}/complete", {"peak_kn": 47.5}, cookies, {}
    )
    assert st == 200, body
    detail = json.loads(body)
    assert detail["status"] == "已完成"
    assert detail["complete_badge"] is True

    st, body, *_ = handle("GET", "/api/grades/pending", None, cookies, {})
    assert st == 200
    pending = json.loads(body)["items"]
    assert any(p["break_no"] == "B-HTTP" for p in pending)


def test_five_pages_in_order(lab):
    from http_core import handle

    cookies = _cookies()
    for page in ("breaks.html", "reports.html", "ages.html", "fields.html", "casts.html"):
        st, body, ctype, *_ = handle("GET", "/" + page, None, cookies, {})
        assert st == 200, (page, st)
        assert b"\xe8\xaf\x95\xe5\x9d\x97\xe5\x85\xbb\xe6\x8a\xa4\xe5\x8f\xb0" in body  # 试块养护台
