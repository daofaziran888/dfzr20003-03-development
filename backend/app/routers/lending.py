"""参展出借路由：作品页可签约性核对、出借合同全流程、暂停回执与历史核验。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.lending import LendingService

router = APIRouter(prefix="/api/lending", tags=["参展出借"])
lending = LendingService()


class LoanApplyPayload(BaseModel):
    work_id: int
    exhibition: str = ""
    auth_type: str | None = None
    handler: str = ""


class ReturnPayload(BaseModel):
    reason: str = ""


def _unwrap(result: tuple[dict[str, Any] | None, str]) -> dict[str, Any]:
    entry, message = result
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": entry}


@router.get("/works/{work_id}/signability")
def get_signability(work_id: int, auth_type: str | None = None) -> dict[str, Any]:
    """出借端读取作品认证处置状态：证书是否还能签约、暂停回执是否生效。"""
    return lending.signability(work_id, auth_type)


@router.get("/works/{work_id}/loans")
def get_work_loans(work_id: int) -> dict[str, Any]:
    """作品页出借台账：新出借状态与在途合同一并返回。"""
    loans = lending.list_loans(work_id)
    in_flight = lending.in_flight_contracts(work_id)
    return {
        "ok": True,
        "作品ID": work_id,
        "total": len(loans),
        "items": loans,
        "in_flight": in_flight,
        "in_flight_count": len(in_flight),
    }


@router.post("/loans")
def apply_loan(payload: LoanApplyPayload) -> dict[str, Any]:
    """受理出借：生成办理编号，尚未签约。"""
    return _unwrap(lending.apply_loan(
        payload.work_id, payload.exhibition, payload.auth_type, payload.handler))


@router.post("/loans/{loan_id}/sign")
def sign_loan(loan_id: int) -> dict[str, Any]:
    """签约：凭认证暂停回执与当前证书版本复核后锁定证书快照。"""
    return _unwrap(lending.sign_loan(loan_id))


@router.post("/loans/{loan_id}/deliver")
def deliver_loan(loan_id: int) -> dict[str, Any]:
    """交付：已办成的交付按签约时版本留痕。"""
    return _unwrap(lending.deliver_loan(loan_id))


@router.post("/loans/{loan_id}/finish")
def finish_loan(loan_id: int) -> dict[str, Any]:
    return _unwrap(lending.finish_loan(loan_id))


@router.post("/loans/{loan_id}/return")
def return_loan(loan_id: int, payload: ReturnPayload | None = None) -> dict[str, Any]:
    """退回受理单：不抹掉此前已出借使用的证书编号。"""
    reason = payload.reason if payload else ""
    return _unwrap(lending.return_application(loan_id, reason))


@router.get("/loans/{loan_id}/verification")
def verify_loan(loan_id: int) -> dict[str, Any]:
    """历史核验：上一季数据可凭旧证书号核验，证书被替代不影响历史合同。"""
    result = lending.verify_loan_certificate(loan_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("message", "核验失败"))
    return result


@router.get("/suspension-receipts")
def list_suspension_receipts(work_id: int | None = None) -> dict[str, Any]:
    """认证暂停回执台账，供出借端核对。"""
    from app.store import store
    with store.lock:
        rows = store.rows("suspension_receipt")
        if work_id is not None:
            rows = [row for row in rows if row.get("作品ID") == work_id]
        return {"ok": True, "total": len(rows), "items": [dict(row) for row in rows]}
