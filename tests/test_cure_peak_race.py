# -*- coding: utf-8 -*-
"""争用红线：同一批（同一记录 / 同一 break_no）双完结只允许一路生效。

两路并发完结写口：一条成功、一条被拒；峰值边始终只有一行；
账实对账不得出现 missing / orphan / duplicate。
"""
import threading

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


def _new_break(breaks_svc, break_no: str, field_no: str = "F-RACE"):
    return breaks_svc.create_item(
        {"break_no": break_no, "field_no": field_no, "kn": 12.5, "status": "未记", "note": "race"},
        "race-fixture",
    )


def _run_two_completes(breaks_svc, request):
    barrier = threading.Barrier(2)
    lock = threading.Lock()
    results = []

    def worker(idx):
        barrier.wait()
        try:
            out = breaks_svc.complete_item(request["item_id"], {"peak_kn": request["peaks"][idx]}, f"race-{idx}")
            with lock:
                results.append(("ok", out))
        except ValueError as e:
            with lock:
                results.append(("err", str(e)))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
        assert not t.is_alive(), "并发完结请求未能在超时内结束"
    return results


def test_race_double_complete_same_row(lab):
    from services import breaks_svc

    item = _new_break(breaks_svc, "B-RACE")
    results = _run_two_completes(breaks_svc, {"item_id": item["id"], "peaks": (41.0, 42.0)})

    ok = [r for r in results if r[0] == "ok"]
    assert len(ok) == 1, results
    assert len(results) == 2

    assert breaks_svc.count_peak_edges("B-RACE") == 1
    assert breaks_svc.formal_completion_count() == 1
    detail = breaks_svc.get_detail(item["id"])
    assert detail["status"] == "已完成"
    assert detail["peak_edge_ready"] is True
    assert detail["complete_badge"] is True

    rec = breaks_svc.reconcile_peak_ledger()
    assert rec["ok"] is True
    assert rec["missing_peak"] == []
    assert rec["orphan_peak"] == []
    assert rec["count_completed"] == 1
    assert rec["count_peak"] == 1


def test_race_double_complete_same_batch_two_rows(lab):
    from services import breaks_svc

    a = _new_break(breaks_svc, "B-RACE-BATCH", "F-RACE-A")
    b = _new_break(breaks_svc, "B-RACE-BATCH", "F-RACE-B")

    barrier = threading.Barrier(2)
    lock = threading.Lock()
    outcomes = []

    def worker(row, peak):
        barrier.wait()
        try:
            breaks_svc.complete_item(row["id"], {"peak_kn": peak}, "race-batch")
            with lock:
                outcomes.append((row["id"], "ok"))
        except ValueError as e:
            with lock:
                outcomes.append((row["id"], "err", str(e)))

    threads = [
        threading.Thread(target=worker, args=(a, 51.0)),
        threading.Thread(target=worker, args=(b, 52.0)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
        assert not t.is_alive()

    assert len([o for o in outcomes if o[1] == "ok"]) == 1, outcomes
    assert breaks_svc.count_peak_edges("B-RACE-BATCH") == 1
    assert breaks_svc.formal_completion_count() == 1

    completed = [r for r in breaks_svc.list_items(500) if r["break_no"] == "B-RACE-BATCH" and str(r["status"]) == "已完成"]
    assert len(completed) == 1

    rec = breaks_svc.reconcile_peak_ledger()
    assert rec["ok"] is True
