"""故障分类模型（否认感知版）。

历史入口 ``classify(text)`` 保持原有返回形状（``category`` / ``confidence``），
但底层已切换到 ``app.diagnosis.engine``：

- 否定词管辖范围内的症状判为 denied，只作证据留痕，**不参与计分**；
- 明确否认振动异常的文本不再被误判为「轴承故障 / 置信度 1」；
- 全部症状被否认或未命中症状词时返回 ``未知``（confidence=0.0），
  并附带 ``reason`` 与逐条 ``findings``，原因可查、句子可回查。

新代码请直接使用 ``app.diagnosis.analyze_sources`` 以获得多来源证据链。
"""
from __future__ import annotations

from typing import Any

from app.diagnosis.engine import analyze_text, should_review  # noqa: F401


def classify(text: str) -> dict[str, Any]:
    result = analyze_text(text)
    return {
        "category": result["category"],
        "confidence": result["confidence"],
        "basis": result["basis"],
        "reason": result["reason"],
        "findings": result["findings"],
        "breakdown": result["breakdown"],
        "evidence_hash": result["evidence_hash"],
    }
