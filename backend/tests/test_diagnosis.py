"""否认感知诊断引擎与证据链研判流程的回归测试。

覆盖任务要求的核心验收点：
- 纯否定输入 -> 未知且原因可查；
- 否定 + 未被否认的绝缘症状 -> 电气故障，被否认症状不计贡献；
- 多来源每个症状都能回查到来源与原句；
- 同一事件两份矛盾来源下，签字回执冻结当次证据，后到证据不改写原回执；
- 复查必须以新的合法来源为依据，复查单签字后与预测列表分类对得上。
"""
from __future__ import annotations

import pytest

from app.model import classify
from app.diagnosis.engine import analyze_sources
from app.diagnosis.service import (
    SCENARIO_CODE,
    SCENARIO_SOURCE_A,
    SCENARIO_SOURCE_B,
    NEGATION_WITH_INSULATION_TEXT,
    PURE_NEGATION_TEXT,
    DiagnosisError,
    diagnosis_service as ds,
)
from app.store import store


ORIGINAL_BUG_TEXT = "本次诊断未见振动异常，轴承振动幅值在正常范围内。"


@pytest.fixture(autouse=True)
def clean_scenario():
    """每个用例前后都把演练事件重置为「单来源 A、R1 待签」的初始状态。"""
    ds.reset_scenario()
    yield
    ds.reset_scenario()


class TestNegationAwareClassifier:
    def test_original_buggy_text_now_unknown(self):
        # 修复前：轴承故障 / 置信度 1.0（「振动异常」被否定词管辖仍计分）。
        result = classify(ORIGINAL_BUG_TEXT)
        assert result["category"] == "未知"
        assert result["confidence"] == 0.0
        assert "未知" in result["reason"]
        assert "振动异常" in result["reason"]
        vib = [f for f in result["findings"] if f["symptom"] == "振动异常"]
        assert len(vib) == 1
        assert vib[0]["polarity"] == "denied"
        assert vib[0]["contributes"] is False
        assert vib[0]["negation_cue"] == "未见"

    def test_explicit_denial_phrasing(self):
        for text in (
            "诊断记录明确否认振动异常。",
            "现场结论：振动异常被否认，排除轴承故障可能。",
            PURE_NEGATION_TEXT,
        ):
            result = classify(text)
            assert result["category"] == "未知", text
            assert result["confidence"] == 0.0, text
            denied = [f for f in result["findings"] if f["polarity"] == "denied"]
            assert denied, text
            assert all(not f["contributes"] for f in result["findings"])
            assert result["reason"]  # 原因可查

    def test_negation_plus_unaverred_insulation_is_electrical(self):
        result = classify(NEGATION_WITH_INSULATION_TEXT)
        assert result["category"] == "电气故障"
        assert result["confidence"] == 1.0
        vib = next(f for f in result["findings"] if f["symptom"] == "振动异常")
        assert vib["polarity"] == "denied"
        assert vib["contributes"] is False  # 被否认的振动不能作为贡献项
        insulation = [f for f in result["findings"] if f["symptom"] == "绝缘"]
        assert insulation
        assert all(f["polarity"] == "confirmed" and f["contributes"] for f in insulation)
        # 电气分类的贡献 id 只包含确认症状。
        elec = next(b for b in result["breakdown"] if b["category"] == "电气故障")
        assert set(elec["contribution_finding_ids"]) == {
            f["finding_id"] for f in result["findings"]
            if f["category"] == "电气故障" and f["contributes"]
        }
        assert vib["finding_id"] in next(
            b for b in result["breakdown"] if b["category"] == "轴承故障"
        )["denied_finding_ids"]

    def test_affirmed_symptoms_still_classify(self):
        result = classify("监测到振动异常，伴随异响，轴承部位出现磨损。")
        assert result["category"] == "轴承故障"
        assert result["confidence"] == 1.0
        assert all(f["polarity"] == "confirmed" for f in result["findings"])

    def test_contrast_marker_resets_negation_scope(self):
        result = classify("无振动异常，但定子绝缘老化、绝缘电阻下降。")
        assert result["category"] == "电气故障"
        vib = next(f for f in result["findings"] if f["symptom"] == "振动异常")
        assert vib["polarity"] == "denied"
        insulation = [f for f in result["findings"] if f["symptom"] == "绝缘"]
        assert all(f["contributes"] for f in insulation)


class TestMultiSourceTraceability:
    def test_every_finding_traces_to_source_and_exact_sentence(self):
        result = analyze_sources([SCENARIO_SOURCE_A, SCENARIO_SOURCE_B])
        assert len(result["sources"]) == 2
        for finding in result["findings"]:
            assert finding["source_id"] in {"SRC-INIT", "SRC-LATE-VIB"}
            assert finding["source_name"]
            assert finding["sentence"]
            source_text = next(
                s["text"] for s in result["sources"] if s["source_id"] == finding["source_id"]
            )
            # 记录的原句必须是对应来源文本的真实子串（可回查）。
            assert finding["sentence"] in source_text
            assert finding["finding_id"]

    def test_contradictory_sources_aggregate_by_polarity(self):
        result = analyze_sources([SCENARIO_SOURCE_A, SCENARIO_SOURCE_B])
        assert result["category"] == "轴承故障"
        assert result["confidence"] == 1.0
        vib_findings = [f for f in result["findings"] if f["symptom"] == "振动异常"]
        assert len(vib_findings) == 2
        by_source = {f["source_id"]: f for f in vib_findings}
        assert by_source["SRC-INIT"]["polarity"] == "denied"
        assert by_source["SRC-INIT"]["contributes"] is False
        assert by_source["SRC-LATE-VIB"]["polarity"] == "confirmed"
        assert by_source["SRC-LATE-VIB"]["contributes"] is True
        # 指纹覆盖全部来源文本。
        assert len(result["evidence_hash"]) == 64


class TestReviewSigningChain:
    def _sign_r1(self, case):
        r1_id = case["review_rounds"][0]["review_id"]
        fids = [f["finding_id"] for f in case["snapshots"][0]["findings"]]
        result = ds.sign_review(
            r1_id, signer="李研判",
            opinion="已逐句核对全部症状判定，否认语义成立，采纳未知结论。",
            checked_findings=fids,
        )
        return r1_id, result

    def test_prediction_list_starts_unknown_and_review_signs_against_a(self):
        case = ds.ensure_scenario()
        pred = store.find("prediction", case["prediction_id"])
        assert pred["预测故障"] == "未知"
        assert pred["置信度值"] == "0.00"
        r1_id, signed = self._sign_r1(case)
        receipt = signed["receipt"]
        assert receipt["conclusion_category"] == "未知"
        assert receipt["adopted_source_ids"] == ["SRC-INIT"]
        assert receipt["immutable"] is True
        # 通用人工研判列表行与回执结论一致。
        review_row = store.find("review", r1_id)
        assert review_row["status"] == "已确认"
        assert review_row["receipt"]["receipt_no"] == receipt["receipt_no"]
        assert review_row["最终结论"].startswith("签字结论：未知")

    def test_late_contradictory_evidence_does_not_rewrite_signed_receipt(self):
        case = ds.ensure_scenario()
        r1_id, signed = self._sign_r1(case)
        receipt_before = signed["receipt"]
        hash_before = receipt_before["evidence_hash"]

        updated = ds.add_source(SCENARIO_CODE, dict(SCENARIO_SOURCE_B))
        assert updated["current"]["category"] == "轴承故障"
        # 预测列表随最新证据更新分类，并保留历史。
        pred = store.find("prediction", case["prediction_id"])
        assert pred["预测故障"] == "轴承故障"
        assert pred["置信度值"] == "1.00"
        assert len(pred["classification_history"]) == 2

        reloaded = ds.get_case(SCENARIO_CODE)
        r1_round = next(r for r in reloaded["review_rounds"] if r["round"] == 1)
        assert r1_round["status"] == "已确认"
        assert r1_round["receipt"]["receipt_no"] == receipt_before["receipt_no"]
        assert r1_round["receipt"]["evidence_hash"] == hash_before
        assert r1_round["receipt"]["adopted_source_ids"] == ["SRC-INIT"]
        # 原来源文本未被改动，原结论仍可在详情中查到。
        assert reloaded["sources"][0]["text"] == SCENARIO_SOURCE_A["text"]
        assert "签字结论：未知" in r1_round["receipt"]["conclusion"]
        assert any(e["type"] == "evidence_received" for e in reloaded["timeline"])

        # 重复签字被拒绝。
        with pytest.raises(DiagnosisError):
            ds.sign_review(
                r1_id, signer="x", opinion="y",
                checked_findings=[f["finding_id"] for f in r1_round["receipt"]["adopted_findings"]],
            )

    def test_recheck_on_new_evidence_then_sign_matches_prediction(self):
        case = ds.ensure_scenario()
        self._sign_r1(case)

        # 只有首轮来源 A、且已被 R1 回执采用时，没有新依据不允许复查。
        with pytest.raises(DiagnosisError):
            ds.request_recheck(SCENARIO_CODE, reason="无新依据的复查")

        ds.add_source(SCENARIO_CODE, dict(SCENARIO_SOURCE_B))

        recheck = ds.request_recheck(
            SCENARIO_CODE,
            reason="第二来源复测确认振动异常并伴异响，与首轮否认结论矛盾，按新证据复查。",
            requested_by="李研判",
        )
        r2_id = recheck["review"]["id"]
        assert recheck["review"]["研判编号"] == "REVI-VIB-20261207-002"
        assert recheck["review"]["status"] == "待确认"
        assert recheck["review"]["recheck_basis"]["new_source_ids"] == ["SRC-LATE-VIB"]

        case_after = ds.get_case(SCENARIO_CODE)
        snap2 = case_after["snapshots"][-1]
        assert snap2["source_ids"] == ["SRC-INIT", "SRC-LATE-VIB"]
        signed2 = ds.sign_review(
            r2_id, signer="李研判",
            opinion="逐句核对两份来源：A 的否认句与 B 的确认句均留痕；采纳带时间戳的复测证据，轴承故障成立。",
            checked_findings=[f["finding_id"] for f in snap2["findings"]],
        )
        rcp2 = signed2["receipt"]
        assert rcp2["conclusion_category"] == "轴承故障"
        assert rcp2["evidence_hash"] == snap2["evidence_hash"]
        assert rcp2["adopted_source_ids"] == ["SRC-INIT", "SRC-LATE-VIB"]

        # 预测列表当前分类 == 最新复查回执分类 == 引擎对全部来源的分类。
        pred = store.find("prediction", case_after["prediction_id"])
        engine_result = analyze_sources([SCENARIO_SOURCE_A, SCENARIO_SOURCE_B])
        assert pred["预测故障"] == rcp2["conclusion_category"] == engine_result["category"] == "轴承故障"
        assert pred["置信度值"] == f"{rcp2['conclusion_confidence']:.2f}"

        # 人工研判列表中两轮单据都可查，R1 原结论保持未知。
        r1_row = store.find("review", case_after["review_rounds"][0]["review_id"])
        r2_row = store.find("review", r2_id)
        assert r1_row["最终结论"].startswith("签字结论：未知")
        assert r2_row["最终结论"].startswith("签字结论：轴承故障")
        assert r2_row["receipt"]["receipt_no"] != r1_row["receipt"]["receipt_no"]

    def test_sign_requires_every_finding_checked(self):
        case = ds.ensure_scenario()
        r1_id = case["review_rounds"][0]["review_id"]
        with pytest.raises(DiagnosisError, match="未逐句核对"):
            ds.sign_review(
                r1_id, signer="李研判", opinion="尝试漏核",
                checked_findings=["F-not-exist"],
            )
        # 签字失败后仍为待确认。
        row = store.find("review", r1_id)
        assert row["status"] == "待确认"

    def test_duplicate_source_id_rejected(self):
        case = ds.ensure_scenario()
        with pytest.raises(DiagnosisError):
            ds.add_source(SCENARIO_CODE, dict(SCENARIO_SOURCE_A))
