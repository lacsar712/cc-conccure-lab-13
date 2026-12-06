# -*- coding: utf-8 -*-
"""甲案：缺峰值边 → 完结整笔回滚；完结态与峰值荷载边同事务落下。

红线断言：
- 缺峰值时完结态不得写入（状态不变）
- 峰值边零行、完结计数零增
- 拒因以同码 peak_edge_missing 落在破型详情
- 禁止只翻状态位（通用 status 写口 / create 写口都不得直落已完成）
"""
import pytest


@pytest.fixture
def lab(tmp_path):
    import db
    old = (db.DATA, db.DB_PATH)
    db.DATA = tmp_path
    db.DB_PATH = tmp_path / "conccure.sqlite3"
    db.ensure_db()
    yield tmp_path
    db.DATA, db.DB_PATH = old


def _new_break(**kw):
    from services import breaks_svc
    base = {
        "break_no": "B-ALPHA",
        "field_no": "F-ALPHA",
        "kn": 12.5,
        "status": "未记",
        "note": "alpha-fixture",
    }
    base.update(kw)
    return breaks_svc.create_item(base, "alpha-fixture")


def test_alpha_missing_peak_rolls_back_everything(lab):
    from services import breaks_svc

    item = _new_break()
    before = breaks_svc.summarize()["by_status"].get("已完成", 0)

    with pytest.raises(ValueError) as exc:
        breaks_svc.complete_item(item["id"], {"note": "漏峰值"}, "alpha-actor")
    assert "peak_edge_missing" in str(exc.value)

    detail = breaks_svc.get_detail(item["id"])
    assert detail["status"] == "未记"
    assert detail["peak_edge"] is None
    assert detail["peak_edge_ready"] is False
    assert detail["complete_badge"] is False
    assert "peak_edge_missing" in (detail.get("complete_reject_reason") or "")

    assert breaks_svc.count_peak_edges("B-ALPHA") == 0
    after = breaks_svc.summarize()["by_status"].get("已完成", 0)
    assert after == before
    assert breaks_svc.formal_completion_count() == 0

    rec = breaks_svc.reconcile_peak_ledger()
    assert rec["ok"] is True
    assert rec["missing_peak"] == []
    assert rec["orphan_peak"] == []


def test_alpha_status_only_flip_forbidden(lab):
    from services import breaks_svc

    item = _new_break(break_no="B-ALPHA-STATUS")
    with pytest.raises(ValueError) as exc:
        breaks_svc.update_status(item["id"], "已完成", "alpha-actor")
    assert "peak_edge_missing" in str(exc.value) or "完结写口" in str(exc.value)
    assert breaks_svc.get_item(item["id"])["status"] == "未记"
    assert breaks_svc.count_peak_edges("B-ALPHA-STATUS") == 0


def test_alpha_create_cannot_drop_completed_without_peak(lab):
    from services import breaks_svc

    with pytest.raises(ValueError) as exc:
        breaks_svc.create_item(
            {
                "break_no": "B-ALPHA-CREATE",
                "field_no": "F-ALPHA",
                "kn": 13.0,
                "status": "已完成",
                "note": "",
            },
            "alpha-actor",
        )
    assert "peak_edge_missing" in str(exc.value) or "完结写口" in str(exc.value)


def test_alpha_complete_with_peak_is_atomic_pair(lab):
    from services import breaks_svc

    item = _new_break(break_no="B-ALPHA-OK")
    out = breaks_svc.complete_item(item["id"], {"peak_kn": 44.4, "note": "峰值齐套"}, "alpha-actor")
    assert out["status"] == "已完成"
    detail = breaks_svc.get_detail(item["id"])
    assert detail["peak_edge"] is not None
    assert detail["peak_edge"]["peak_kn"] == pytest.approx(44.4)
    assert detail["peak_edge_ready"] is True
    assert detail["complete_badge"] is True
    assert breaks_svc.count_peak_edges("B-ALPHA-OK") == 1

    rec = breaks_svc.reconcile_peak_ledger()
    assert rec["ok"] is True
    assert rec["count_completed"] == 1
    assert rec["count_peak"] == 1
