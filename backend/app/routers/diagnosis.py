"""诊断证据链接口：否认感知试分析、案件证据、签字回执与复查。

这些接口与通用资源路由 ``/api/{module}`` 并存；本路由在路由汇总中先于
通用资源路由注册，避免 ``/api/diagnosis/...`` 被 ``/api/{module}/{entry_id}``
之类的动态规则抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.diagnosis.service import DiagnosisError, diagnosis_service

router = APIRouter(prefix="/api/diagnosis", tags=["诊断证据链"])


class SourceIn(BaseModel):
    source_id: str | None = None
    name: str | None = None
    text: str = Field(min_length=1)
    received_at: str | None = None


class AnalyzeIn(BaseModel):
    sources: list[SourceIn] = Field(min_length=1)


class CaseCreateIn(BaseModel):
    code: str | None = None
    title: str = "诊断事件"
    device_code: str | None = None
    device_name: str | None = None
    sources: list[SourceIn] = Field(min_length=1)


class SignIn(BaseModel):
    signer: str
    opinion: str
    checked_findings: list[str] = Field(default_factory=list)
    snapshot_id: str | None = None


class RecheckIn(BaseModel):
    reason: str
    requested_by: str = "值班工程师"


def _source_dicts(sources: list[SourceIn]) -> list[dict[str, Any]]:
    return [s.model_dump(exclude_none=True) for s in sources]


@router.post("/analyze")
def analyze(payload: AnalyzeIn) -> dict[str, Any]:
    """纯分析：多来源文本 -> 带逐句回查的症状判定与分类（不落库）。"""
    try:
        return diagnosis_service.analyze(_source_dicts(payload.sources))
    except DiagnosisError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/cases")
def list_cases() -> dict[str, Any]:
    items = diagnosis_service.list_cases()
    return {"items": items, "total": len(items)}


@router.get("/cases/{code}")
def get_case(code: str) -> dict[str, Any]:
    try:
        return diagnosis_service.get_case(code)
    except DiagnosisError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/cases")
def create_case(payload: CaseCreateIn) -> dict[str, Any]:
    try:
        case = diagnosis_service.create_case(
            code=payload.code,
            title=payload.title,
            device_code=payload.device_code or "",
            device_name=payload.device_name or "",
            sources=_source_dicts(payload.sources),
        )
    except DiagnosisError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": f"诊断事件 {case['code']} 已建立", "case": case}


@router.post("/cases/{code}/sources")
def add_source(code: str, payload: SourceIn) -> dict[str, Any]:
    """追加一个文本来源（后到证据的唯一入口；只追加、不改写）。"""
    try:
        case = diagnosis_service.add_source(code, payload.model_dump(exclude_none=True))
    except DiagnosisError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": "新来源已追加并重新聚合分类", "case": case}


@router.post("/reviews/{review_id}/sign")
def sign_review(review_id: int, payload: SignIn) -> dict[str, Any]:
    """人工研判签字：逐项核对症状判定后，回执绑定当次证据快照。"""
    try:
        return diagnosis_service.sign_review(
            review_id,
            signer=payload.signer,
            opinion=payload.opinion,
            checked_findings=payload.checked_findings or None,
            snapshot_id=payload.snapshot_id,
        )
    except DiagnosisError as exc:
        # 已签出/重复签字属于状态冲突，其余校验为 400。
        status = 409 if "已经签出" in str(exc) or "不能重复" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/cases/{code}/recheck")
def request_recheck(code: str, payload: RecheckIn) -> dict[str, Any]:
    """基于晚于上次签字的新来源发起合法复查，生成新一轮研判单。"""
    try:
        return diagnosis_service.request_recheck(
            code, payload.reason, requested_by=payload.requested_by
        )
    except DiagnosisError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/scenario/ensure")
def ensure_scenario() -> dict[str, Any]:
    case = diagnosis_service.ensure_scenario()
    return {"ok": True, "message": "演练事件与预测/研判挂接记录已就绪", "case": case}


@router.post("/scenario/reset")
def reset_scenario() -> dict[str, Any]:
    case = diagnosis_service.reset_scenario()
    return {"ok": True, "message": "演练场景已重置为单来源（明确否认振动异常）初始状态", "case": case}
