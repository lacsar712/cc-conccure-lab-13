# -*- coding: utf-8 -*-
"""联读门闩 · 混凝土试块养护台。"""
from __future__ import annotations
from typing import Any
from db import connect
from services.policy import PEAK_EDGE_MISSING

# 三面同码（破型席/峰值附页/评定待办）由此统一导出


def can_grade(break_no: str) -> dict:
    """评定席准入：破型必须齐套完结（已完成且峰值边同号存在）。"""
    break_no = str(break_no or "")
    if not break_no:
        return {"ok": False, "code": PEAK_EDGE_MISSING, "reason": "缺引用键"}
    with connect() as conn:
        done = conn.execute(
            "SELECT 1 FROM break_test WHERE break_no=? AND status='已完成' LIMIT 1", (break_no,)
        ).fetchone()
        peak = conn.execute("SELECT 1 FROM break_peak WHERE break_no=? LIMIT 1", (break_no,)).fetchone()
    if not done:
        return {"ok": False, "code": PEAK_EDGE_MISSING, "reason": "破型未完结"}
    if not peak:
        return {"ok": False, "code": PEAK_EDGE_MISSING, "reason": "缺峰值荷载边"}
    return {"ok": True, "code": "", "reason": ""}


def peak_gap() -> list[dict]:
    """峰值附页：列为缺的峰值边（附同码）。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT b.id, b.break_no, b.field_no FROM break_test b"
            " WHERE b.status='已完成' AND NOT EXISTS"
            " (SELECT 1 FROM break_peak p WHERE p.break_no=b.break_no)"
        ).fetchall()
    return [
        {
            "break_id": int(r["id"]),
            "break_no": str(r["break_no"]),
            "field_no": str(r["field_no"]),
            "code": PEAK_EDGE_MISSING,
            "reason": "无峰完结：峰值附页列缺，沉只读归档",
        }
        for r in rows
    ]


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "casts": conn.execute("SELECT * FROM cast_batch ORDER BY id DESC LIMIT 8").fetchall(),
        "demolds": conn.execute("SELECT * FROM demold_mark ORDER BY id DESC LIMIT 8").fetchall(),
        "pools": conn.execute("SELECT * FROM std_pool ORDER BY id DESC LIMIT 8").fetchall(),
        "fields": conn.execute("SELECT * FROM field_cure ORDER BY id DESC LIMIT 8").fetchall(),
        "breaks": conn.execute("SELECT * FROM break_test ORDER BY id DESC LIMIT 8").fetchall(),
        "grades": conn.execute("SELECT * FROM strength_grade ORDER BY id DESC LIMIT 8").fetchall(),
        "ages": conn.execute("SELECT * FROM age_ledger ORDER BY id DESC LIMIT 8").fetchall(),
        "reports": conn.execute("SELECT * FROM report_issue ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    checks.extend(_peak_checks(ref))
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "readiness": {
            "summary_zh": "联读齐套概览（破型完结须峰值边齐套，无峰完结沉只读归档）",
            "checks": checks,
        },
    }


def _peak_checks(ref: str) -> list[dict[str, Any]]:
    """三面同码联读门闩：破型峰值边 / 峰值荷载附页 / 评定待办 / 同条件可评。"""
    from services import grades_svc

    gaps = peak_gap()
    pending_n = len(grades_svc.pending_grades())
    not_ready_fields = 0
    with connect() as conn:
        field_rows = conn.execute("SELECT field_no FROM field_cure").fetchall()
        breaks = conn.execute("SELECT break_no, field_no, status FROM break_test").fetchall()
        peaks = {r["break_no"] for r in conn.execute("SELECT break_no FROM break_peak").fetchall()}
    for fr in field_rows:
        field_no = str(fr["field_no"])
        mine = [b for b in breaks if str(b["field_no"]) == field_no and str(b["status"]) == "已完成"]
        if not any(str(b["break_no"]) in peaks for b in mine):
            not_ready_fields += 1
    # 破型席已完结却缺峰值边的量（无峰完结沉只读归档，不进评定待办）
    sealed_gaps = len(gaps)

    def _c(title: str, ok: bool, detail: str) -> dict[str, Any]:
        return {
            "title": title,
            "ok": ok,
            "code": "" if ok else PEAK_EDGE_MISSING,
            "detail": (detail + (f" · 引用={ref}" if ref else "")),
        }

    return [
        _c("抗压破型峰值边", not gaps, "无峰完结 " + str(len(gaps)) + " 条，完结徽不亮" if gaps else "峰值边齐套"),
        _c("峰值荷载附页", not gaps, "峰值附页列缺 " + str(len(gaps)) + " 条" if gaps else "附页齐全"),
        _c("强度评定待办", sealed_gaps == 0, "评定待办 " + str(pending_n) + " 条（只收齐套完结）" if pending_n else "待办为空，无峰完结沉只读归档"),
        _c("同条件养护可评", sealed_gaps == 0 and not_ready_fields == 0,
           "同条件席不可评 " + str(not_ready_fields) + " 条" if not_ready_fields else "同条件席可评"),
    ]


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '混凝土试块养护台', "triage": t, "chain": '试块浇筑 → 拆模编号 → 标养入池 → 同条件养护 → 抗压破型 → 强度评定 → 龄期台账 → 报告签发', "rules": rules_bundle()}
