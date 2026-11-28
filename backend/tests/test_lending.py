"""签发异议、认证版本化与参展出借全流程测试。

覆盖需求：
1. 签发异议产出认证暂停回执，审核中的作品有可供出借端读取的处置状态；
2. 暂停期/更正中/已退回/已撤回证书不可用于新出借签约；
3. 同一作品同一种认证同一时点只能有一个 current 版本；
4. 没有评审结论的更正件不能作为已签发证书交给借展方；
5. 退回更正件不抹掉此前已出借使用的证书编号；
6. 出借受理先给办理编号（未签约），签约时再核对暂停回执；
7. 已交付合同按当时版本留痕，后续证书变更不影响历史核验；
8. 并发签约与在途合同都能查可签约性，历史数据可凭旧证书号核验。
"""
from __future__ import annotations

import threading

import pytest

from app.services.authentication import (
    ST_CORRECTING,
    ST_ISSUED,
    ST_REJECTED,
    ST_SUSPENDED,
    ST_WITHDRAWN,
    AuthenticationService,
)
from app.services.lending import LendingService, ST_DELIVERED, ST_RECEIVED, ST_SIGNED
from app.store import store


@pytest.fixture(autouse=True)
def isolate_lending_tables():
    """每个用例前清空认证/出借/回执表，避免共享内存仓库相互污染。"""
    store.reset_tables(["authentication", "loan_contract", "suspension_receipt"])
    yield
    store.reset_tables(["authentication", "loan_contract", "suspension_receipt"])


@pytest.fixture()
def auth_service() -> AuthenticationService:
    return AuthenticationService()


@pytest.fixture()
def lending_service() -> LendingService:
    return LendingService()


def _seed_issued_certificate(auth_service: AuthenticationService, work_id: int = 1,
                             auth_type: str = "竹雕技艺认证") -> dict:
    """造一张已签发、关联作品、标记 current 的证书。"""
    entry, missing = auth_service.create_entry({
        "认证类型": auth_type,
        "评审专家": "评审组甲",
        "认证日期": "2026-09-10",
        "有效期限": "2027-09-10",
        "登记编号": f"AUTH-T{work_id}-001",
        "负责人": "保护专员",
        "生效版本": "v1",
        "备注说明": "首版证书",
    })
    assert not missing
    entry["作品ID"] = work_id
    entry["作品名称"] = store.find("creation_work", work_id)["作品名称"]
    issued, msg = auth_service.run_action(entry["id"], "签发认证")
    assert issued is not None, msg
    return issued


class TestObjectionAndSuspensionReceipt:
    """规则1/2：签发异议 → 暂停回执 → 出借端可读取处置状态。"""

    def test_objection_issues_suspension_receipt(self, auth_service, lending_service):
        cert = _seed_issued_certificate(auth_service, work_id=1)
        # 异议前可签约
        before = lending_service.signability(1)
        assert before["signable"] is True
        assert before["证书编号"] == cert["登记编号"]

        entry, msg = auth_service.run_action(cert["id"], "提出异议", "竹雕展签尺寸复核")
        assert entry is not None
        assert entry["status"] == ST_SUSPENDED
        assert entry["current"] is False
        assert "暂停回执" in msg

        receipts = store.rows("suspension_receipt")
        assert receipts, "提出异议必须生成认证暂停回执"
        receipt = receipts[-1]
        assert receipt["认证ID"] == cert["id"]
        assert receipt["作品ID"] == 1
        assert receipt["暂停状态"] == "生效中"

        # 出借端读到的处置状态：不可签约，并能拿到回执编号
        check = lending_service.signability(1)
        assert check["signable"] is False
        assert check["暂停回执"] == receipt["回执编号"]
        assert "暂停" in check["message"]

    def test_objection_only_allowed_on_issued(self, auth_service):
        entry, _ = auth_service.create_entry({
            "认证类型": "草编认证", "评审专家": "评审组乙", "认证日期": "2026-10-01"})
        result, msg = auth_service.run_action(entry["id"], "提出异议")
        assert result is None
        assert "仅已签发证书" in msg

    def test_objection_requires_linked_work(self, auth_service):
        entry, _ = auth_service.create_entry({
            "认证类型": "未关联作品认证", "评审专家": "评审组乙", "认证日期": "2026-10-01"})
        auth_service.run_action(entry["id"], "签发认证")
        result, msg = auth_service.run_action(entry["id"], "提出异议")
        assert result is None
        assert "关联作品" in msg


class TestSingleCurrentVersion:
    """规则3：同一作品同一种认证同一时点只能有一个版本可用于新出借。"""

    def test_cannot_issue_two_current_versions(self, auth_service):
        first = _seed_issued_certificate(auth_service, work_id=2, auth_type="漆器认证")
        second, _ = auth_service.create_entry({
            "认证类型": "漆器认证", "评审专家": "评审组丙", "认证日期": "2026-10-02",
            "登记编号": "AUTH-T2-002"})
        second["作品ID"] = 2
        second["作品名称"] = first["作品名称"]
        result, msg = auth_service.run_action(second["id"], "签发认证")
        assert result is None
        assert "同一时点只能签发一个版本" in msg

    def test_different_auth_type_can_coexist(self, auth_service, lending_service):
        _seed_issued_certificate(auth_service, work_id=2, auth_type="漆器认证")
        other, _ = auth_service.create_entry({
            "认证类型": "知识产权认证", "评审专家": "评审组丙", "认证日期": "2026-10-02",
            "登记编号": "AUTH-T2-IP"})
        other["作品ID"] = 2
        other["作品名称"] = store.find("creation_work", 2)["作品名称"]
        issued, msg = auth_service.run_action(other["id"], "签发认证")
        assert issued is not None, msg
        # 指定认证类型时各自可签约
        assert lending_service.signability(2, "漆器认证")["signable"] is True
        assert lending_service.signability(2, "知识产权认证")["signable"] is True


class TestCorrectionWithoutConclusion:
    """规则4：没有评审结论的更正件不能作为已签发证书。"""

    def test_correcting_certificate_not_signable_after_objection(
        self, auth_service, lending_service
    ):
        cert = _seed_issued_certificate(auth_service, work_id=1, auth_type="竹雕技艺认证")
        # 异议暂停后再送更正件：暂停回执生效中，不可签约
        auth_service.run_action(cert["id"], "提出异议", "展签尺寸复核")
        correction, msg = auth_service.run_action(cert["id"], "报送更正", "展签尺寸更正")
        assert correction is not None
        assert correction["status"] == ST_CORRECTING
        assert correction["current"] is False
        assert correction["评审结论"] is None

        check = lending_service.signability(1)
        assert check["signable"] is False
        assert "暂停回执" in check["message"]

    def test_plain_correction_keeps_original_certificate_signable(
        self, auth_service, lending_service
    ):
        # 非异议路径：更正审查期间原证书仍合法有效、仍可签约；
        # 被禁止的是把无结论更正件当成已签发证书。
        cert = _seed_issued_certificate(auth_service, work_id=1, auth_type="竹雕技艺认证")
        correction, _ = auth_service.run_action(cert["id"], "报送更正", "展签尺寸更正")
        assert correction["current"] is False
        stored_parent = store.find("authentication", cert["id"])
        assert stored_parent["current"] is True

        check = lending_service.signability(1)
        assert check["signable"] is True
        assert check["证书编号"] == cert["登记编号"]  # 只能用原证书，不会用更正件

    def test_issue_correction_requires_conclusion_text(self, auth_service):
        cert = _seed_issued_certificate(auth_service, work_id=1, auth_type="竹雕技艺认证")
        correction, _ = auth_service.run_action(cert["id"], "报送更正", "展签尺寸更正")
        result, msg = auth_service.run_action(correction["id"], "出具更正结论", "   ")
        assert result is None
        assert "评审更正结论" in msg

    def test_stamped_conclusion_becomes_single_current(self, auth_service, lending_service):
        cert = _seed_issued_certificate(auth_service, work_id=1, auth_type="竹雕技艺认证")
        # 先暂停（异议），再走更正
        auth_service.run_action(cert["id"], "提出异议", "尺寸复核")
        correction, _ = auth_service.run_action(cert["id"], "报送更正", "展签尺寸更正")
        concluded, msg = auth_service.run_action(
            correction["id"], "出具更正结论", "评审盖章：尺寸以实测为准，同意换发")
        assert concluded is not None, msg
        assert concluded["status"] == ST_ISSUED
        assert concluded["current"] is True
        assert concluded["评审盖章"] is True

        # 旧版本不再 current，暂停回执被解除
        old = store.find("authentication", cert["id"])
        assert old["current"] is False
        receipt = store.rows("suspension_receipt")[-1]
        assert receipt["暂停状态"] == "已解除"
        assert receipt["替代证书编号"] == concluded["登记编号"]

        # 出借端只能用新版本签约
        check = lending_service.signability(1)
        assert check["signable"] is True
        assert check["证书编号"] == concluded["登记编号"]
        currents = [
            row for row in store.rows("authentication")
            if row.get("作品ID") == 1 and row.get("认证类型") == "竹雕技艺认证" and row.get("current")
        ]
        assert len(currents) == 1


class TestRejectCorrectionKeepsHistory:
    """规则5：退回更正件不能抹掉此前已出借使用的证书编号。"""

    def test_rejected_correction_not_signable_and_loan_keeps_cert_no(
        self, auth_service, lending_service
    ):
        cert = _seed_issued_certificate(auth_service, work_id=3, auth_type="木雕认证")
        # 先办成一笔已交付的出借
        loan, _ = lending_service.apply_loan(3, exhibition="秋季木雕展", auth_type="木雕认证")
        signed, msg = lending_service.sign_loan(loan["id"])
        assert signed is not None, msg
        lending_service.deliver_loan(loan["id"])
        locked_no = signed["证书编号"]

        # 证书暂停后送更正件，再退回更正件
        auth_service.run_action(cert["id"], "提出异议", "展签异议")
        correction, _ = auth_service.run_action(cert["id"], "报送更正", "展签文字更正")
        rejected, msg = auth_service.run_action(correction["id"], "退回更正件", "证据不足")
        assert rejected is not None
        assert rejected["status"] == ST_REJECTED
        assert rejected["current"] is False

        # 更正件不能当已签发证书
        check = lending_service.signability(3, "木雕认证")
        assert check["signable"] is False

        # 历史交付合同上的证书编号原样保留，仍可凭旧号核验
        verification = lending_service.verify_loan_certificate(loan["id"])
        assert verification["verified"] is True
        assert verification["证书编号"] == locked_no
        stored = store.find("loan_contract", loan["id"])
        assert stored["证书编号"] == locked_no

    def test_rejected_plain_correction_restores_parent_for_new_loan(
        self, auth_service, lending_service
    ):
        """非异议路径退回更正件：原证书恢复/保持在用，新出借仍可凭原证书签约。"""
        cert = _seed_issued_certificate(auth_service, work_id=2, auth_type="漆器认证")
        correction, _ = auth_service.run_action(cert["id"], "报送更正", "展签文字更正")
        rejected, msg = auth_service.run_action(correction["id"], "退回更正件", "证据不足")
        assert rejected is not None
        assert rejected["status"] == ST_REJECTED

        parent = store.find("authentication", cert["id"])
        assert parent["current"] is True
        check = lending_service.signability(2, "漆器认证")
        assert check["signable"] is True
        assert check["证书编号"] == cert["登记编号"]

        # 随后仍可正常办理一笔新借展
        loan, _ = lending_service.apply_loan(2, auth_type="漆器认证")
        signed, msg = lending_service.sign_loan(loan["id"])
        assert signed is not None, msg
        assert signed["证书编号"] == cert["登记编号"]


class TestLoanLifecycle:
    """规则6：受理先给办理编号未签约；签约时核对暂停回执。"""

    def test_apply_then_sign_then_deliver(self, auth_service, lending_service):
        _seed_issued_certificate(auth_service, work_id=1, auth_type="竹雕技艺认证")
        loan, msg = lending_service.apply_loan(1, exhibition="竹雕专题展", auth_type="竹雕技艺认证")
        assert loan["status"] == ST_RECEIVED
        assert loan["办理编号"].startswith("LOAN-")
        assert loan["证书编号"] is None  # 受理阶段不锁证书

        signed, msg = lending_service.sign_loan(loan["id"])
        assert signed is not None
        assert signed["status"] == ST_SIGNED
        assert signed["证书编号"]
        assert signed["签约日期"]

        delivered, _ = lending_service.deliver_loan(loan["id"])
        assert delivered["status"] == ST_DELIVERED
        assert delivered["交付日期"]

    def test_sign_blocked_while_suspended(self, auth_service, lending_service):
        cert = _seed_issued_certificate(auth_service, work_id=1, auth_type="竹雕技艺认证")
        loan, _ = lending_service.apply_loan(1, auth_type="竹雕技艺认证")
        auth_service.run_action(cert["id"], "提出异议", "尺寸复核")
        result, msg = lending_service.sign_loan(loan["id"])
        assert result is None
        assert "暂停回执" in msg
        # 受理单仍停留在已受理，没有写入证书编号
        stored = store.find("loan_contract", loan["id"])
        assert stored["status"] == ST_RECEIVED
        assert stored["证书编号"] is None

    def test_return_application_does_not_touch_signed_cert_no(self, auth_service, lending_service):
        cert = _seed_issued_certificate(auth_service, work_id=2, auth_type="漆器认证")
        kept_loan, _ = lending_service.apply_loan(2, exhibition="第一季", auth_type="漆器认证")
        signed, _ = lending_service.sign_loan(kept_loan["id"])
        lending_service.deliver_loan(kept_loan["id"])
        locked = signed["证书编号"]

        # 另一笔新受理单被退回
        new_loan, _ = lending_service.apply_loan(2, exhibition="第二季", auth_type="漆器认证")
        returned, msg = lending_service.return_application(new_loan["id"], "资料不全")
        assert returned is not None
        assert "退回" in msg
        assert returned["证书编号"] is None

        # 已交付合同的证书编号不受影响
        assert store.find("loan_contract", kept_loan["id"])["证书编号"] == locked
        assert store.find("authentication", cert["id"])["登记编号"] == cert["登记编号"]

    def test_cannot_sign_returned_or_signed_loan(self, auth_service, lending_service):
        _seed_issued_certificate(auth_service, work_id=2, auth_type="漆器认证")
        loan, _ = lending_service.apply_loan(2, auth_type="漆器认证")
        lending_service.return_application(loan["id"])
        result, msg = lending_service.sign_loan(loan["id"])
        assert result is None
        assert "可以签约" in msg


class TestHistoricalVerification:
    """规则7/8：已办成交付按当时版本核对，旧证书号可核验，后续再办新借展。"""

    def test_old_cert_number_verifiable_after_replacement(self, auth_service, lending_service):
        cert = _seed_issued_certificate(auth_service, work_id=1, auth_type="竹雕技艺认证")
        loan, _ = lending_service.apply_loan(1, exhibition="上一季竹雕展", auth_type="竹雕技艺认证")
        signed, _ = lending_service.sign_loan(loan["id"])
        lending_service.deliver_loan(loan["id"])
        old_no = signed["证书编号"]

        # 异议 → 更正 → 盖章换发新版本
        auth_service.run_action(cert["id"], "提出异议", "展签复核")
        correction, _ = auth_service.run_action(cert["id"], "报送更正", "展签尺寸更正")
        new_cert, _ = auth_service.run_action(
            correction["id"], "出具更正结论", "评审盖章同意换发")

        # 历史合同凭旧证书号核验通过，并提示版本已被替代
        verification = lending_service.verify_loan_certificate(loan["id"])
        assert verification["verified"] is True
        assert verification["证书编号"] == old_no
        assert verification["仍为当前在用版本"] is False
        assert "核验通过" in verification["message"]

        # 随后再办一笔新借展，使用新证书号
        new_loan, _ = lending_service.apply_loan(1, exhibition="新一季竹雕展", auth_type="竹雕技艺认证")
        new_signed, msg = lending_service.sign_loan(new_loan["id"])
        assert new_signed is not None, msg
        assert new_signed["证书编号"] == new_cert["登记编号"]
        assert new_signed["证书编号"] != old_no

    def test_verification_unsigned_application(self, lending_service):
        loan, _ = lending_service.apply_loan(1, exhibition="未成行展览")
        result = lending_service.verify_loan_certificate(loan["id"])
        assert result["verified"] is False
        assert "未签约" in result["message"]

    def test_withdrawn_cert_blocks_new_loan_but_history_remains(self, auth_service, lending_service):
        cert = _seed_issued_certificate(auth_service, work_id=2, auth_type="漆器认证")
        loan, _ = lending_service.apply_loan(2, auth_type="漆器认证")
        signed, _ = lending_service.sign_loan(loan["id"])
        lending_service.deliver_loan(loan["id"])

        auth_service.run_action(cert["id"], "撤回记录")
        assert cert["status"] == ST_WITHDRAWN
        assert lending_service.signability(2, "漆器认证")["signable"] is False

        verification = lending_service.verify_loan_certificate(loan["id"])
        assert verification["verified"] is True
        assert verification["证书当前状态"] == ST_WITHDRAWN


class TestInFlightAndConcurrency:
    """规则8：并发时新出借状态和在途合同都能查是否可签约。"""

    def test_in_flight_contracts_listed_with_signability(self, auth_service, lending_service):
        _seed_issued_certificate(auth_service, work_id=1, auth_type="竹雕技艺认证")
        loan_a, _ = lending_service.apply_loan(1, exhibition="在途展A", auth_type="竹雕技艺认证")
        lending_service.sign_loan(loan_a["id"])
        loan_b, _ = lending_service.apply_loan(1, exhibition="在途展B", auth_type="竹雕技艺认证")
        lending_service.sign_loan(loan_b["id"])
        lending_service.deliver_loan(loan_b["id"])

        overview = lending_service.list_loans(1)
        assert len(overview) == 2
        in_flight = lending_service.in_flight_contracts(1)
        assert {item["id"] for item in in_flight} == {loan_a["id"], loan_b["id"]}

        check = lending_service.signability(1)
        assert check["signable"] is True  # 证书仍在用，新出借仍可签约

    def test_concurrent_sign_attempts_are_serialized(self, auth_service, lending_service):
        """并发签约 + 并发异议：锁保证状态一致，不会出现两份矛盾的合同快照。"""
        cert = _seed_issued_certificate(auth_service, work_id=3, auth_type="木雕认证")
        loans = []
        for i in range(6):
            loan, _ = lending_service.apply_loan(3, exhibition=f"并发展{i}", auth_type="木雕认证")
            loans.append(loan["id"])

        outcomes: list[tuple[int, bool, str | None]] = []
        barrier = threading.Barrier(len(loans) + 1)

        def worker(loan_id: int) -> None:
            barrier.wait()
            signed, msg = lending_service.sign_loan(loan_id)
            outcomes.append((loan_id, signed is not None, signed["证书编号"] if signed else msg))

        threads = [threading.Thread(target=worker, args=(loan_id,)) for loan_id in loans]
        for thread in threads:
            thread.start()
        barrier.wait()
        # 在签约线程起跑的同时提出异议
        objection, msg = auth_service.run_action(cert["id"], "提出异议", "并发时刻展签复核")
        for thread in threads:
            thread.join()

        signed_ok = [item for item in outcomes if item[1]]
        rejected = [item for item in outcomes if not item[1]]
        # 要么异议先生效（全部拒签），要么部分合同在暂停前完成签约，二者必居其一且状态自洽
        if objection is not None:
            stored = store.find("authentication", cert["id"])
            if stored["status"] == ST_SUSPENDED:
                # 已签约合同必须锁的是暂停前的同一证书号；拒签单不得带证书编号
                for loan_id, ok, value in outcomes:
                    contract = store.find("loan_contract", loan_id)
                    if ok:
                        assert contract["证书编号"] == cert["登记编号"]
                    else:
                        assert contract["证书编号"] is None
                        assert "暂停" in value
        # 暂停后新受理的合同必然不可签约
        later, _ = lending_service.apply_loan(3, exhibition="暂停后新展", auth_type="木雕认证")
        result, msg = lending_service.sign_loan(later["id"])
        assert result is None
        assert "暂停回执" in msg
        # 已经签约的合同仍在在途台账里
        assert all(
            store.find("loan_contract", loan_id)["status"] in (ST_SIGNED, ST_RECEIVED)
            for loan_id in loans
        )
