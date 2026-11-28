"""参展出借领域服务。

出借专员从作品页办理签约，流程为：
受理（拿到办理编号，尚未签约）→ 签约（核对认证暂停回执与证书版本）→ 交付 → 完结。

关键规则：
- 认证处于「已暂停」并持有生效暂停回执、或没有在用 current 证书（含更正中/已退回/已撤回）时，
  新出借一律不可签约；
- 同一作品同一种认证同一时点只有一个证书版本可用于新出借；
- 已交付的合同按当时锁定的证书版本留痕，后续证书暂停/更正/退回都不改变历史合同；
- 退回一份受理单不会抹掉此前已出借使用的证书编号；
- 上一季历史数据可以凭旧证书号核验。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.authentication import (
    ST_CORRECTING,
    ST_ISSUED,
    ST_REJECTED,
    ST_SUSPENDED,
    ST_WITHDRAWN,
    AuthenticationService,
)
from app.store import store

# 出借合同状态
ST_RECEIVED = "已受理"        # 已生成办理编号，尚未签约
ST_SIGNED = "已签约"          # 在途合同
ST_DELIVERED = "已交付"       # 已办成的交付
ST_FINISHED = "已完结"        # 借展结束归还
ST_RETURNED = "受理单已退回"  # 受理阶段被退回，不进入签约


class LendingService:
    MODULE = "loan_contract"
    ENTITY = "出借合同"

    def __init__(self) -> None:
        self.authentication = AuthenticationService()

    # ── 可签约性：出借端读取的认证处置状态 ────────────────────────

    def signability(self, work_id: int, auth_type: str | None = None) -> dict[str, Any]:
        """汇总作品当前认证处置状态，供新出借与在途合同判断是否可签约。"""
        with store.lock:
            work = store.find("creation_work", work_id)
            if work is None:
                return self._deny(work_id, auth_type, f"作品 {work_id} 不存在")

            receipt = self.authentication.active_suspension(work_id, auth_type)
            if receipt is not None:
                return self._deny(
                    work_id,
                    auth_type,
                    f"证书处于签发异议暂停期，暂停回执 {receipt['回执编号']} 生效中，暂不可签约",
                    receipt=receipt,
                )

            cert = self.authentication.current_certificate(work_id, auth_type)
            if cert is None:
                reason = self._explain_missing_certificate(work_id, auth_type)
                return self._deny(work_id, auth_type, reason)

            return {
                "ok": True,
                "signable": True,
                "作品ID": work_id,
                "作品名称": work.get("作品名称", ""),
                "认证类型": cert.get("认证类型", ""),
                "证书编号": cert.get("登记编号", ""),
                "认证ID": cert.get("id"),
                "证书版本": cert.get("证书版本", 1),
                "暂停回执": None,
                "message": f"可凭证书 {cert['登记编号']} 办理新出借签约",
            }

    def _explain_missing_certificate(self, work_id: int, auth_type: str | None) -> str:
        """没有 current 证书时，向出借端解释认证到底卡在哪个处置状态。"""
        rows = [
            row for row in store.rows("authentication")
            if row.get("作品ID") == work_id and (auth_type is None or row.get("认证类型") == auth_type)
        ]
        if not rows:
            return "该作品尚未办理作品认证，无可用证书，不能签约"
        latest = sorted(rows, key=lambda row: int(row.get("证书版本") or 1), reverse=True)[0]
        status = latest.get("status")
        if status == ST_CORRECTING:
            return (
                f"最新更正件 {latest.get('登记编号')} 仍在「{ST_CORRECTING}」，"
                "缺少评审盖章结论，不能作为已签发证书交给借展方"
            )
        if status == ST_REJECTED:
            return f"更正件 {latest.get('登记编号')} 已被评审退回，不具备签发效力，不能签约"
        if status == ST_SUSPENDED:
            return f"证书 {latest.get('登记编号')} 已暂停，异议处理未结束，不能签约"
        if status == ST_WITHDRAWN:
            return f"证书 {latest.get('登记编号')} 已撤回，不能用于新出借签约"
        return f"证书当前状态为「{status}」，不满足新出借签约条件"

    @staticmethod
    def _deny(work_id: int, auth_type: str | None, message: str,
              receipt: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "ok": True,
            "signable": False,
            "作品ID": work_id,
            "认证类型": auth_type,
            "证书编号": None,
            "暂停回执": receipt["回执编号"] if receipt else None,
            "message": message,
        }

    # ── 出借合同流程 ──────────────────────────────────────────────

    def apply_loan(self, work_id: int, exhibition: str = "", auth_type: str | None = None,
                   handler: str = "") -> tuple[dict[str, Any] | None, str]:
        """受理出借：先发给办理编号，此时尚未签约，不锁定证书。"""
        with store.lock:
            work = store.find("creation_work", work_id)
            if work is None:
                return None, f"作品 {work_id} 不存在，无法受理出借"
            rows = store.rows(self.MODULE)
            loan_id = store.next_id(self.MODULE)
            loan = {
                "id": loan_id,
                "办理编号": f"LOAN-{date.today().strftime('%Y%m%d')}-{loan_id:04d}",
                "status": ST_RECEIVED,
                "pending": True,
                "abnormal": False,
                "作品ID": work_id,
                "作品名称": work.get("作品名称", ""),
                "借展展览": exhibition,
                "认证类型": auth_type,
                "受理专员": handler,
                "受理日期": date.today().isoformat(),
                "签约日期": None,
                "交付日期": None,
                "完结日期": None,
                # 签约成功后才落锁的证书快照
                "证书编号": None,
                "认证ID": None,
                "证书版本": None,
                "暂停回执编号": None,
                "退回原因": None,
            }
            rows.append(loan)
            return loan, f"出借申请已受理，办理编号 {loan['办理编号']}，尚未签约"

    def sign_loan(self, loan_id: int) -> tuple[dict[str, Any] | None, str]:
        """签约：再次核对认证暂停回执与当前证书版本，通过后把证书快照锁进合同。"""
        with store.lock:
            loan = store.find(self.MODULE, loan_id)
            if loan is None:
                return None, f"出借合同 {loan_id} 不存在"
            if loan["status"] != ST_RECEIVED:
                return None, f"仅「{ST_RECEIVED}」的办理单可以签约，当前状态为「{loan['status']}」"

            check = self.signability(int(loan["作品ID"]), loan.get("认证类型"))
            if not check["signable"]:
                loan["abnormal"] = True
                return None, f"签约被拒：{check['message']}"

            loan["status"] = ST_SIGNED
            loan["pending"] = True
            loan["abnormal"] = False
            loan["证书编号"] = check["证书编号"]
            loan["认证ID"] = check["认证ID"]
            loan["证书版本"] = check["证书版本"]
            loan["暂停回执编号"] = check.get("暂停回执")
            loan["签约日期"] = date.today().isoformat()
            return loan, f"合同 {loan['办理编号']} 已签约，锁定证书 {loan['证书编号']}"

    def deliver_loan(self, loan_id: int) -> tuple[dict[str, Any] | None, str]:
        """交付：已签约合同完成实物交付，交付后按当时证书版本留痕。"""
        with store.lock:
            loan = store.find(self.MODULE, loan_id)
            if loan is None:
                return None, f"出借合同 {loan_id} 不存在"
            if loan["status"] != ST_SIGNED:
                return None, f"仅「{ST_SIGNED}」合同可以交付，当前状态为「{loan['status']}」"
            loan["status"] = ST_DELIVERED
            loan["pending"] = False
            loan["交付日期"] = date.today().isoformat()
            return loan, f"合同 {loan['办理编号']} 已交付，按证书 {loan['证书编号']} 版本留痕"

    def finish_loan(self, loan_id: int) -> tuple[dict[str, Any] | None, str]:
        with store.lock:
            loan = store.find(self.MODULE, loan_id)
            if loan is None:
                return None, f"出借合同 {loan_id} 不存在"
            if loan["status"] != ST_DELIVERED:
                return None, f"仅「{ST_DELIVERED}」合同可以完结，当前状态为「{loan['status']}」"
            loan["status"] = ST_FINISHED
            loan["pending"] = False
            loan["完结日期"] = date.today().isoformat()
            return loan, f"合同 {loan['办理编号']} 已完结"

    def return_application(self, loan_id: int, reason: str = "") -> tuple[dict[str, Any] | None, str]:
        """退回受理单：仅受理阶段可退；不触碰任何已出借合同的证书编号。"""
        with store.lock:
            loan = store.find(self.MODULE, loan_id)
            if loan is None:
                return None, f"出借合同 {loan_id} 不存在"
            if loan["status"] != ST_RECEIVED:
                return None, f"仅「{ST_RECEIVED}」受理单可以退回，当前状态为「{loan['status']}」"
            loan["status"] = ST_RETURNED
            loan["pending"] = False
            loan["abnormal"] = True
            loan["退回原因"] = reason or "资料不齐，退回受理单"
            return loan, f"受理单 {loan['办理编号']} 已退回（未签约，未产生证书编号）"

    # ── 查询与历史核验 ────────────────────────────────────────────

    def list_loans(self, work_id: int | None = None) -> list[dict[str, Any]]:
        with store.lock:
            rows = store.rows(self.MODULE)
            if work_id is None:
                return [dict(row) for row in rows]
            return [dict(row) for row in rows if row.get("作品ID") == work_id]

    def in_flight_contracts(self, work_id: int) -> list[dict[str, Any]]:
        """在途合同：已签约/已交付但尚未完结。"""
        with store.lock:
            return [
                dict(row) for row in store.rows(self.MODULE)
                if row.get("作品ID") == work_id and row.get("status") in (ST_SIGNED, ST_DELIVERED)
            ]

    def verify_loan_certificate(self, loan_id: int) -> dict[str, Any]:
        """凭合同办理编号核验当时使用的证书；旧证书号即使已被新版本替代也能核验。"""
        with store.lock:
            loan = store.find(self.MODULE, loan_id)
            if loan is None:
                return {"ok": False, "signable": False, "message": f"出借合同 {loan_id} 不存在"}
            cert_no = loan.get("证书编号")
            if not cert_no:
                return {
                    "ok": True,
                    "verified": False,
                    "办理编号": loan.get("办理编号"),
                    "合同状态": loan.get("status"),
                    "message": "该受理单未签约，没有可核验的证书编号",
                }
            cert = next(
                (row for row in store.rows("authentication") if row.get("登记编号") == cert_no),
                None,
            )
            # 历史合同按当时版本核验：证书当前状态不影响已办成的交付。
            still_current = bool(cert and cert.get("current") and cert.get("status") == ST_ISSUED)
            return {
                "ok": True,
                "verified": True,
                "办理编号": loan.get("办理编号"),
                "合同状态": loan.get("status"),
                "证书编号": cert_no,
                "证书版本": loan.get("证书版本"),
                "签约日期": loan.get("签约日期"),
                "证书当前状态": cert.get("status") if cert else "证书记录已归档",
                "仍为当前在用版本": still_current,
                "message": (
                    f"历史合同 {loan['办理编号']} 凭旧证书号 {cert_no} 核验通过，"
                    + ("该版本仍为当前在用证书" if still_current else "该版本已被替代或停用，不影响历史出借留痕")
                ),
            }

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status: dict[str, int] = {}
        for row in rows:
            by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "count": len(rows),
            "by_status": by_status,
            "in_flight": sum(1 for row in rows if row.get("status") in (ST_SIGNED, ST_DELIVERED)),
        }
