"""诊断证据链领域服务：案件/来源/快照/签字回执/复查的状态流转。

不变量
------
- 来源（sources）只追加、不修改、不删除；每个来源都有稳定 source_id。
- 证据快照（snapshots）记录某次来源集合的指纹与全部症状判定，只增不改。
- 签字回执（receipt）冻结签字当次采用的快照与全部 finding，
  后到的矛盾证据只进入时间线和新快照，**不会改写已签回执及其来源**。
- 复查（recheck）必须引用晚于上次签字采用集合的新来源作为合法依据，
  并生成新一轮研判记录与新回执。
"""
from __future__ import annotations

from typing import Any

from app.diagnosis import engine
from app.diagnosis.repository import diagnosis_repository
from app.store import store


class DiagnosisError(ValueError):
    """业务校验失败，路由层转换为 400。"""


# ---- 演练场景的固定素材（与任务叙述一一对应） -----------------------------

SCENARIO_CODE = "EVT-VIB-20261207-001"
SCENARIO_DEVICE_CODE = "DEV-PUMP-01"
SCENARIO_DEVICE_NAME = "1号循环水泵电机"
SCENARIO_TITLE = "水泵电机：否认振动异常初诊与签字途中矛盾补报"
SCENARIO_PRED_NO = "PRED-VIB-20261207-001"
SCENARIO_REVIEW_NO_R1 = "REVI-VIB-20261207-001"

SCENARIO_SOURCE_A: dict[str, str] = {
    "source_id": "SRC-INIT",
    "name": "初诊诊断文本（设备巡检）",
    "received_at": "2026-12-07T09:05:00",
    # 明确否认振动异常，并连带否认同属轴承故障口径的其他症状。
    "text": (
        "设备巡检诊断记录：本次检查明确否认振动异常，振动幅值与频谱均在正常区间；"
        "未发现轴承磨损、异响或游隙超标，也没有温度骤升迹象。"
    ),
}

SCENARIO_SOURCE_B: dict[str, str] = {
    "source_id": "SRC-LATE-VIB",
    "name": "签字途中补报·振动复测",
    "received_at": "2026-12-07T10:40:00",
    # 与来源 A 相反的结论：确认振动异常与异响。
    "text": (
        "振动复测补报（第二来源）：现场复测确认振动异常，驱动端轴承振动幅值超标，"
        "复测发现异响，建议按轴承故障安排处置。"
    ),
}

# 本地重跑用的两段输入：纯否定 / 否定 + 未被否认的绝缘症状。
PURE_NEGATION_TEXT = (
    "本次诊断未见振动异常，振动幅值与频谱均在正常范围内，"
    "未发现轴承磨损、异响或游隙超标。"
)
NEGATION_WITH_INSULATION_TEXT = (
    "本次诊断未见振动异常，振动幅值在正常区间。"
    "另发现定子绝缘电阻下降，绝缘老化并伴随一次跳闸，存在短路风险。"
)


class DiagnosisService:
    # ---- 纯分析（不落库） -------------------------------------------------

    def analyze(self, sources: list[dict[str, Any]]) -> dict[str, Any]:
        if not sources:
            raise DiagnosisError("至少需要一个文本来源才能进行诊断分析")
        return engine.analyze_sources(sources)

    # ---- 案件查询 ---------------------------------------------------------

    def list_cases(self) -> list[dict[str, Any]]:
        summaries = []
        for case in diagnosis_repository.list_all():
            current = case.get("current", {})
            rounds = case.get("review_rounds", [])
            summaries.append({
                "code": case["code"],
                "title": case.get("title", ""),
                "device_code": case.get("device_code", ""),
                "device_name": case.get("device_name", ""),
                "updated_at": case.get("updated_at", ""),
                "category": current.get("category", engine.UNKNOWN_CATEGORY),
                "confidence": current.get("confidence", 0.0),
                "source_count": len(case.get("sources", [])),
                "round_count": len(rounds),
                "signed_count": sum(1 for r in rounds if r.get("status") == "已确认"),
            })
        return summaries

    def get_case(self, code: str) -> dict[str, Any]:
        return self.require_case(code)

    def require_case(self, code: str) -> dict[str, Any]:
        case = diagnosis_repository.get(code)
        if case is None:
            raise DiagnosisError(f"诊断事件 {code} 不存在")
        return case

    # ---- 案件创建 ---------------------------------------------------------

    def _build_snapshot(
        self, case: dict[str, Any], result: dict[str, Any], purpose: str
    ) -> dict[str, Any]:
        source_ids = [s["source_id"] for s in case["sources"]]
        snapshot_id = "SNAP-" + engine.fingerprint(
            {"case": case["code"], "source_ids": source_ids, "hash": result["evidence_hash"]}
        )[:10]
        return {
            "snapshot_id": snapshot_id,
            "version": len(case.get("snapshots", [])) + 1,
            "purpose": purpose,
            "source_ids": source_ids,
            "evidence_hash": result["evidence_hash"],
            "category": result["category"],
            "confidence": result["confidence"],
            "reason": result["reason"],
            "finding_ids": [f["finding_id"] for f in result["findings"]],
            # 快照内固化全部症状判定，签字回执可脱离当前案件状态独立复核。
            "findings": result["findings"],
            "created_at": engine.now_iso(),
        }

    @staticmethod
    def _timeline(case: dict[str, Any], event_type: str, detail: str, **extra: Any) -> None:
        event: dict[str, Any] = {"at": engine.now_iso(), "type": event_type, "detail": detail}
        event.update(extra)
        case.setdefault("timeline", []).append(event)

    def create_case(
        self,
        *,
        code: str | None = None,
        title: str = "诊断事件",
        device_code: str = "",
        device_name: str = "",
        sources: list[dict[str, Any]] | None = None,
        created_at: str | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        raw_sources = [
            engine._normalize_source(source, i) for i, source in enumerate(sources or [])
        ]
        if not raw_sources:
            raise DiagnosisError("至少需要一个文本来源")
        for i, source in enumerate(raw_sources, start=1):
            source["seq"] = i
            source.setdefault("received_at", created_at or engine.now_iso())
        result = engine.analyze_sources(raw_sources)
        case: dict[str, Any] = {
            "code": code or f"EVT-{engine.now_iso().replace('-', '').replace(':', '').replace('T', '')[:14]}-{engine.fingerprint(raw_sources)[:4]}",
            "title": title,
            "device_code": device_code,
            "device_name": device_name,
            "created_at": created_at or engine.now_iso(),
            "updated_at": created_at or engine.now_iso(),
            "sources": raw_sources,
            "current": result,
            "snapshots": [],
            "timeline": [],
            "review_rounds": [],
            "review_seq": 0,
            "prediction_id": None,
            "prediction_no": None,
        }
        snapshot = self._build_snapshot(case, result, "initial")
        case["snapshots"].append(snapshot)
        self._timeline(
            case, "case_created",
            f"案件建立，收录 {len(raw_sources)} 个文本来源，"
            f"初始分类「{result['category']}」（置信度 {result['confidence']:.2f}）",
            snapshot_id=snapshot["snapshot_id"],
        )
        for source in raw_sources:
            self._timeline(
                case, "evidence_received",
                f"收录来源「{source['name']}」（{source['source_id']}），"
                f"确认 {next(s['confirmed_count'] for s in result['sources'] if s['source_id'] == source['source_id'])} 项、"
                f"否认 {next(s['denied_count'] for s in result['sources'] if s['source_id'] == source['source_id'])} 项症状判定",
                source_id=source["source_id"],
            )
        if persist:
            diagnosis_repository.upsert(case)
        return case

    # ---- 追加来源（后到证据的唯一入口） -----------------------------------

    def add_source(self, code: str, source: dict[str, Any]) -> dict[str, Any]:
        case = self.require_case(code)
        normalized = engine._normalize_source(source, len(case["sources"]))
        if any(s["source_id"] == normalized["source_id"] for s in case["sources"]):
            raise DiagnosisError(
                f"来源编号 {normalized['source_id']} 已存在；证据来源只可追加，不可覆盖或改写"
            )
        normalized["seq"] = len(case["sources"]) + 1
        normalized.setdefault("received_at", engine.now_iso())
        case["sources"].append(normalized)

        result = engine.analyze_sources(case["sources"])
        case["current"] = result
        snapshot = self._build_snapshot(case, result, "evidence_update")
        case["snapshots"].append(snapshot)

        new_findings = [f for f in result["findings"] if f["source_id"] == normalized["source_id"]]
        confirmed = [f for f in new_findings if f["polarity"] == "confirmed"]
        denied = [f for f in new_findings if f["polarity"] == "denied"]
        self._timeline(
            case, "evidence_received",
            f"追加来源「{normalized['name']}」（{normalized['source_id']}）："
            f"新增确认症状 {len(confirmed)} 项"
            f"（{'、'.join('「' + f['symptom'] + '」' for f in confirmed) or '无'}），"
            f"否认症状 {len(denied)} 项；事件当前分类更新为「{result['category']}」"
            f"（置信度 {result['confidence']:.2f}）",
            source_id=normalized["source_id"],
            snapshot_id=snapshot["snapshot_id"],
            category=result["category"],
        )
        self._sync_prediction(case, snapshot)
        case["updated_at"] = engine.now_iso()
        diagnosis_repository.upsert(case)
        return case

    def _sync_prediction(self, case: dict[str, Any], snapshot: dict[str, Any]) -> None:
        """把事件最新分类同步到诊断预测列表行（保留历史，不删旧结论）。"""
        pred_id = case.get("prediction_id")
        row = store.find("prediction", pred_id) if pred_id else None
        if row is None and case.get("prediction_no"):
            row = next(
                (r for r in store.rows("prediction") if r.get("预测编号") == case["prediction_no"]),
                None,
            )
        if row is None:
            return
        result = case["current"]
        with store.edit("prediction"):
            rows = store.rows("prediction")
            target = next((r for r in rows if r["id"] == row["id"]), row)
            target["预测故障"] = result["category"]
            target["置信度值"] = f"{result['confidence']:.2f}"
            target["event_id"] = case["code"]
            target["diagnosis"] = {
                "category": result["category"],
                "confidence": result["confidence"],
                "basis": result["basis"],
                "reason": result["reason"],
                "evidence_hash": result["evidence_hash"],
                "snapshot_id": snapshot["snapshot_id"],
                "source_ids": snapshot["source_ids"],
                "analyzed_at": result["analyzed_at"],
            }
            history = target.setdefault("classification_history", [])
            history.append({
                "at": engine.now_iso(),
                "category": result["category"],
                "confidence": result["confidence"],
                "evidence_hash": result["evidence_hash"],
                "snapshot_id": snapshot["snapshot_id"],
                "source_ids": snapshot["source_ids"],
                "reason": result["reason"],
            })

    # ---- 签字（回执绑定当次证据快照） ------------------------------------

    def sign_review(
        self,
        review_id: int,
        *,
        signer: str,
        opinion: str,
        checked_findings: list[str] | None = None,
        snapshot_id: str | None = None,
    ) -> dict[str, Any]:
        signer = (signer or "").strip()
        opinion = (opinion or "").strip()
        if not signer:
            raise DiagnosisError("签字人不能为空")
        if not opinion:
            raise DiagnosisError("研判意见不能为空（需说明核对结论）")

        row = store.find("review", review_id)
        if row is None:
            raise DiagnosisError(f"研判记录 {review_id} 不存在或已归档")
        code = row.get("event_id")
        if not code:
            raise DiagnosisError("该研判未关联诊断证据事件，不能办理证据绑定签字")
        case = self.require_case(code)
        round_record = next(
            (r for r in case["review_rounds"] if r.get("review_id") == review_id), None
        )
        if round_record is None:
            raise DiagnosisError("案件证据链中没有该研判对应的复核轮次")
        if round_record.get("status") == "已确认" and round_record.get("receipt"):
            raise DiagnosisError("该研判已经签出，签字回执冻结，不能重复签字或改写")

        if snapshot_id:
            snapshot = next((s for s in case["snapshots"] if s["snapshot_id"] == snapshot_id), None)
            if snapshot is None:
                raise DiagnosisError(f"证据快照 {snapshot_id} 不存在")
        else:
            snapshot = case["snapshots"][-1]

        adopted_sources = [
            s for sid in snapshot["source_ids"] for s in case["sources"] if s["source_id"] == sid
        ]
        if len(adopted_sources) != len(snapshot["source_ids"]):
            raise DiagnosisError("快照引用的来源缺失，证据链不完整")
        result = engine.analyze_sources(adopted_sources)
        if result["evidence_hash"] != snapshot["evidence_hash"]:
            raise DiagnosisError("快照证据指纹校验失败，拒绝签字")

        all_finding_ids = [f["finding_id"] for f in result["findings"]]
        checked = list(dict.fromkeys(checked_findings or all_finding_ids))
        unchecked = [fid for fid in all_finding_ids if fid not in checked]
        if unchecked:
            raise DiagnosisError(
                f"还有 {len(unchecked)} 项症状判定未逐句核对（{ '、'.join(unchecked[:5]) }），"
                "请在症状判定清单中逐项确认后再签字"
            )

        signed_at = engine.now_iso()
        conclusion = (
            f"签字结论：{result['category']}（置信度 {result['confidence']:.2f}）。{result['reason']}"
        )
        receipt_no = "RCP-" + engine.fingerprint(
            {"code": code, "review_id": review_id, "snapshot": snapshot["snapshot_id"], "signed_at": signed_at}
        )[:12].upper()
        receipt: dict[str, Any] = {
            "receipt_no": receipt_no,
            "review_id": review_id,
            "review_no": row.get("研判编号", ""),
            "round": round_record["round"],
            "event_code": code,
            "signer": signer,
            "opinion": opinion,
            "snapshot_id": snapshot["snapshot_id"],
            "evidence_hash": snapshot["evidence_hash"],
            "conclusion_category": result["category"],
            "conclusion_confidence": result["confidence"],
            "conclusion": conclusion,
            "adopted_source_ids": snapshot["source_ids"],
            "adopted_sources": [
                {
                    "source_id": s["source_id"],
                    "name": s["name"],
                    "text": s["text"],
                    **({"received_at": s["received_at"]} if s.get("received_at") else {}),
                }
                for s in adopted_sources
            ],
            "adopted_findings": result["findings"],
            "checked_findings": checked,
            "signed_at": signed_at,
            "immutable": True,
        }

        round_record.update({
            "status": "已确认",
            "signer": signer,
            "opinion": opinion,
            "signed_at": signed_at,
            "snapshot_id": snapshot["snapshot_id"],
            "receipt": receipt,
        })
        self._timeline(
            case, "review_signed",
            f"{signer} 完成第 {round_record['round']} 轮研判签字，回执 {receipt_no}；"
            f"当次采用快照 {snapshot['snapshot_id']}（来源 {'、'.join(snapshot['source_ids'])}），"
            f"结论「{result['category']}」",
            receipt_no=receipt_no,
            evidence_hash=snapshot["evidence_hash"],
            snapshot_id=snapshot["snapshot_id"],
        )
        case["updated_at"] = signed_at
        diagnosis_repository.upsert(case)

        # 同步通用「人工研判」列表行：列表展示的最终结论与回执严格对应。
        with store.edit("review"):
            rows = store.rows("review")
            target = next((r for r in rows if r["id"] == review_id), row)
            target["status"] = "已确认"
            target["pending"] = False
            target["abnormal"] = False
            target["负责人"] = signer
            target["研判意见"] = opinion
            target["最终结论"] = conclusion
            target["receipt"] = receipt
            target["snapshot_id"] = snapshot["snapshot_id"]
            target["signed_at"] = signed_at
            updated_review = dict(target)

        return {
            "ok": True,
            "message": f"研判已签字，回执 {receipt_no} 已与当次证据快照绑定",
            "review": updated_review,
            "receipt": receipt,
            "case": case,
        }

    # ---- 复查（基于后到的合法新证据） ------------------------------------

    def request_recheck(
        self, code: str, reason: str, requested_by: str = "值班工程师"
    ) -> dict[str, Any]:
        reason = (reason or "").strip()
        if not reason:
            raise DiagnosisError("发起复查必须写明合法依据（新增证据或具体复核理由）")
        case = self.require_case(code)
        signed_rounds = [r for r in case.get("review_rounds", []) if r.get("status") == "已确认"]
        if not signed_rounds:
            raise DiagnosisError("该事件还没有已签出的研判，无需走复查；请先完成首轮研判签字")
        last_signed = signed_rounds[-1]
        adopted_ids = set(last_signed["receipt"]["adopted_source_ids"])
        new_sources = [s for s in case["sources"] if s["source_id"] not in adopted_ids]
        if not new_sources:
            raise DiagnosisError(
                "没有晚于上次签字采用集合的新来源；复查必须以新的合法依据办理"
                "（例如后到的矛盾检测来源），或走纠错记录流程"
            )

        seq = int(case.get("review_seq", len(case["review_rounds"]))) + 1
        parts = code.split("-")
        review_no = f"REVI-{parts[1]}-{parts[2]}-{seq:03d}" if len(parts) >= 3 else f"REVI-{code}-{seq:03d}"
        basis = {
            "reason": reason,
            "new_source_ids": [s["source_id"] for s in new_sources],
            "based_on_receipt": last_signed["receipt"]["receipt_no"],
        }

        with store.edit("review"):
            rows = store.rows("review")
            new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            review_row = {
                "id": new_id,
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "研判编号": review_no,
                "原预测项": case.get("prediction_no") or "",
                "研判意见": f"复查申请：{reason}",
                "最终结论": "",
                "负责人": requested_by or "值班工程师",
                "附注": (
                    f"事件 {code} 第 {seq} 轮复查；合法依据为新增来源 "
                    f"{'、'.join(s['source_id'] for s in new_sources)}"
                ),
                "event_id": code,
                "round": seq,
                "recheck_basis": basis,
            }
            rows.append(review_row)
            created_review = dict(review_row)

        round_record = {
            "review_id": new_id,
            "review_no": review_no,
            "round": seq,
            "status": "待确认",
            "signer": None,
            "opinion": None,
            "receipt": None,
            "snapshot_id": None,
            "basis": basis,
            "created_at": engine.now_iso(),
        }
        case["review_rounds"].append(round_record)
        case["review_seq"] = seq
        self._timeline(
            case, "recheck_requested",
            f"基于新增来源 {'、'.join(s['source_id'] for s in new_sources)} 发起第 {seq} 轮复查"
            f"（研判单 {review_no}）：{reason}",
            review_id=new_id,
            review_no=review_no,
            basis=basis,
        )
        case["updated_at"] = engine.now_iso()
        diagnosis_repository.upsert(case)
        return {
            "ok": True,
            "message": f"复查单 {review_no} 已按合法依据建立，待逐句核对并签字",
            "review": created_review,
            "case": case,
        }

    # ---- 演练场景引导与重置 ----------------------------------------------

    def _bootstrap_scenario(self) -> dict[str, Any]:
        case = self.create_case(
            code=SCENARIO_CODE,
            title=SCENARIO_TITLE,
            device_code=SCENARIO_DEVICE_CODE,
            device_name=SCENARIO_DEVICE_NAME,
            sources=[dict(SCENARIO_SOURCE_A)],
            created_at="2026-12-07T09:05:00",
        )

        # 诊断预测列表行（修正后的分类：纯否认 → 未知）。
        with store.edit("prediction"):
            rows = store.rows("prediction")
            pred_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            current = case["current"]
            pred_row = {
                "id": pred_id,
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "预测编号": SCENARIO_PRED_NO,
                "设备编号": SCENARIO_DEVICE_CODE,
                "预测故障": current["category"],
                "置信度值": f"{current['confidence']:.2f}",
                "负责人": "否认感知诊断引擎 v2",
                "附注": "初判文本明确否认振动异常；全部症状判定与原句可在「症状依据」中逐句回查。",
                "event_id": SCENARIO_CODE,
                "diagnosis": {
                    "category": current["category"],
                    "confidence": current["confidence"],
                    "basis": current["basis"],
                    "reason": current["reason"],
                    "evidence_hash": current["evidence_hash"],
                    "snapshot_id": case["snapshots"][0]["snapshot_id"],
                    "source_ids": [SCENARIO_SOURCE_A["source_id"]],
                    "analyzed_at": current["analyzed_at"],
                },
                "classification_history": [{
                    "at": "2026-12-07T09:10:00",
                    "category": current["category"],
                    "confidence": current["confidence"],
                    "evidence_hash": current["evidence_hash"],
                    "snapshot_id": case["snapshots"][0]["snapshot_id"],
                    "source_ids": [SCENARIO_SOURCE_A["source_id"]],
                    "reason": current["reason"],
                }],
            }
            rows.append(pred_row)

        # 人工研判首轮单（待签字）。
        with store.edit("review"):
            rows = store.rows("review")
            review_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            review_row = {
                "id": review_id,
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "研判编号": SCENARIO_REVIEW_NO_R1,
                "原预测项": SCENARIO_PRED_NO,
                "研判意见": "初诊文本明确否认振动异常等症状，模型分类为未知；请逐句核对症状判定后签字。",
                "最终结论": "",
                "负责人": "李研判",
                "附注": "同一事件后续可能补报相反来源；签字回执将冻结当次证据。",
                "event_id": SCENARIO_CODE,
                "round": 1,
            }
            rows.append(review_row)

        case["prediction_id"] = pred_id
        case["prediction_no"] = SCENARIO_PRED_NO
        case["review_seq"] = 1
        case["review_rounds"] = [{
            "review_id": review_id,
            "review_no": SCENARIO_REVIEW_NO_R1,
            "round": 1,
            "status": "待确认",
            "signer": None,
            "opinion": None,
            "receipt": None,
            "snapshot_id": None,
            "basis": None,
            "created_at": "2026-12-07T09:20:00",
        }]
        self._timeline(case, "prediction_generated",
                       f"诊断预测 {SCENARIO_PRED_NO} 生成：分类「未知」，置信度 0.00",
                       prediction_no=SCENARIO_PRED_NO)
        self._timeline(case, "review_opened",
                       f"人工研判 {SCENARIO_REVIEW_NO_R1} 已建立，等待逐句核对与签字",
                       review_no=SCENARIO_REVIEW_NO_R1, review_id=review_id)
        diagnosis_repository.upsert(case)
        return case

    def _reconcile_links(self, case: dict[str, Any]) -> dict[str, Any]:
        """幂等引导：案件已存在时确保预测/首轮研判列表行仍然挂接。"""
        changed = False
        pred = store.find("prediction", case.get("prediction_id") or -1) if case.get("prediction_id") else None
        if pred is None and case.get("prediction_no"):
            pred = next((r for r in store.rows("prediction")
                         if r.get("预测编号") == case["prediction_no"]), None)
        if pred is None:
            case = self._bootstrap_scenario()
            return case
        round1 = next((r for r in case.get("review_rounds", []) if r.get("round") == 1), None)
        if round1 is not None and store.find("review", round1["review_id"]) is None:
            case = self._bootstrap_scenario()
            return case
        return case

    def ensure_scenario(self) -> dict[str, Any]:
        case = diagnosis_repository.get(SCENARIO_CODE)
        if case is None:
            return self._bootstrap_scenario()
        return self._reconcile_links(case)

    def reset_scenario(self) -> dict[str, Any]:
        """清空演练事件及其列表挂接行，再重新播种（仅用于本地复验）。"""
        diagnosis_repository.delete(SCENARIO_CODE)
        for module, business_field, business_no in (
            ("prediction", "预测编号", SCENARIO_PRED_NO),
            ("review", "研判编号", SCENARIO_REVIEW_NO_R1),
        ):
            with store.edit(module):
                rows = store.rows(module)
                kept = [
                    r for r in rows
                    if r.get("event_id") != SCENARIO_CODE and r.get(business_field) != business_no
                ]
                rows[:] = kept
        return self.ensure_scenario()


diagnosis_service = DiagnosisService()
