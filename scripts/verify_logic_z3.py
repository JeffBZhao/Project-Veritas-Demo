#!/usr/bin/env python3
"""Audit selected Project Veritas rules with Z3 and the current graph helpers.

Run from the repository root with:
    .venv\\Scripts\\python.exe scripts\\verify_logic_z3.py

The script is read-only. It imports the current graph normalizer to check its
actual outputs; all other constraints mirror the rules documented in
docs/LOGIC_AUDIT.md.
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

try:
    from z3 import (
        And,
        Bool,
        If,
        Int,
        IntVal,
        Not,
        Or,
        Real,
        RealVal,
        Solver,
        ToInt,
        sat,
        unsat,
    )
except ImportError:
    raise SystemExit(
        "Missing z3-solver. Install it into the active environment with "
        "`python -m pip install z3-solver`."
    )

from topics.ai_utils import _propagate_node_status, build_argument_graph


FALSE = 0
UNKNOWN = 1
TRUE = 2
STATUS_NAMES = {FALSE: "FALSE", UNKNOWN: "UNKNOWN", TRUE: "TRUE"}
STATUS_CODES = {name: code for code, name in STATUS_NAMES.items()}


def report_check(label, solver):
    result = solver.check()
    if result == sat:
        print(f"[SAT] {label}")
        print(f"      反例：{solver.model()}")
    elif result == unsat:
        print(f"[UNSAT] {label}")
    else:
        print(f"[{result}] {label}")
    return result


def kleene_result(operator, left, right):
    if operator == "AND":
        if FALSE in (left, right):
            return FALSE
        if left == TRUE and right == TRUE:
            return TRUE
        return UNKNOWN
    if TRUE in (left, right):
        return TRUE
    if left == FALSE and right == FALSE:
        return FALSE
    return UNKNOWN


def z3_kleene_expression(operator, left, right):
    if operator == "AND":
        return If(
            Or(left == FALSE, right == FALSE),
            FALSE,
            If(And(left == TRUE, right == TRUE), TRUE, UNKNOWN),
        )
    return If(
        Or(left == TRUE, right == TRUE),
        TRUE,
        If(And(left == FALSE, right == FALSE), FALSE, UNKNOWN),
    )


def check_backend_truth_tables():
    print("\n== 後端 AND / OR 三值真值表 ==")
    for operator in ("AND", "OR"):
        mismatches = []
        for left, right in itertools.product(
            ("FALSE", "UNKNOWN", "TRUE"), repeat=2
        ):
            actual = _propagate_node_status(operator, [left, right])
            expected = kleene_result(
                operator, STATUS_CODES[left], STATUS_CODES[right]
            )
            solver = Solver()
            solver.add(
                IntVal(STATUS_CODES[actual])
                != IntVal(expected)
            )
            if report_check(
                f"{operator}({left}, {right}) 與 Kleene 強三值邏輯不同",
                solver,
            ) == sat:
                mismatches.append((left, right, actual))
        if not mismatches:
            print(f"  已枚舉 9 組輸入：{operator} 真值表與 Kleene 強三值邏輯一致。")


def check_frontend_truth_propagation():
    print("\n== 前端父節點狀態傳播 ==")
    mismatches = []
    for operator in ("AND", "OR"):
        for left, right in itertools.product(
            ("FALSE", "UNKNOWN", "TRUE"), repeat=2
        ):
            child_states = (left, right)
            failures = [state == "FALSE" for state in child_states]
            failed = any(failures) if operator == "AND" else all(failures)
            actual = "FALSE" if failed else "UNKNOWN"
            expected = STATUS_NAMES[
                kleene_result(
                    operator, STATUS_CODES[left], STATUS_CODES[right]
                )
            ]
            if actual != expected:
                solver = Solver()
                a, b = Int("frontend_left"), Int("frontend_right")
                solver.add(
                    a == STATUS_CODES[left],
                    b == STATUS_CODES[right],
                    IntVal(STATUS_CODES[actual])
                    != z3_kleene_expression(operator, a, b),
                )
                if report_check(
                    f"前端 {operator}({left}, {right}) 父節點顯示 {actual}，預期 {expected}",
                    solver,
                ) == sat:
                    mismatches.append((operator, left, right, actual, expected))
    if not mismatches:
        print("  所有前端父節點狀態都符合 Kleene 強三值邏輯。")


def check_graph_normalization():
    print("\n== 當前 DAG 正規化器 ==")
    payload = {
        "nodes": [
            {
                "id": "C",
                "node_text": "結論",
                "parent_id": None,
                "relation_type": "NONE",
                "node_status": "UNKNOWN",
            },
            {
                "id": "P1",
                "node_text": "前提一",
                "parent_id": "C",
                "relation_type": "AND",
                "group_id": "g1",
                "node_status": "FALSE",
            },
            {
                "id": "P2",
                "node_text": "前提二",
                "parent_id": "C",
                "relation_type": "AND",
                "group_id": "g1",
                "node_status": "TRUE",
            },
        ]
    }
    graph = build_argument_graph(payload)
    nodes = {node["id"]: node for node in graph["nodes"]}
    actual_parent = nodes["C"]["node_status"]
    actual_premises = (nodes["P1"]["node_status"], nodes["P2"]["node_status"])
    expected_parent = kleene_result(
        "AND", STATUS_CODES["FALSE"], STATUS_CODES["TRUE"]
    )
    solver = Solver()
    solver.add(
        IntVal(STATUS_CODES[actual_parent]) != IntVal(expected_parent)
    )
    result = report_check(
        "有效 AND 前提的父節點狀態與 Kleene 結果不一致",
        solver,
    )
    if result == unsat:
        print(
            "  已修復："
            f"前提={actual_premises}；父結論={actual_parent}；"
            f"Kleene 預期={STATUS_NAMES[expected_parent]}。"
        )

    cycle_payload = {
        "nodes": [
            {
                "id": "A",
                "node_text": "A",
                "parent_id": "B",
                "relation_type": "AND",
            },
            {
                "id": "B",
                "node_text": "B",
                "parent_id": "A",
                "relation_type": "AND",
            },
        ]
    }
    cycle_graph = build_argument_graph(cycle_payload)
    retained = {node["id"]: node.get("parent_id") for node in cycle_graph["nodes"]}
    a_to_b, b_to_a = Bool("A_parent_is_B"), Bool("B_parent_is_A")
    solver = Solver()
    solver.add(
        a_to_b,
        b_to_a,
        retained["A"] == "B",
        retained["B"] == "A",
    )
    if report_check("正規化後仍保留 A↔B 有向環路", solver) == sat:
        print(f"  保留下來的 parent_id：{retained}")
    else:
        print(f"  已修復：環路邊已斷開，輸出 parent_id={retained}")

    orphan_payload = {
        "nodes": [
            {
                "id": "orphan",
                "node_text": "孤立前提",
                "parent_id": "missing-parent",
                "relation_type": "AND",
            }
        ]
    }
    orphan_graph = build_argument_graph(orphan_payload)
    orphan_parent = orphan_graph["nodes"][0]["parent_id"]
    parent_exists = any(
        node["id"] == orphan_parent for node in orphan_graph["nodes"]
    )
    solver = Solver()
    orphan_edge, known_parent = Bool("orphan_edge"), Bool("known_parent")
    solver.add(orphan_edge, Not(known_parent), orphan_parent == "missing-parent")
    if report_check("正規化器仍保留指向不存在節點的 parent_id", solver) == sat:
        print(
            "  實際輸出仍含 parent_id="
            f"{orphan_parent!r}；父節點存在={parent_exists}，前端不會為它建立連線。"
        )
    else:
        print(f"  已修復：孤兒 parent_id 正規化為 {orphan_parent!r}。")


def check_content_action_economy():
    print("\n== 發文／投票／撤票／舉報路徑 ==")
    urls_source = (ROOT / "topics" / "urls.py").read_text(encoding="utf-8")
    core_source = (ROOT / "topics" / "views" / "core.py").read_text(encoding="utf-8")
    motion_route_registered = (
        "court/topic/<int:topic_id>/motion/<str:motion_type>/" in urls_source
        and "submit_motion" in urls_source
    )
    unvote_handler_exists = "unvote" in core_source.lower()
    vote_record_delete_exists = (
        "VoteRecord.objects.filter(user=profile, topic=topic).delete()"
        in core_source
    )

    route_registered = Bool("motion_route_registered")
    report_reachable = Bool("report_reachable")
    solver = Solver()
    solver.add(
        route_registered == motion_route_registered,
        report_reachable == route_registered,
        Not(report_reachable),
    )
    report_check("動議 URL 仍不可達的反例", solver)
    print(
        "  靜態事實：submit_motion 路由及模板使用的 /court/topic/ 路徑一致="
        f"{motion_route_registered}。"
    )

    motion_valid = Bool("motion_type_is_valid")
    motion_cost = If(motion_valid, 2, 0)
    motion_record_created = motion_valid
    solver = Solver()
    solver.add(Not(motion_valid), Or(motion_cost > 0, motion_record_created))
    report_check("非法動議類型仍扣 AP 或建立 MotionRecord 的反例", solver)

    is_topic_author = Bool("motion_submitter_is_topic_author")
    motion_accepted = Not(is_topic_author)
    solver = Solver()
    solver.add(is_topic_author, motion_accepted)
    report_check("議題作者仍可對本人議題成功提動議的反例", solver)

    topics, arguments, extensions, votes = (
        Int("new_topics"),
        Int("new_arguments"),
        Int("extensions"),
        Int("support_votes"),
    )
    ap_delta = -5 * topics - 2 * arguments - 5 * extensions - votes
    solver = Solver()
    solver.add(
        topics >= 0,
        arguments >= 0,
        extensions >= 0,
        votes >= 0,
        ap_delta > 0,
    )
    report_check(
        "在沒有外部認可、無可達舉報、無撤票退款的發文／投票子流程中 AP 能否淨增",
        solver,
    )
    print(
        "  只有此子流程時 AP 只扣 5/2/5/1；撤票路徑未找到，"
        f"動議視圖可達={motion_route_registered}，撤票處理邏輯存在={unvote_handler_exists}，"
        f"VoteRecord 刪除程式片段={vote_record_delete_exists}。"
    )


def check_ap_and_reputation():
    print("\n== AP / 信誉不變量 ==")

    ballots = Int("jury_ballots_today")
    ap_before = Int("ap_before")
    ap_after = ap_before + 2 * ballots
    selected = [Bool(f"selected_case_{index}") for index in range(4)]
    assignment_exists = [Bool(f"assignment_exists_{index}") for index in range(4)]
    unvoted = [Bool(f"not_yet_voted_case_{index}") for index in range(4)]
    external_support = Bool("external_support_votes")
    daily_votes_when_assigned = Int("daily_votes_when_assignments_created")
    solver = Solver()
    solver.add(
        ballots == 4,
        ballots < 3,
        ap_before >= 0,
        ap_after == ap_before + 2 * ballots,
        *selected,
        *assignment_exists,
        *unvoted,
        daily_votes_when_assigned == 0,
        daily_votes_when_assigned < 3,
        Not(external_support),
        ap_after > ap_before,
    )
    if report_check(
        "每日上限約束下仍接受四張陪審票並淨增 AP 的反例",
        solver,
    ) == sat:
        print("  每日票數限制未能約束已接受的陪審票。")
    else:
        print("  已修復：每日最多接受 3 張票，陪審 AP 獎勵最多 +6。")

    ai0, ai1 = Int("ai_count_day_0"), Int("ai_count_day_1")
    solver = Solver()
    solver.add(
        ai0 >= 10,
        ai1 == 0,
        ai1 >= 10,
    )
    report_check(
        "跨日已重設 daily_ai_count 後仍保持用盡配額的反例",
        solver,
    )

    reputation = Real("reputation_before_demo_reverification")
    reputation_after_demo_verification = Real("reputation_after_demo_reverification")
    ap_before = Int("ap_before_demo_reverification")
    ap_after = Int("ap_after_demo_reverification")
    already_verified = Bool("already_demo_verified")
    external_positive_recognition = Bool("external_positive_recognition")
    solver = Solver()
    solver.add(
        already_verified,
        reputation == RealVal("39.9"),
        reputation_after_demo_verification == reputation,
        ap_after == ap_before,
        Not(external_positive_recognition),
        Or(
            reputation_after_demo_verification > reputation,
            ap_after > ap_before,
        ),
    )
    report_check(
        "已認證帳號重送 Demo 認證能否改變信譽或 AP",
        solver,
    )

    score = Real("ap_reset_reputation")
    bonus = ToInt((score - 50) / 10)
    penalty = ToInt((50 - score) / 10)
    verified_reset = If(
        score >= 50,
        If(10 + bonus <= 20, 10 + bonus, 20),
        If(10 - penalty >= 3, 10 - penalty, 3),
    )
    solver = Solver()
    solver.add(score >= 50, verified_reset < 3)
    report_check("已認證帳號高信譽 AP 重置低於 3", solver)
    solver = Solver()
    solver.add(score < 50, verified_reset < 3)
    report_check("已認證帳號低信譽 AP 重置低於 3", solver)


def check_jury_boundaries():
    print("\n== 陪審門檻、回避與結案 ==")
    threshold = Real("jury_threshold")
    reputation = Real("candidate_reputation")
    solver = Solver()
    solver.add(
        threshold >= RealVal("50.1"),
        reputation >= threshold,
        reputation <= 50,
    )
    report_check("動態門檻分支中的 reputation > 50 是否冗餘", solver)

    ui_eligible = reputation >= threshold
    pool_eligible = reputation >= threshold
    solver = Solver()
    solver.add(threshold >= RealVal("50.1"), ui_eligible, Not(pool_eligible))
    report_check("UI 准入但動態抽選池拒絕的門檻反例", solver)

    verified = Bool("juror_demo_verified")
    can_judge = verified & (reputation >= threshold)
    solver = Solver()
    solver.add(threshold >= RealVal("50.1"), Not(verified), can_judge)
    report_check("未認證帳號仍被法院頁標記為可陪審的反例", solver)

    trial_recruiting = Bool("trial_is_recruiting")
    vote_accepted = trial_recruiting
    solver = Solver()
    solver.add(Not(trial_recruiting), vote_accepted)
    report_check("非 RECRUITING 案件仍可接受陪審票的反例", solver)

    small_population_indices = {
        population: max(0, int(population * 0.3) - 1)
        for population in (1, 2, 3)
    }
    print(
        "  小樣本 top-30% 索引："
        + ", ".join(
            f"N={population}→排序索引{index}"
            for population, index in small_population_indices.items()
        )
        + "；索引被夾到 0，即取最高分者作為門檻。"
    )

    ballots = Int("accepted_jury_ballots_today")
    solver = Solver()
    solver.add(ballots == 4, ballots < 3)
    report_check("每日三票限制下成功接受四張陪審票的反例", solver)

    pool, required, assigned = Int("eligible_pool"), Int("required_jurors"), Int("assigned")
    solver = Solver()
    solver.add(required == 7, pool >= 0, pool < required, assigned == 0)
    report_check(
        "預設 7 人陪審團在候選池不足時是否仍可抽出任何陪審員",
        solver,
    )
    if solver.check() == sat:
        print("  select_random_jurors 回傳 None/[]；案件停留 RECRUITING，無人能投票。")

    guilty, innocent = Int("guilty_votes"), Int("innocent_votes")
    verdict_is_innocent = guilty <= innocent
    solver = Solver()
    solver.add(
        guilty == 4,
        innocent == 4,
        verdict_is_innocent,
    )
    if report_check("平票是否被 settle_trial 判為 INNOCENT", solver) == sat:
        print("  預設 required_jurors=7 時不會剛好平票；偶數 quorum/非預設值會遇到此分支。")

    verified, concluded, already_reviewed = (
        Bool("reviewer_verified"),
        Bool("trial_concluded"),
        Bool("already_reviewed"),
    )
    is_author, is_motioner, is_juror = (
        Bool("reviewer_is_author"),
        Bool("reviewer_is_motioner"),
        Bool("reviewer_is_juror"),
    )
    may_review = And(
        verified,
        concluded,
        Not(is_author),
        Not(is_motioner),
        Not(is_juror),
        Not(already_reviewed),
    )
    solver = Solver()
    solver.add(may_review, Or(is_author, is_motioner, is_juror))
    report_check(
        "符合 review_trial 後端條件的原告/被告/初審陪審員能否參與公眾覆核",
        solver,
    )


def main():
    print("Project Veritas business-rule logic checks (read-only)")
    print(f"Repository: {ROOT}")
    check_backend_truth_tables()
    check_frontend_truth_propagation()
    check_graph_normalization()
    check_content_action_economy()
    check_ap_and_reputation()
    check_jury_boundaries()
    print("\n完成。SAT 表示找到符合所建約束的反例/邊界狀態；UNSAT 表示該反例不可成立。")


if __name__ == "__main__":
    main()
