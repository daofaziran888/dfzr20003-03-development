"""作品认证领域服务。

在通用登记骨架之上承载认证版本化与签发异议处理：
- 状态：草稿 → 待确认 → 已确认（已签发）→ 已暂停（异议处理中）→ 已撤回；
  馆方送来的展签更正件走「更正中 → 已签发/已退回」的版本链。
- 同一作品 + 同一认证类型在同一时点只能有一个 current 版本可用于新出借。
- 「提出异议」会签发一张认证暂停回执，出借端凭回执判断证书还能否签约。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 认证状态
ST_DRAFT = "草稿"
ST_PENDING = "待确认"
ST_ISSUED = "已确认"          # 已签发证书
ST_SUSPENDED = "已暂停"       # 签发异议处理中（持有暂停回执）
ST_WITHDRAWN = "已撤回"
ST_CORRECTING = "更正中"      # 馆方送来更正件，等待评审结论
ST_REJECTED = "已退回"        # 更正件被评审退回，不能当已签发证书

# 可用于「新出借签约」的唯一状态
SIGNABLE_STATUS = ST_ISSUED


class AuthenticationService(BaseModuleService):
    MODULE = "authentication"
    ENTITY = "认证"
    OPERATION_TERM = "签发认证"
    LIST_FIELDS = ["认证类型", "评审专家", "认证日期", "有效期限", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["认证类型", "评审专家", "认证日期"]
    STATUS_ORDER = [ST_DRAFT, ST_PENDING, ST_ISSUED, ST_SUSPENDED, ST_CORRECTING, ST_REJECTED, ST_WITHDRAWN]
    ACTION_RULES = {
        "签发认证": ST_ISSUED,
        "提交确认": ST_PENDING,
        "提出异议": ST_SUSPENDED,
        "撤回记录": ST_WITHDRAWN,
        "报送更正": ST_CORRECTING,
        "出具更正结论": ST_ISSUED,
        "退回更正件": ST_REJECTED,
    }
    NEGATIVE_ACTIONS = ["提出异议", "撤回记录", "退回更正件"]

    # ── 通用骨架的小幅定制 ────────────────────────────────────────

    def run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        action = (action or "").strip()
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        with store.lock:
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

            # 提出异议：仅已签发证书可被暂停，并产出认证暂停回执。
            if action == "提出异议":
                return self._raise_objection(entry, remark)
            # 撤回：已暂停的认证同样允许撤回。
            if action == "撤回记录":
                return self._withdraw(entry)
            # 馆方送来展签更正件：基于已签发/已暂停证书派生一个更正版本。
            if action == "报送更正":
                return self._submit_correction(entry, remark)
            # 评审盖章的更正结论：更正件升级为新的已签发版本。
            if action == "出具更正结论":
                return self._issue_correction(entry, remark)
            # 评审退回更正件：该更正件不得作为已签发证书。
            if action == "退回更正件":
                return self._reject_correction(entry, remark)
            # 签发认证：同一作品同一认证类型只能有一个 current 版本。
            if action == "签发认证":
                conflict = self._current_conflict(entry)
                if conflict is not None:
                    return None, (
                        f"作品「{entry.get('作品名称') or '?'}」的{entry.get('认证类型')}"
                        f"已有在用证书（编号 {conflict.get('登记编号')}），同一时点只能签发一个版本"
                    )
                entry["status"] = ST_ISSUED
                entry["current"] = True
                entry["pending"] = False
                entry["abnormal"] = False
                return entry, f"{self.ENTITY}已{action}"

            # 提交确认等通用流转
            entry["status"] = target
            entry["pending"] = target in (ST_DRAFT, ST_PENDING)
            entry["abnormal"] = action in self.NEGATIVE_ACTIONS
            return entry, f"{self.ENTITY}已{action}"

    # ── 签发异议处理 ──────────────────────────────────────────────

    def _raise_objection(self, entry: dict[str, Any], reason: str | None) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != ST_ISSUED:
            return None, f"仅已签发证书可提出异议，当前状态为「{entry.get('status')}」"
        work_id = entry.get("作品ID")
        if work_id is None:
            return None, "该认证尚未关联作品，无法办理签发异议"
        # 暂停在用版本：它不再是可用于新出借的 current 版本。
        entry["status"] = ST_SUSPENDED
        entry["current"] = False
        entry["pending"] = True
        entry["abnormal"] = True

        receipt_rows = store.rows("suspension_receipt")
        receipt_id = store.next_id("suspension_receipt")
        receipt = {
            "id": receipt_id,
            "回执编号": f"SUS-{date.today().strftime('%Y%m%d')}-{receipt_id:04d}",
            "认证ID": entry["id"],
            "证书编号": entry.get("登记编号", ""),
            "作品ID": work_id,
            "作品名称": entry.get("作品名称", ""),
            "认证类型": entry.get("认证类型", ""),
            "异议事由": (reason or "").strip() or "馆方展签信息异议，待复核",
            "暂停状态": "生效中",
            "认证暂停时状态": ST_SUSPENDED,
            "办理日期": date.today().isoformat(),
            "解除日期": None,
            "替代证书编号": None,
        }
        receipt_rows.append(receipt)
        entry["暂停回执编号"] = receipt["回执编号"]
        return entry, f"已受理签发异议并出具认证暂停回执 {receipt['回执编号']}，证书暂停用于新出借"

    def _withdraw(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        entry["status"] = ST_WITHDRAWN
        entry["current"] = False
        entry["pending"] = False
        entry["abnormal"] = True
        self._close_receipts(entry, reason="认证已撤回")
        return entry, f"{self.ENTITY}已撤回记录"

    # ── 证书更正版本链 ────────────────────────────────────────────

    def _submit_correction(self, entry: dict[str, Any], remark: str | None) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") not in (ST_ISSUED, ST_SUSPENDED):
            return None, f"仅已签发或已暂停证书可报送更正件，当前状态为「{entry.get('status')}」"
        work_id = entry.get("作品ID")
        if work_id is None:
            return None, "该认证尚未关联作品，无法报送展签更正件"
        rows = store.rows(self.MODULE)
        new_id = store.next_id(self.MODULE)
        # 派生更正版本：沿用作品与认证类型，版本号 +1；没有评审结论前停在「更正中」。
        new_version = int(entry.get("证书版本") or 1) + 1
        correction = {
            "id": new_id,
            "status": ST_CORRECTING,
            "pending": True,
            "abnormal": True,
            "current": False,
            "作品ID": work_id,
            "作品名称": entry.get("作品名称", ""),
            "认证类型": entry.get("认证类型", ""),
            "评审专家": entry.get("评审专家", ""),
            "认证日期": date.today().isoformat(),
            "有效期限": entry.get("有效期限", ""),
            "登记编号": f"{entry.get('登记编号', 'AUTH')}-R{new_version}",
            "负责人": entry.get("负责人", ""),
            "生效版本": f"v{new_version}",
            "证书版本": new_version,
            "父版本认证ID": entry["id"],
            "根证书编号": entry.get("根证书编号") or entry.get("登记编号", ""),
            "更正事项": (remark or "").strip() or "馆方证书展签更正件",
            "评审结论": None,
            "备注说明": "馆方送来的展签更正件，等待评审盖章结论",
        }
        rows.append(correction)
        # 更正件本身在拿到盖章结论前不是已签发证书，永不持有 current；
        # 若父版本仍处已签发（非异议路径），其继续作为当前可出借版本，
        # 暂停路径下父版本早已让出 current，这里无需改动。
        return correction, (
            f"已登记展签更正件（编号 {correction['登记编号']}），状态为「{ST_CORRECTING}」，"
            "等待评审盖章结论，期间不能作为已签发证书出借"
        )

    def _issue_correction(self, entry: dict[str, Any], conclusion: str | None) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != ST_CORRECTING:
            return None, f"仅「{ST_CORRECTING}」的更正件可出具评审结论，当前状态为「{entry.get('status')}」"
        text = (conclusion or "").strip()
        if not text:
            return None, "评审更正结论必须随盖章结论一并填写，缺少结论不能签发新证书"
        entry["status"] = ST_ISSUED
        entry["current"] = True
        entry["pending"] = False
        entry["abnormal"] = False
        entry["评审结论"] = text
        entry["评审盖章"] = True
        # 同链上的旧版本与其他在用版本让位，并关闭它们关联的暂停回执。
        for row in store.rows(self.MODULE):
            if row["id"] == entry["id"]:
                continue
            if row.get("作品ID") == entry.get("作品ID") and row.get("认证类型") == entry.get("认证类型"):
                if row.get("current"):
                    row["current"] = False
                if row.get("status") == ST_SUSPENDED:
                    self._close_receipts(row, reason=f"更正证书 {entry['登记编号']} 已生效",
                                         replacement=entry["登记编号"])
        return entry, (
            f"评审盖章结论已登记，更正证书 {entry['登记编号']} 生效，"
            "成为该作品该认证类型当前唯一可出借版本"
        )

    def _reject_correction(self, entry: dict[str, Any], reason: str | None) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != ST_CORRECTING:
            return None, f"仅「{ST_CORRECTING}」的更正件可退回，当前状态为「{entry.get('status')}」"
        entry["status"] = ST_REJECTED
        entry["current"] = False
        entry["pending"] = False
        entry["abnormal"] = True
        entry["评审结论"] = (reason or "").strip() or "评审退回：更正件不予采信"
        entry["评审盖章"] = False
        # 退回更正件不影响此前已出借使用的证书编号。
        parent_id = entry.get("父版本认证ID")
        if parent_id is not None:
            parent = store.find(self.MODULE, int(parent_id))
            if parent is not None:
                if parent.get("status") == ST_SUSPENDED:
                    # 异议路径：父版本仍暂停，暂停回执继续有效。
                    return entry, (
                        f"更正件 {entry['登记编号']} 已退回，不能作为已签发证书；"
                        f"原证书 {parent.get('登记编号')} 仍处暂停，暂停回执 {parent.get('暂停回执编号')} 继续有效"
                    )
                if parent.get("status") == ST_ISSUED:
                    # 非异议路径：原证书仍然有效，恢复为该作品该认证类型的唯一在用版本。
                    parent["current"] = True
                    return entry, (
                        f"更正件 {entry['登记编号']} 已退回，不能作为已签发证书；"
                        f"原证书 {parent.get('登记编号')} 恢复为当前可出借版本"
                    )
        return entry, f"更正件 {entry['登记编号']} 已退回，不能作为已签发证书交给借展方"

    # ── 版本与回执辅助 ────────────────────────────────────────────

    def _current_conflict(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """同一作品同一认证类型下，除自身外是否已有 current 在用版本。"""
        work_id = entry.get("作品ID")
        if work_id is None:
            return None
        for row in store.rows(self.MODULE):
            if row["id"] == entry["id"]:
                continue
            if (
                row.get("作品ID") == work_id
                and row.get("认证类型") == entry.get("认证类型")
                and row.get("current")
            ):
                return row
        return None

    def _close_receipts(
        self,
        entry: dict[str, Any],
        *,
        reason: str,
        replacement: str | None = None,
    ) -> None:
        for receipt in store.rows("suspension_receipt"):
            if receipt.get("认证ID") == entry["id"] and receipt.get("暂停状态") == "生效中":
                receipt["暂停状态"] = "已解除"
                receipt["解除日期"] = date.today().isoformat()
                receipt["解除原因"] = reason
                if replacement:
                    receipt["替代证书编号"] = replacement

    # ── 出借端读取的处置状态 ──────────────────────────────────────

    def current_certificate(self, work_id: int, auth_type: str | None = None) -> dict[str, Any] | None:
        """返回作品当前可用于新出借的证书版本（同一时点至多一个）。"""
        for row in store.rows(self.MODULE):
            if (
                row.get("作品ID") == work_id
                and row.get("status") == ST_ISSUED
                and row.get("current")
                and (auth_type is None or row.get("认证类型") == auth_type)
            ):
                return row
        return None

    def active_suspension(self, work_id: int, auth_type: str | None = None) -> dict[str, Any] | None:
        """返回作品当前生效中的认证暂停回执（出借端用它核对证书能否签约）。"""
        for receipt in store.rows("suspension_receipt"):
            if (
                receipt.get("作品ID") == work_id
                and receipt.get("暂停状态") == "生效中"
                and (auth_type is None or receipt.get("认证类型") == auth_type)
            ):
                return receipt
        return None

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        snapshot["current_versions"] = sum(1 for row in rows if row.get("current"))
        snapshot["suspended"] = sum(1 for row in rows if row.get("status") == ST_SUSPENDED)
        snapshot["correcting"] = sum(1 for row in rows if row.get("status") == ST_CORRECTING)
        snapshot["suspension_receipts"] = len(store.rows("suspension_receipt"))
        return snapshot
