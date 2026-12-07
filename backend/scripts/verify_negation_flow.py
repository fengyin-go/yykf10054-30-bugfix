#!/usr/bin/env python3
"""端到端复验脚本：否定语义修复 + 多来源证据链 + 签字回执 + 复查。

执行顺序（对应任务要求）：
1. 直接用本地引擎重跑「纯否定输入」与「否定 + 未被否认的绝缘症状」；
2. 通过 HTTP 接口对同样输入再跑一次（验证线上服务分类）；
3. 重置演练场景（单一来源 A：明确否认振动异常），核对预测列表为「未知」；
4. 工程师逐句核对并签首轮研判 R1，回执绑定快照 v1（仅来源 A）；
5. 模拟第二来源 B（签字途中补报的振动异常相反结论）进入研判；
6. 对比预测列表 / 两轮签字结果 / 案件证据，核对分类与签字依据；
7. 以新证据为合法依据发起复查 R2 并签字，核对三处分类一致；
8. 输出 Markdown 报告并以断言结果决定退出码。

用法（在 backend 目录）：
    .venv/bin/python scripts/verify_negation_flow.py
    .venv/bin/python scripts/verify_negation_flow.py --base http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.diagnosis.engine import analyze_sources  # noqa: E402
from app.diagnosis.service import (  # noqa: E402
    NEGATION_WITH_INSULATION_TEXT,
    PURE_NEGATION_TEXT,
    SCENARIO_CODE,
    SCENARIO_SOURCE_A,
    SCENARIO_SOURCE_B,
    SCENARIO_PRED_NO,
    SCENARIO_REVIEW_NO_R1,
)

REPORT_PATH = Path(__file__).resolve().parents[2] / "verification-report.md"

checks: list[tuple[str, bool, str]] = []
report_lines: list[str] = []


def record(name: str, ok: bool, detail: str = "") -> bool:
    checks.append((name, ok, detail))
    mark = "PASS" if ok else "FAIL"
    line = f"[{mark}] {name}" + (f" — {detail}" if detail else "")
    print(line)
    report_lines.append(f"- **{mark}** {name}" + (f"：{detail}" if detail else ""))
    return ok


def section(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)
    report_lines.append(f"\n## {title}\n")


def http_request(base: str, method: str, path: str, body: dict | None = None):
    url = f"{base}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {method} {path}: {detail}") from exc


def wait_health(base: str, attempts: int = 30) -> None:
    for i in range(attempts):
        try:
            health = http_request(base, "GET", "/api/health")
            if health.get("ok"):
                print(f"后端健康检查通过：{health}")
                return
        except Exception as exc:  # noqa: BLE001
            if i == 0:
                print(f"等待后端启动…（{exc}）")
            time.sleep(1)
    raise RuntimeError(f"后端 {base} 健康检查超时")


def print_findings(result: dict, indent: str = "  ") -> None:
    for f in result["findings"]:
        polarity = "确认(计入贡献)" if f["polarity"] == "confirmed" else "否认(排除贡献)"
        cue = f"，否定词={f['negation_cue']}" if f["negation_cue"] else ""
        print(f"{indent}- [{polarity}] {f['symptom']} → {f['category']} "
              f"| 来源 {f['source_id']}「{f['source_name']}」第{f['sentence_index']}句{cue}")
        print(f"{indent}  原句：{f['sentence']}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    base = args.base.rstrip("/")

    report_lines.append("# 否认语义修复与证据链复验报告")
    report_lines.append(f"\n- 复验时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    report_lines.append(f"- 后端地址：{base}")
    report_lines.append("- 场景事件：`%s`" % SCENARIO_CODE)

    # ------------------------------------------------------------------
    section("步骤 1：本地引擎重跑 —— 纯否定输入（期望：未知，原因可查）")
    neg = analyze_sources([{"source_id": "LOCAL-NEG", "name": "本地纯否定输入",
                            "text": PURE_NEGATION_TEXT}])
    print(f"输入：{PURE_NEGATION_TEXT}")
    print(f"结果：category={neg['category']} confidence={neg['confidence']} basis={neg['basis']}")
    print_findings(neg)
    print(f"原因：{neg['reason']}")
    report_lines.append(f"\n**纯否定输入**：`{PURE_NEGATION_TEXT}`\n")
    report_lines.append(f"结果：`{neg['category']}`，置信度 `{neg['confidence']}`，basis=`{neg['basis']}`\n")
    report_lines.append(f"原因：{neg['reason']}\n")
    record("纯否定输入分类为未知", neg["category"] == "未知" and neg["confidence"] == 0.0,
           f"category={neg['category']}, confidence={neg['confidence']}")
    record("纯否定的振动症状带否认标记且不计贡献",
           any(f["symptom"] == "振动异常" and f["polarity"] == "denied"
               and not f["contributes"] for f in neg["findings"]))
    record("未知原因包含可回查的原句与来源",
           "未知" in neg["reason"] and all(f["sentence"] for f in neg["findings"]))

    # ------------------------------------------------------------------
    section("步骤 2：本地引擎重跑 —— 否定 + 未被否认的绝缘症状（期望：电气故障）")
    mixed = analyze_sources([{"source_id": "LOCAL-MIX", "name": "否定加绝缘输入",
                              "text": NEGATION_WITH_INSULATION_TEXT}])
    print(f"输入：{NEGATION_WITH_INSULATION_TEXT}")
    print(f"结果：category={mixed['category']} confidence={mixed['confidence']}")
    print_findings(mixed)
    print(f"原因：{mixed['reason']}")
    report_lines.append(f"\n**否定+绝缘输入**：`{NEGATION_WITH_INSULATION_TEXT}`\n")
    report_lines.append(f"结果：`{mixed['category']}`，置信度 `{mixed['confidence']}`\n")
    record("否定加绝缘仍判为电气故障", mixed["category"] == "电气故障",
           f"category={mixed['category']}")
    record("绝缘症状为确认且计入贡献",
           any(f["symptom"] == "绝缘" and f["polarity"] == "confirmed"
               and f["contributes"] for f in mixed["findings"]))
    record("被否认的振动异常未进入电气/任何贡献项",
           all(not f["contributes"] for f in mixed["findings"] if f["polarity"] == "denied")
           and mixed["confirmed_count"] == 4)

    # ------------------------------------------------------------------
    section("步骤 3：HTTP 接口复核同样两段输入")
    wait_health(base)
    api_neg = http_request(base, "POST", "/api/diagnosis/analyze",
                           {"sources": [{"source_id": "API-NEG", "name": "接口纯否定",
                                         "text": PURE_NEGATION_TEXT}]})
    api_mix = http_request(base, "POST", "/api/diagnosis/analyze",
                           {"sources": [{"source_id": "API-MIX", "name": "接口否定加绝缘",
                                         "text": NEGATION_WITH_INSULATION_TEXT}]})
    record("接口纯否定 -> 未知", api_neg["category"] == "未知", api_neg["category"])
    record("接口否定+绝缘 -> 电气故障", api_mix["category"] == "电气故障", api_mix["category"])
    record("接口每条症状都带原句与来源",
           all(f["sentence"] and f["source_id"] and f["source_name"]
               for f in api_neg["findings"] + api_mix["findings"]))

    # ------------------------------------------------------------------
    section("步骤 4：重置演练场景并核对诊断预测列表初始状态")
    reset = http_request(base, "POST", "/api/diagnosis/scenario/reset")
    case = reset["case"]
    print(f"场景已重置：{case['code']}，来源 {[s['source_id'] for s in case['sources']]}，"
          f"当前分类 {case['current']['category']}")
    report_lines.append("\n## 场景时间线与核对\n")
    record("重置后仅含来源 A（明确否认振动异常）",
           [s["source_id"] for s in case["sources"]] == ["SRC-INIT"])
    record("重置后初始分类为未知", case["current"]["category"] == "未知")

    pred_page = http_request(base, "GET", "/api/prediction?size=200")
    review_page = http_request(base, "GET", "/api/review?size=200")
    pred_row = next((r for r in pred_page["items"] if r.get("预测编号") == SCENARIO_PRED_NO), None)
    r1_row = next((r for r in review_page["items"] if r.get("研判编号") == SCENARIO_REVIEW_NO_R1), None)
    record("预测列表存在演练预测单", pred_row is not None)
    record("预测列表初始显示「未知 / 0.00」（修复前误显轴承故障/1）",
           pred_row is not None and pred_row["预测故障"] == "未知" and pred_row["置信度值"] == "0.00",
           f"预测故障={pred_row['预测故障'] if pred_row else None}, 置信度={pred_row['置信度值'] if pred_row else None}")
    record("人工研判列表存在首轮研判单且为待确认",
           r1_row is not None and r1_row["status"] == "待确认",
           r1_row["status"] if r1_row else "missing")

    # ------------------------------------------------------------------
    section("步骤 5：工程师逐句核对并签署首轮研判 R1（回执绑定快照 v1）")
    snap_v1 = case["snapshots"][0]
    print(f"快照 v1：{snap_v1['snapshot_id']} 分类={snap_v1['category']} "
          f"指纹={snap_v1['evidence_hash'][:16]}… 症状数={len(snap_v1['findings'])}")
    sign1 = http_request(
        base, "POST", f"/api/diagnosis/reviews/{r1_row['id']}/sign",
        {
            "signer": "李研判",
            "opinion": "已逐句核对全部 5 项症状判定：振动异常、磨损、异响、游隙、温度骤升均被否定词管辖，"
                       "否认语义成立，无确认症状，采纳「未知」结论。",
            "checked_findings": [f["finding_id"] for f in snap_v1["findings"]],
            "snapshot_id": snap_v1["snapshot_id"],
        },
    )
    rcp1 = sign1["receipt"]
    print(f"R1 回执：{rcp1['receipt_no']} 结论={rcp1['conclusion_category']} "
          f"指纹={rcp1['evidence_hash'][:16]}… 采用来源={rcp1['adopted_source_ids']}")
    report_lines.append(f"\n- R1 回执号 `{rcp1['receipt_no']}`，结论 `{rcp1['conclusion_category']}`，"
                        f"快照 `{rcp1['snapshot_id']}`，指纹 `{rcp1['evidence_hash'][:16]}…`")
    record("R1 签字回执结论为未知", rcp1["conclusion_category"] == "未知")
    record("R1 回执只采用来源 A", rcp1["adopted_source_ids"] == ["SRC-INIT"])
    record("R1 回执指纹与快照 v1 一致", rcp1["evidence_hash"] == snap_v1["evidence_hash"])
    record("R1 回执固化了全部 adopted_findings（可独立复核原句）",
           len(rcp1["adopted_findings"]) == len(snap_v1["findings"]) == 5
           and all(f["sentence"] in SCENARIO_SOURCE_A["text"] for f in rcp1["adopted_findings"]))

    review_page = http_request(base, "GET", "/api/review?size=200")
    r1_after = next(r for r in review_page["items"] if r["id"] == r1_row["id"])
    record("人工研判列表 R1 状态已确认且最终结论与回执对应",
           r1_after["status"] == "已确认" and r1_after["receipt"]["receipt_no"] == rcp1["receipt_no"]
           and r1_after["最终结论"].startswith("签字结论：未知"))

    # ------------------------------------------------------------------
    section("步骤 6：模拟第二来源 B（签字途中补报的振动异常相反结论）进入研判")
    add_b = http_request(base, "POST", f"/api/diagnosis/cases/{SCENARIO_CODE}/sources",
                         {"source_id": SCENARIO_SOURCE_B["source_id"],
                          "name": SCENARIO_SOURCE_B["name"],
                          "received_at": SCENARIO_SOURCE_B["received_at"],
                          "text": SCENARIO_SOURCE_B["text"]})
    case_b = add_b["case"]
    snap_v2 = case_b["snapshots"][-1]
    print(f"追加 B 后事件分类：{case_b['current']['category']} "
          f"conf={case_b['current']['confidence']}；新快照 {snap_v2['snapshot_id']}")
    print_findings(case_b["current"])
    pred_page = http_request(base, "GET", "/api/prediction?size=200")
    pred_b = next(r for r in pred_page["items"] if r.get("预测编号") == SCENARIO_PRED_NO)
    review_page = http_request(base, "GET", "/api/review?size=200")
    r1_later = next(r for r in review_page["items"] if r["id"] == r1_row["id"])
    case_now = http_request(base, "GET", f"/api/diagnosis/cases/{SCENARIO_CODE}")
    r1_round = next(r for r in case_now["review_rounds"] if r["round"] == 1)

    record("补报后引擎聚合分类翻转为轴承故障",
           case_b["current"]["category"] == "轴承故障" and case_b["current"]["confidence"] == 1.0)
    record("预测列表同步显示最新分类轴承故障/1.00",
           pred_b["预测故障"] == "轴承故障" and pred_b["置信度值"] == "1.00",
           f"{pred_b['预测故障']}/{pred_b['置信度值']}")
    record("R1 已签回执未被后到证据改写（回执号/指纹/来源不变）",
           r1_round["receipt"]["receipt_no"] == rcp1["receipt_no"]
           and r1_round["receipt"]["evidence_hash"] == rcp1["evidence_hash"]
           and r1_round["receipt"]["adopted_source_ids"] == ["SRC-INIT"])
    record("人工研判列表 R1 原结论仍为未知且回执仍在",
           r1_later["最终结论"].startswith("签字结论：未知")
           and r1_later["receipt"]["evidence_hash"] == rcp1["evidence_hash"])
    record("来源 A 原文未被修改（只追加）",
           case_now["sources"][0]["text"] == SCENARIO_SOURCE_A["text"])
    record("详情时间线可查原签字与随后证据",
           [e["type"] for e in case_now["timeline"]].count("review_signed") == 1
           and any(e["type"] == "evidence_received" and e.get("source_id") == "SRC-LATE-VIB"
                   for e in case_now["timeline"]))

    # ------------------------------------------------------------------
    section("步骤 7：从合法依据办理复查 R2 并签字，三方核对")
    recheck = http_request(base, "POST", f"/api/diagnosis/cases/{SCENARIO_CODE}/recheck",
                           {"reason": "第二来源 SRC-LATE-VIB 复测确认振动异常与异响，"
                                      "与首轮 SRC-INIT 的明确否认结论矛盾，依据该新来源发起复查。",
                            "requested_by": "李研判"})
    r2 = recheck["review"]
    print(f"复查单已建立：{r2['研判编号']} id={r2['id']} 依据={r2['recheck_basis']['new_source_ids']}")
    record("复查单引用后到新来源作为合法依据",
           r2["recheck_basis"]["new_source_ids"] == ["SRC-LATE-VIB"]
           and r2["recheck_basis"]["based_on_receipt"] == rcp1["receipt_no"])

    case_rc = http_request(base, "GET", f"/api/diagnosis/cases/{SCENARIO_CODE}")
    snap_v2 = case_rc["snapshots"][-1]
    sign2 = http_request(base, "POST", f"/api/diagnosis/reviews/{r2['id']}/sign",
                          {"signer": "李研判",
                           "opinion": "逐句核对两份来源：A 句「明确否认振动异常」为否认证据不计贡献；"
                                      "B 句「现场复测确认振动异常…复测发现异响」为确认症状，"
                                      "按带时间戳的新证据复查，轴承故障成立。",
                           "checked_findings": [f["finding_id"] for f in snap_v2["findings"]],
                           "snapshot_id": snap_v2["snapshot_id"]})
    rcp2 = sign2["receipt"]
    print(f"R2 回执：{rcp2['receipt_no']} 结论={rcp2['conclusion_category']} "
          f"指纹={rcp2['evidence_hash'][:16]}… 采用来源={rcp2['adopted_source_ids']}")

    pred_final = http_request(base, "GET", "/api/prediction?size=200")
    pred_f = next(r for r in pred_final["items"] if r.get("预测编号") == SCENARIO_PRED_NO)
    review_final = http_request(base, "GET", "/api/review?size=200")
    r1_f = next(r for r in review_final["items"] if r["id"] == r1_row["id"])
    r2_f = next(r for r in review_final["items"] if r["id"] == r2["id"])
    case_f = http_request(base, "GET", f"/api/diagnosis/cases/{SCENARIO_CODE}")
    engine_ab = analyze_sources([SCENARIO_SOURCE_A, SCENARIO_SOURCE_B])

    table_rows = [
        ("初始纯否定分类", "未知 / 0.00", f"R1 回执：{rcp1['conclusion_category']}",
         f"快照v1：{snap_v1['category']}",
         pred_row["预测故障"] == "未知" and rcp1["conclusion_category"] == "未知"),
        ("R1 签字采用来源", "—", str(rcp1["adopted_source_ids"]),
         str(snap_v1["source_ids"]), rcp1["adopted_source_ids"] == snap_v1["source_ids"]),
        ("补报后最新分类", f"预测列表：{pred_f['预测故障']} / {pred_f['置信度值']}",
         f"R2 回执：{rcp2['conclusion_category']}",
         f"案件当前：{case_f['current']['category']} / {case_f['current']['confidence']}",
         pred_f["预测故障"] == rcp2["conclusion_category"] == case_f["current"]["category"] == "轴承故障"),
        ("R2 签字指纹对应", "—", rcp2["evidence_hash"][:20] + "…",
         snap_v2["evidence_hash"][:20] + "…", rcp2["evidence_hash"] == snap_v2["evidence_hash"]),
        ("R1 原结论可查且未被改", r1_f["最终结论"][:18] + "…",
         r1_f["receipt"]["receipt_no"], "时间线含签字+随后证据",
         r1_f["最终结论"].startswith("签字结论：未知")
         and r1_f["receipt"]["evidence_hash"] == rcp1["evidence_hash"]),
        ("引擎 A+B 独立复算", "—", f"R2：{rcp2['conclusion_category']}",
         f"engine：{engine_ab['category']}", rcp2["conclusion_category"] == engine_ab["category"]),
    ]
    section("步骤 8：预测列表 × 签字结果 × 案件证据 核对表")
    print(f"{'核对项':<22}{'预测列表':<26}{'签字结果':<24}{'案件/引擎证据':<28}一致")
    report_lines.append("\n| 核对项 | 预测列表 | 签字结果 | 案件/引擎证据 | 一致 |")
    report_lines.append("| --- | --- | --- | --- | --- |")
    all_table_ok = True
    for name, pred_col, sign_col, case_col, ok in table_rows:
        all_table_ok &= ok
        print(f"{name:<22}{pred_col:<26}{sign_col:<24}{case_col:<28}{'✓' if ok else '✗'}")
        report_lines.append(
            f"| {name} | {pred_col} | {sign_col} | {case_col} | {'✅' if ok else '❌'} |"
        )
    record("三方分类与签字依据全部对得上", all_table_ok)
    record("复查后两轮研判单均在人工研判列表可查",
           r1_f["status"] == "已确认" and r2_f["status"] == "已确认"
           and r1_f["研判编号"] == SCENARIO_REVIEW_NO_R1
           and r2_f["研判编号"] == "REVI-VIB-20261207-002")
    record("R2 回执采用 A+B 且含矛盾双方原句",
           rcp2["adopted_source_ids"] == ["SRC-INIT", "SRC-LATE-VIB"]
           and any(f["source_id"] == "SRC-INIT" and f["polarity"] == "denied"
                   for f in rcp2["adopted_findings"])
           and any(f["source_id"] == "SRC-LATE-VIB" and f["polarity"] == "confirmed"
                   for f in rcp2["adopted_findings"]))

    # ------------------------------------------------------------------
    failed = [c for c in checks if not c[1]]
    report_lines.append("\n## 断言汇总\n")
    for name, ok, detail in checks:
        report_lines.append(f"- {'✅ PASS' if ok else '❌ FAIL'} {name}" + (f" — {detail}" if detail else ""))
    report_lines.append(f"\n**合计 {len(checks)} 项，通过 {len(checks) - len(failed)} 项，失败 {len(failed)} 项。**")
    REPORT_PATH.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    print("\n" + "=" * 78)
    print(f"复验完成：{len(checks) - len(failed)}/{len(checks)} 项通过；报告已写入 {REPORT_PATH}")
    print("=" * 78)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
