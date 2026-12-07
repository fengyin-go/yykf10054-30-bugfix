"""人工研判领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

关联了诊断证据事件（``event_id``）的研判单，其「研判确认」必须走
``app.diagnosis.service.DiagnosisService.sign_review`` 的证据绑定签字流程
（逐项核对症状判定、回执绑定当次证据快照）；通用动作入口直接拒绝，
避免出现「状态已确认但签字依据与证据不对应」的旁路。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.store import store


class ReviewService(BaseModuleService):
    MODULE = "review"
    ENTITY = "研判"
    OPERATION_TERM = "研判确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["研判编号", "原预测项", "研判意见", "最终结论", "负责人", "附注"]
    REQUIRED_FIELDS = ["研判编号", "原预测项", "研判意见"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"研判确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id: int, action: str):
        if action == "研判确认":
            entry = store.find(self.MODULE, entry_id)
            if entry is not None and entry.get("event_id"):
                return (
                    None,
                    "该研判已关联诊断证据链，请在「人工研判」页面打开「研判复核 / 签字回执」，"
                    "逐句核对症状判定后签字；签字回执将绑定当次证据快照，不能用通用确认旁路办理",
                )
        return super()._run_action(entry_id, action)
