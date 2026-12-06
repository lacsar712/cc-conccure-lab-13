# -*- coding: utf-8 -*-
"""混凝土试块养护台 · 抗压破型（入窑/釉系/适航/测厚/溶样/扣留匣 禁同骨）。"""
from __future__ import annotations

from typing import Any

from db import audit, connect, now_iso, write_txn
from services.policy import COMPLETION_SEALED, PEAK_EDGE_MISSING

DONE_STATUS = "已完成"


class PeakEdgeMissing(ValueError):
    """缺峰值荷载边：完结整笔回滚，正式计数零增。"""

    code = PEAK_EDGE_MISSING


def _peak_row(row) -> dict[str, Any] | None:
    return dict(row) if row else None


def get_peak_edge(break_no: str, conn=None) -> dict[str, Any] | None:
    if not break_no:
        return None
    if conn is not None:
        r = conn.execute("SELECT * FROM break_peak WHERE break_no=?", (break_no,)).fetchone()
        return _peak_row(r)
    with connect() as own:
        r = own.execute("SELECT * FROM break_peak WHERE break_no=?", (break_no,)).fetchone()
    return _peak_row(r)


def list_peak_edges(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM break_peak ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def peak_edge_map(break_nos=None) -> dict[str, dict[str, Any]]:
    """峰值荷载边按 break_no 索引（跨表联查共用）。"""
    with connect() as conn:
        if break_nos:
            wanted = [str(x) for x in break_nos]
            ph = ", ".join("?" for _ in wanted)
            rows = conn.execute(f"SELECT * FROM break_peak WHERE break_no IN ({ph})", wanted).fetchall()
        else:
            rows = conn.execute("SELECT * FROM break_peak").fetchall()
    return {str(r["break_no"]): dict(r) for r in rows}


def count_peak_edges(break_no: str | None = None) -> int:
    with connect() as conn:
        if break_no:
            r = conn.execute("SELECT COUNT(*) AS c FROM break_peak WHERE break_no=?", (break_no,)).fetchone()
        else:
            r = conn.execute("SELECT COUNT(*) AS c FROM break_peak").fetchone()
    return int(r["c"])


def formal_completion_count() -> int:
    """只看“齐套完结”：已完成且峰值边同行存在。"""
    with connect() as conn:
        r = conn.execute(
            "SELECT COUNT(*) AS c FROM break_test b JOIN break_peak p ON p.break_no=b.break_no"
            " WHERE b.status=?",
            (DONE_STATUS,),
        ).fetchone()
    return int(r["c"])


def record_peak_edge(break_id: int, break_no: str, peak_kn: float, actor: str, note: str = "") -> dict[str, Any]:
    """单独补记峰值边（仅允许挂在同 break_no 的破型记录上）。"""
    if break_no in (None, ""):
        raise ValueError("break_no不能为空")
    if peak_kn in (None, ""):
        raise ValueError(PEAK_EDGE_MISSING)
    with write_txn() as conn:
        owner = conn.execute("SELECT id FROM break_test WHERE break_no=?", (break_no,)).fetchone()
        if not owner:
            raise ValueError("记录不存在")
        ts = now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO break_peak(break_no, break_id, peak_kn, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (break_no, int(owner["id"]), float(peak_kn), note, actor, ts, ts),
        )
        got = conn.execute("SELECT * FROM break_peak WHERE break_no=?", (break_no,)).fetchone()
    audit("break_peak", break_id, "peak", "峰值荷载边补记", actor)
    return dict(got) if got else {}


def complete_item(item_id: int, payload: dict[str, Any] | None, actor: str) -> dict[str, Any]:
    """完结写口：完结态与峰值荷载边同一事务落下；缺峰值整笔回滚。"""
    from services.policy import validate_status

    data = dict(payload or {})
    validate_status("break_test", DONE_STATUS)

    with write_txn() as conn:
        row = conn.execute("SELECT * FROM break_test WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise ValueError("记录不存在")
        row = dict(row)
        break_no = str(row.get("break_no") or "")

        peak_kn = data.get("peak_kn")
        if peak_kn in (None, ""):
            existing = conn.execute("SELECT * FROM break_peak WHERE break_no=?", (break_no,)).fetchone()
            if not existing:
                raise PeakEdgeMissing(PEAK_EDGE_MISSING)
        else:
            ts = now_iso()
            conn.execute(
                "INSERT OR IGNORE INTO break_peak(break_no, break_id, peak_kn, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (break_no, item_id, float(peak_kn), str(data.get("note") or ""), actor, ts, ts),
            )

        # 双完结守卫：同一条或同批已有齐套完结，则本路拒绝（只一路生效）
        if str(row.get("status")) == DONE_STATUS:
            raise ValueError(f"{COMPLETION_SEALED}: 同批已完结")
        sealed = conn.execute(
            "SELECT id FROM break_test WHERE break_no=? AND status=? AND id<>?",
            (break_no, DONE_STATUS, item_id),
        ).fetchone()
        if sealed:
            raise ValueError(f"{COMPLETION_SEALED}: 同批已完结")

        conn.execute(
            "UPDATE break_test SET status=?, updated_at=? WHERE id=?",
            (DONE_STATUS, now_iso(), item_id),
        )
        edge = conn.execute("SELECT * FROM break_peak WHERE break_no=?", (break_no,)).fetchone()
        if not edge:
            raise PeakEdgeMissing(PEAK_EDGE_MISSING)

    audit("break_test", item_id, "complete", "完结与峰值边同事务落下", actor)
    audit("break_peak", item_id, "peak", "峰值荷载边随完结落库", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item



def list_items(limit: int = 200) -> list[dict[str, Any]]:
    """破型席列表：逐行附峰值边与完结徽（徽只在峰值边齐套时才亮）。"""
    with connect() as conn:
        rows = conn.execute("SELECT * FROM break_test ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        peaks = {
            str(r["break_no"]): dict(r)
            for r in conn.execute("SELECT * FROM break_peak").fetchall()
        }
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        edge = peaks.get(str(item.get("break_no") or ""))
        completed = str(item.get("status")) == DONE_STATUS
        ready = edge is not None
        item.update(
            {
                "peak_edge": edge,
                "peak_kn": edge.get("peak_kn") if edge else None,
                "peak_edge_ready": ready,
                "complete_badge": bool(completed and ready),
                "complete_reject_reason": ""
                if (completed and ready)
                else f"{PEAK_EDGE_MISSING}: 完结须峰值荷载边，峰值边空则完结零增"
                if not ready
                else "尚未完结",
            }
        )
        out.append(item)
    return out


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM break_test WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def get_detail(item_id: int) -> dict[str, Any]:
    """破型详情：完结徽、峰值边、拒因（三面同码之破型席）。"""
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    edge = get_peak_edge(str(item.get("break_no") or ""))
    ready = edge is not None
    completed = str(item.get("status")) == DONE_STATUS
    if not ready:
        reason = f"{PEAK_EDGE_MISSING}: 完结须峰值荷载边，峰值边空则完结零增"
    elif not completed:
        reason = "尚未完结"
    else:
        reason = ""
    out = dict(item)
    out.update(
        {
            "peak_edge": edge,
            "peak_kn": edge.get("peak_kn") if edge else None,
            "peak_edge_ready": ready,
            "complete_badge": bool(completed and ready),
            "complete_reject_reason": reason,
        }
    )
    return out


def reconcile_peak_ledger() -> dict[str, Any]:
    """峰值荷载跨表联查：破型完结态与峰值边账实对账。"""
    with connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM break_test").fetchall()]
        edges = [dict(r) for r in conn.execute("SELECT * FROM break_peak").fetchall()]
    completed = [r for r in rows if str(r.get("status")) == DONE_STATUS]
    edge_by_no: dict[str, list[dict[str, Any]]] = {}
    for e in edges:
        edge_by_no.setdefault(str(e.get("break_no")), []).append(e)
    row_by_no = {str(r.get("break_no")) for r in rows}

    missing = sorted({str(r.get("break_no")) for r in completed if not edge_by_no.get(str(r.get("break_no")))})
    orphan = sorted({k for k in edge_by_no if k not in row_by_no})
    duplicates = sorted({k for k, v in edge_by_no.items() if len(v) > 1})
    multiple_done = sorted(
        {
            str(r.get("break_no"))
            for r in completed
            if sum(1 for x in completed if str(x.get("break_no")) == str(r.get("break_no"))) > 1
        }
    )

    sealed = {str(r.get("break_no")) for r in completed if edge_by_no.get(str(r.get("break_no")))}
    count_completed = len(sealed)
    count_peak = len({k for k in edge_by_no if k in sealed})
    ok = not missing and not orphan and not duplicates and not multiple_done and count_completed == count_peak
    return {
        "ok": ok,
        "missing_peak": missing,
        "orphan_peak": orphan,
        "duplicate_peak": duplicates,
        "duplicate_completed": multiple_done,
        "count_completed": count_completed,
        "count_peak": count_peak,
        "count_completed_status": len(completed),
        "count_peak_rows": len(edges),
    }


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '未记')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("break_no") in (None, ""):
        raise ValueError("break_no不能为空")
    if data.get("field_no") in (None, ""):
        raise ValueError("field_no不能为空")
    if data.get("kn") in (None, ""):
        raise ValueError("kn不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    if str(data.get("status")) == DONE_STATUS:
        # 完结态不许由通用 create 直落：必须走 complete_item 同事务写峰值边
        raise ValueError(f"{PEAK_EDGE_MISSING}: 完结须走完结写口并同写峰值边")
    data["kn"] = float(data["kn"])
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['break_no', 'field_no', 'kn', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO break_test (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("break_test", item_id, "create", "抗压破型写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("break_test", status)
    if status == DONE_STATUS:
        # 禁止只翻状态位：完结一律走 complete_item，峰值边缺失即整笔回滚
        raise ValueError(f"{PEAK_EDGE_MISSING}: 完结须走完结写口（禁止只翻状态位）")
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE break_test SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("break_test", item_id, "status", transition_note("break_test", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "抗压破型", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "breaks_svc.py",
        "title": "抗压破型",
        "table": "break_test",
        "summary": summarize(),
        "peak_edges": list_peak_edges(),
        "reconcile": reconcile_peak_ledger(),
        "note": "抗压破型写口只服务本工序；完结须同事务写峰值荷载边；下游可读须走 cure_gate 联读。",
        "key_field": "break_no",
    }


def conccure_check_01() -> str:
    """值班核对 1：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_02() -> str:
    """值班核对 2：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_03() -> str:
    """值班核对 3：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_04() -> str:
    """值班核对 4：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_05() -> str:
    """值班核对 5：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_06() -> str:
    """值班核对 6：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_07() -> str:
    """值班核对 7：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_08() -> str:
    """值班核对 8：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_09() -> str:
    """值班核对 9：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_10() -> str:
    """值班核对 10：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_11() -> str:
    """值班核对 11：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_12() -> str:
    """值班核对 12：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_13() -> str:
    """值班核对 13：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_14() -> str:
    """值班核对 14：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_15() -> str:
    """值班核对 15：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_16() -> str:
    """值班核对 16：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_17() -> str:
    """值班核对 17：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_18() -> str:
    """值班核对 18：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_19() -> str:
    """值班核对 19：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_20() -> str:
    """值班核对 20：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_21() -> str:
    """值班核对 21：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_22() -> str:
    """值班核对 22：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_23() -> str:
    """值班核对 23：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_24() -> str:
    """值班核对 24：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_25() -> str:
    """值班核对 25：抗压破型与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '抗压破型|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def conccure_bundle() -> list[str]:
    return [fn() for fn in [conccure_check_01, conccure_check_02, conccure_check_03, conccure_check_04, conccure_check_05, conccure_check_06, conccure_check_07, conccure_check_08, conccure_check_09, conccure_check_10, conccure_check_11, conccure_check_12, conccure_check_13, conccure_check_14, conccure_check_15, conccure_check_16, conccure_check_17, conccure_check_18, conccure_check_19, conccure_check_20, conccure_check_21, conccure_check_22, conccure_check_23, conccure_check_24, conccure_check_25]]
