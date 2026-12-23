"""能力評価Manifestと比較集計器（Issue #714）。

ゲームもモデルも実行せず、版付きManifestと記録を検査して比較報告を作る純粋な集計器です。
公開報告には不透明なIDだけを出し、個人名などの未定義キーは拒否します。
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

MANIFEST_SCHEMA = "gameplay-capability-benchmark/v1"
REPORT_SCHEMA = "gameplay-capability-benchmark-report/v1"
MATCH_SCHEMA = "gameplay-match/v1"
MATCH_REPORT_SCHEMA = "gameplay-match-report/v1"
SPLITS = ("dev", "calibration", "holdout")
OUTCOMES = ("COMPLETED", "FAILED", "TIMEOUT", "ABSTAIN")
FAILED_OUTCOMES = ("FAILED", "TIMEOUT")
MATCH_RESULTS = ("WIN", "DRAW", "LOSS", "INFRA_INVALID", "UNRESOLVED")
MATCH_POINTS = {"WIN": 1.0, "DRAW": 0.5, "LOSS": 0.0}
OPPONENT_SLOTS = ("A", "B")
OPPONENT_KINDS = ("human", "frozen_llm")
MIST_MODES = ("ZERO_ADAPTATION", "TRAINED_FROZEN", "ONLINE_ADAPTATION")
SIDES = ("FIRST", "SECOND")
INPUT_MODES = ("GUI_REALTIME", "STRUCTURED_PUBLIC_STATE")
# 任意の版付き項目の列挙値です。値が無い場合は検査しません。
PROVENANCE_ENUMS = {
    "method_source": (
        "RUST_SEARCH",
        "EXTERNAL_USI",
        "LEARNED_POLICY",
        "LEARNED_PUCT",
        "GENERAL_REASONER",
    ),
    "training_source": (
        "SELF_PLAY_ONLY",
        "TEACHER_DISTILLATION",
        "EXTERNAL_PRETRAINED",
    ),
    "board_origin": ("VISION", "STRUCTURED_PUBLIC_TEST"),
}
CONDITION_KEYS = (
    "hardware",
    "training_budget",
    "observation_api",
    "input_mode",
    "clock_profile",
)
MANIFEST_KEYS = frozenset(
    {
        "schema",
        "manifest_version",
        "source_sha",
        "primary_metric",
        "games",
        "training_games",
        "seeds",
        "agents",
        "comparisons",
        "decision_thresholds",
        "bootstrap_seed",
        "pre_registered_at",
    }
)
EPISODE_KEYS = frozenset(
    {
        "episode_id",
        "game_id",
        "split",
        "seed",
        "agent_id",
        "outcome",
        "return_value",
        "elapsed_sec",
        "memory_mb",
        "failed_reason",
        "condition",
        "trained_on_splits",
    }
)
MATCH_REQUIRED_KEYS = frozenset(
    {
        "match_id",
        "game_id",
        "referee_record_digest",
        "opponent_slot",
        "opponent_opaque_id",
        "opponent_kind",
        "opponent_model_id",
        "mist_checkpoint_sha",
        "mist_mode",
        "side",
        "paired_opening_id",
        "result",
        "rule_version",
        "clock_profile_id",
        "input_mode",
    }
)
MATCH_OPTIONAL_KEYS = frozenset(
    {
        "result_reason",
        "infra_retry_of",
        "elapsed_sec",
        "train_compute_cost",
        "infer_compute_cost",
        "illegal",
        "timeouts",
        "no_action",
        "board_exact_accuracy",
        "board_coverage",
        "ckpt_hash",
        "external_engine_sha",
        "external_weights_sha",
        "external_book_sha",
        "method_source",
        "training_source",
        "board_origin",
    }
)
# 集計の母数に入れる最低単位数です。これ未満の区間は信頼できないものとして扱います。
MIN_INTERVAL_UNITS = 10
# 区間推定の再標本化回数です。固定seedと組み合わせて再現性を保ちます。
BOOTSTRAP_RESAMPLES = 2000


# {
#   "責務": {"ValidationError": "入力の検査に失敗したことを表す例外を定義する"},
#   "補足": "この例外の文言には、どの項目が不正かを日本語で含める"
# }
class ValidationError(ValueError):
    """入力の検査に失敗したことを表す例外です。"""


# {
#   "責務": "1件のゲーム実行の記録を、検査済みの値として保持する",
#   "フィールド": {
#     "episode_id": "記録の一意なID",
#     "game_id": "Manifest内のゲームID",
#     "split": "dev・calibration・holdoutのいずれか",
#     "seed": "Manifestに登録されたseed",
#     "agent_id": "Manifestに登録された比較対象のID",
#     "outcome": "COMPLETED・FAILED・TIMEOUT・ABSTAINのいずれか",
#     "return_value": "得点（未測定ならNone）",
#     "elapsed_sec": "経過秒（未測定ならNone）",
#     "memory_mb": "メモリ使用量（未測定ならNone。0扱いしない）",
#     "failed_reason": "失敗・timeoutの理由（無ければNone）",
#     "condition": "比較条件（CONDITION_KEYSの全キー）",
#     "trained_on_splits": "この記録の方策が学習に使ったsplit一覧"
#   }
# }
@dataclass(frozen=True)
class EpisodeRecord:
    """1件のゲーム実行の記録です。"""

    episode_id: str
    game_id: str
    split: str
    seed: int
    agent_id: str
    outcome: str
    return_value: float | None
    elapsed_sec: float | None
    memory_mb: float | None
    failed_reason: str | None
    condition: dict[str, str]
    trained_on_splits: tuple[str, ...]


# {
#   "責務": "1局の対戦記録を、検査済みの値として保持する",
#   "フィールド": {
#     "match_id": "対戦の一意なID",
#     "game_id": "ゲームID",
#     "referee_record_digest": "審判記録のダイジェスト（必須）",
#     "opponent_slot": "対戦相手の枠（A・B）",
#     "opponent_opaque_id": "相手の不透明なID（個人名は入れない）",
#     "opponent_kind": "human・frozen_llmのいずれか",
#     "opponent_model_id": "モデルID（人間ならNone）",
#     "mist_checkpoint_sha": "評価するチェックポイントのSHA",
#     "mist_mode": "評価モード（学習の扱い）",
#     "side": "先手・後手",
#     "paired_opening_id": "先後を入れ替えた組の開始局面ID（無ければNone）",
#     "result": "WIN・DRAW・LOSS・INFRA_INVALID・UNRESOLVED",
#     "rule_version": "ルール版",
#     "clock_profile_id": "持ち時間の設定ID",
#     "input_mode": "GUI_REALTIMEまたはSTRUCTURED_PUBLIC_STATE",
#     "optional": "任意の版付き項目（provenance等）を保持する辞書"
#   }
# }
@dataclass(frozen=True)
class MatchRecord:
    """1局の対戦記録です。"""

    match_id: str
    game_id: str
    referee_record_digest: str
    opponent_slot: str
    opponent_opaque_id: str
    opponent_kind: str
    opponent_model_id: str | None
    mist_checkpoint_sha: str
    mist_mode: str
    side: str
    paired_opening_id: str | None
    result: str
    rule_version: str
    clock_profile_id: str
    input_mode: str
    optional: dict[str, Any]


# {
#   "責務": "入力の型・範囲・必須項目を確かめ、不正なら例外にする",
#   "処理": ["キーの過不足を調べる", "未定義キーを拒否する"],
#   "引数": {"raw": "検査する値", "required": "必須キーの集合", "optional": "任意キーの集合", "where": "エラー表示用の場所"},
#   "戻り値": []
# }
def _check_keys(raw: Any, required: frozenset, optional: frozenset, where: str) -> None:
    """キーの過不足を調べます。"""
    if not isinstance(raw, Mapping):
        raise ValidationError(f"{where}: オブジェクトではありません。")
    missing = sorted(required - set(raw))
    if missing:
        raise ValidationError(f"{where}: 必須キーがありません: {missing}")
    unknown = sorted(set(raw) - required - optional)
    if unknown:
        raise ValidationError(
            f"{where}: 未定義のキーです: {unknown}（個人名などの追加は拒否します）"
        )


# {
#   "責務": "数値を有限のfloatとして受け取り、NaNや真偽値を拒否する",
#   "処理": ["Noneを許すか判定する", "真偽値と非数値型を拒否する", "NaNと無限大を拒否する"],
#   "引数": {"value": "検査する値", "where": "エラー表示用の場所", "nullable": "Noneを許すか"},
#   "戻り値": {"number": "有限のfloat、または許された場合のNone"}
# }
def _number(value: Any, where: str, nullable: bool = False) -> float | None:
    """有限の数値を検査して返します。"""
    if value is None:
        if nullable:
            return None
        raise ValidationError(
            f"{where}: 数値が必要ですが、未測定はnullで書いてください。"
        )
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{where}: 数値ではありません。")
    number = float(value)
    if not math.isfinite(number):
        raise ValidationError(f"{where}: NaNまたは無限大は使えません。")
    return number


# {
#   "責務": "整数を検査し、真偽値を整数として扱わない",
#   "処理": ["真偽値を拒否する", "int型かを確かめる"],
#   "引数": {"value": "検査する値", "where": "エラー表示用の場所"},
#   "戻り値": {"integer": "検査済みの整数"}
# }
def _int(value: Any, where: str) -> int:
    """整数を検査して返します。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{where}: 整数ではありません。")
    return value


# {
#   "責務": "空でない文字列を検査する",
#   "処理": ["文字列型かを確かめる", "空白だけの値を拒否する"],
#   "引数": {"value": "検査する値", "where": "エラー表示用の場所", "nullable": "Noneを許すか"},
#   "戻り値": {"text": "検査済みの文字列、または許された場合のNone"}
# }
def _text(value: Any, where: str, nullable: bool = False) -> str | None:
    """空でない文字列を検査して返します。"""
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{where}: 空でない文字列が必要です。")
    return value


# {
#   "責務": "値が列挙された候補のどれかであることを確かめる",
#   "処理": ["Noneを許すか判定する", "候補に含まれるかを調べる"],
#   "引数": {"value": "検査する値", "allowed": "許される値の列", "where": "エラー表示用の場所", "nullable": "Noneを許すか"},
#   "戻り値": {"enum": "検査済みの値"}
# }
def _enum(
    value: Any, allowed: Sequence[str], where: str, nullable: bool = False
) -> str | None:
    """列挙値を検査して返します。"""
    if value is None and nullable:
        return None
    if value not in allowed:
        raise ValidationError(
            f"{where}: {value!r} は {list(allowed)} のどれかである必要があります。"
        )
    return value


# {
#   "責務": "同じ値が2回現れていないことを確かめる",
#   "処理": ["値の数と集合の大きさを比べる"],
#   "引数": {"values": "検査する値の列", "where": "エラー表示用の場所"},
#   "戻り値": []
# }
def _unique(values: Sequence[Any], where: str) -> None:
    """重複がないことを確かめます。"""
    if len(set(values)) != len(values):
        raise ValidationError(f"{where}: 重複があります。")


# {
#   "責務": "比較条件を、既定のキーだけを持つ文字列の辞書として検査する",
#   "処理": ["キーの過不足を調べる", "各値が文字列であることを確かめる"],
#   "引数": {"raw": "検査する条件の辞書", "where": "エラー表示用の場所"},
#   "戻り値": {"condition": "検査済みの条件辞書"}
# }
def _condition(raw: Any, where: str) -> dict[str, str]:
    """比較条件を検査して返します。"""
    _check_keys(raw, frozenset(CONDITION_KEYS), frozenset(), where)
    return {key: _text(raw[key], f"{where}.{key}") or "" for key in CONDITION_KEYS}


# {
#   "責務": "比較条件から、比較可能性を判定する比較キーを作る",
#   "処理": ["CONDITION_KEYSの順に値を並べる"],
#   "引数": {"condition": "検査済みの条件辞書"},
#   "戻り値": {"key": "条件値の組"}
# }
def _condition_key(condition: Mapping[str, str]) -> tuple[str, ...]:
    """比較キーを作ります。"""
    return tuple(condition[key] for key in CONDITION_KEYS)


# {
#   "責務": "Manifestを検査し、検査済みの辞書を返す",
#   "処理": ["キーと形式を検査する", "game・seed・agentの重複を拒否する", "comparisonsが登録済みagentだけを使うか確かめる"],
#   "引数": {"raw": "JSONから読んだManifest"},
#   "戻り値": {"manifest": "検査済みのManifest辞書"}
# }
def parse_manifest(raw: Any) -> dict[str, Any]:
    """Manifestを検査して返します。"""
    _check_keys(raw, MANIFEST_KEYS, frozenset(), "manifest")
    if raw["schema"] != MANIFEST_SCHEMA:
        raise ValidationError(
            f"manifest.schema は {MANIFEST_SCHEMA} である必要があります。"
        )
    games: list[dict[str, str]] = []
    for index, game in enumerate(_items(raw["games"], "manifest.games")):
        where = f"manifest.games[{index}]"
        _check_keys(
            game, frozenset({"game_id", "split", "rule_version"}), frozenset(), where
        )
        games.append(
            {
                "game_id": _text(game["game_id"], f"{where}.game_id") or "",
                "split": _enum(game["split"], SPLITS, f"{where}.split") or "",
                "rule_version": _text(game["rule_version"], f"{where}.rule_version")
                or "",
            }
        )
    _unique([game["game_id"] for game in games], "manifest.games.game_id")
    seeds = [
        _int(seed, "manifest.seeds") for seed in _items(raw["seeds"], "manifest.seeds")
    ]
    if not seeds:
        raise ValidationError("manifest.seeds が空です。")
    _unique(seeds, "manifest.seeds")
    agents = [
        _text(agent, "manifest.agents") or ""
        for agent in _items(raw["agents"], "manifest.agents")
    ]
    _unique(agents, "manifest.agents")
    comparisons: list[tuple[str, str]] = []
    for index, pair in enumerate(_items(raw["comparisons"], "manifest.comparisons")):
        where = f"manifest.comparisons[{index}]"
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValidationError(f"{where}: [基準, 候補] の2件が必要です。")
        base, candidate = _text(pair[0], where), _text(pair[1], where)
        if base == candidate or base not in agents or candidate not in agents:
            raise ValidationError(
                f"{where}: 登録済みの相手を2つ、異なる値で指定してください。"
            )
        comparisons.append((base or "", candidate or ""))
    thresholds = raw["decision_thresholds"]
    _check_keys(
        thresholds, frozenset({"margin"}), frozenset(), "manifest.decision_thresholds"
    )
    margin = _number(thresholds["margin"], "manifest.decision_thresholds.margin") or 0.0
    if margin < 0:
        raise ValidationError(
            "manifest.decision_thresholds.margin は0以上である必要があります。"
        )
    return {
        "schema": MANIFEST_SCHEMA,
        "manifest_version": _text(raw["manifest_version"], "manifest.manifest_version"),
        "source_sha": _text(raw["source_sha"], "manifest.source_sha"),
        "primary_metric": _text(raw["primary_metric"], "manifest.primary_metric"),
        "games": games,
        "training_games": [
            _text(game, "manifest.training_games") or ""
            for game in _items(raw["training_games"], "manifest.training_games")
        ],
        "seeds": seeds,
        "agents": agents,
        "comparisons": comparisons,
        "margin": margin,
        "bootstrap_seed": _int(raw["bootstrap_seed"], "manifest.bootstrap_seed"),
        "pre_registered_at": _text(
            raw["pre_registered_at"], "manifest.pre_registered_at"
        ),
    }


# {
#   "責務": "JSONの値が配列であることを確かめて返す",
#   "処理": ["配列かを調べる"],
#   "引数": {"value": "検査する値", "where": "エラー表示用の場所"},
#   "戻り値": {"items": "配列の要素の列"}
# }
def _items(value: Any, where: str) -> list[Any]:
    """配列を検査して返します。"""
    if not isinstance(value, list):
        raise ValidationError(f"{where}: 配列である必要があります。")
    return value


# {
#   "責務": "1件のEpisode記録を検査し、EpisodeRecordにする",
#   "処理": ["キーを検査する", "失敗時に理由が必要か確かめる", "学習にholdoutを使った記録を拒否する"],
#   "引数": {"raw": "JSONから読んだ記録", "where": "エラー表示用の場所"},
#   "戻り値": {"record": "検査済みのEpisodeRecord"}
# }
def parse_episode(raw: Any, where: str = "episode") -> EpisodeRecord:
    """Episode記録を検査して返します。"""
    _check_keys(raw, EPISODE_KEYS, frozenset(), where)
    outcome = _enum(raw["outcome"], OUTCOMES, f"{where}.outcome") or ""
    failed_reason = _text(raw["failed_reason"], f"{where}.failed_reason", nullable=True)
    if outcome in FAILED_OUTCOMES and failed_reason is None:
        raise ValidationError(f"{where}: 失敗・timeoutには理由が必要です。")
    trained_on = tuple(
        _enum(split, SPLITS, f"{where}.trained_on_splits") or ""
        for split in _items(raw["trained_on_splits"], f"{where}.trained_on_splits")
    )
    if "holdout" in trained_on:
        raise ValidationError(
            f"{where}: holdoutを学習に使った記録は拒否します（漏洩）。"
        )
    return EpisodeRecord(
        episode_id=_text(raw["episode_id"], f"{where}.episode_id") or "",
        game_id=_text(raw["game_id"], f"{where}.game_id") or "",
        split=_enum(raw["split"], SPLITS, f"{where}.split") or "",
        seed=_int(raw["seed"], f"{where}.seed"),
        agent_id=_text(raw["agent_id"], f"{where}.agent_id") or "",
        outcome=outcome,
        return_value=_number(
            raw["return_value"], f"{where}.return_value", nullable=True
        ),
        elapsed_sec=_number(raw["elapsed_sec"], f"{where}.elapsed_sec", nullable=True),
        memory_mb=_number(raw["memory_mb"], f"{where}.memory_mb", nullable=True),
        failed_reason=failed_reason,
        condition=_condition(raw["condition"], f"{where}.condition"),
        trained_on_splits=trained_on,
    )


# {
#   "責務": "1局の対戦記録を検査し、MatchRecordにする",
#   "処理": ["必須キーと任意キーを検査する", "審判記録のダイジェストが空でないか確かめる", "任意の版付き項目の列挙値を検査する"],
#   "引数": {"raw": "JSONから読んだ対戦記録", "where": "エラー表示用の場所"},
#   "戻り値": {"record": "検査済みのMatchRecord"}
# }
def parse_match(raw: Any, where: str = "match") -> MatchRecord:
    """対戦記録を検査して返します。"""
    _check_keys(raw, MATCH_REQUIRED_KEYS, MATCH_OPTIONAL_KEYS, where)
    optional = {key: raw[key] for key in MATCH_OPTIONAL_KEYS if key in raw}
    for key, allowed in PROVENANCE_ENUMS.items():
        if key in optional:
            _enum(optional[key], allowed, f"{where}.{key}", nullable=True)
    for key in (
        "elapsed_sec",
        "train_compute_cost",
        "infer_compute_cost",
        "board_exact_accuracy",
        "board_coverage",
    ):
        if key in optional:
            _number(optional[key], f"{where}.{key}", nullable=True)
    return MatchRecord(
        match_id=_text(raw["match_id"], f"{where}.match_id") or "",
        game_id=_text(raw["game_id"], f"{where}.game_id") or "",
        referee_record_digest=_text(
            raw["referee_record_digest"], f"{where}.referee_record_digest"
        )
        or "",
        opponent_slot=_enum(
            raw["opponent_slot"], OPPONENT_SLOTS, f"{where}.opponent_slot"
        )
        or "",
        opponent_opaque_id=_text(
            raw["opponent_opaque_id"], f"{where}.opponent_opaque_id"
        )
        or "",
        opponent_kind=_enum(
            raw["opponent_kind"], OPPONENT_KINDS, f"{where}.opponent_kind"
        )
        or "",
        opponent_model_id=_text(
            raw["opponent_model_id"], f"{where}.opponent_model_id", nullable=True
        ),
        mist_checkpoint_sha=_text(
            raw["mist_checkpoint_sha"], f"{where}.mist_checkpoint_sha"
        )
        or "",
        mist_mode=_enum(raw["mist_mode"], MIST_MODES, f"{where}.mist_mode") or "",
        side=_enum(raw["side"], SIDES, f"{where}.side") or "",
        paired_opening_id=_text(
            raw["paired_opening_id"], f"{where}.paired_opening_id", nullable=True
        ),
        result=_enum(raw["result"], MATCH_RESULTS, f"{where}.result") or "",
        rule_version=_text(raw["rule_version"], f"{where}.rule_version") or "",
        clock_profile_id=_text(raw["clock_profile_id"], f"{where}.clock_profile_id")
        or "",
        input_mode=_enum(raw["input_mode"], INPUT_MODES, f"{where}.input_mode") or "",
        optional=optional,
    )


# {
#   "責務": "審判記録のダイジェストが無い対戦を拒否するなど、対戦記録の整合性を確かめる",
#   "処理": ["ダイジェストが空でないことは parse_match で確かめる", "同じ対戦IDの重複を拒否する"],
#   "引数": {"matches": "検査済みのMatchRecordの列"},
#   "戻り値": []
# }
def _check_match_ids(matches: Sequence[MatchRecord]) -> None:
    """対戦IDの重複を確かめます。"""
    _unique([match.match_id for match in matches], "matches.match_id")


# {
#   "責務": "対応のある差の平均について、固定seedの再標本化で95%区間を求める",
#   "処理": ["固定seedの乱数で値を再標本化する", "平均を並べ替えて2.5%点と97.5%点を取る"],
#   "引数": {"values": "単位ごとの値（空でないこと）", "seed": "再標本化に使う固定seed"},
#   "戻り値": {"interval": "(下限, 上限) の組"}
# }
def _bootstrap_mean_interval(values: Sequence[float], seed: int) -> tuple[float, float]:
    """固定seedで平均の95%区間を求めます。"""
    rng = random.Random(seed)
    count = len(values)
    means: list[float] = []
    for _ in range(BOOTSTRAP_RESAMPLES):
        total = 0.0
        for _ in range(count):
            total += values[rng.randrange(count)]
        means.append(total / count)
    means.sort()
    lower = means[int(BOOTSTRAP_RESAMPLES * 0.025)]
    upper = means[int(BOOTSTRAP_RESAMPLES * 0.975) - 1]
    return lower, upper


# {
#   "責務": "1ゲーム・1比較相手の記録を集計し、完了率・平均得点・資源の既知件数を返す",
#   "処理": ["期待seed数を母数にする", "成功・失敗・timeout・abstainを件数で数える", "得点とメモリは既知の値だけで平均し、欠測を0にしない"],
#   "引数": {"game_id": "ゲームID", "agent_id": "比較相手のID", "seeds": "昇順に並べたseed列", "cells": "(ゲーム, seed, 相手)から記録への辞書", "unseen": "未知ゲームholdoutかどうか"},
#   "戻り値": {"summary": "集計結果の辞書"}
# }
def _agent_summary(
    game_id: str,
    agent_id: str,
    seeds: Sequence[int],
    cells: Mapping[tuple, EpisodeRecord],
    unseen: bool,
) -> dict[str, Any]:
    """1ゲーム・1相手の集計を作ります。"""
    records = [
        cells[(game_id, seed, agent_id)]
        for seed in seeds
        if (game_id, seed, agent_id) in cells
    ]
    counts = Counter(record.outcome for record in records)
    returns = [
        record.return_value for record in records if record.return_value is not None
    ]
    memory = [record.memory_mb for record in records if record.memory_mb is not None]
    expected = len(seeds)
    return {
        "game_id": game_id,
        "agent_id": agent_id,
        "unseen_game": unseen,
        "expected_n": expected,
        "missing_n": expected - len(records),
        "completed_n": counts["COMPLETED"],
        "failed_n": counts["FAILED"],
        "timeout_n": counts["TIMEOUT"],
        "abstain_n": counts["ABSTAIN"],
        "completion_rate": counts["COMPLETED"] / expected,
        "return_n": len(returns),
        "return_mean": sum(returns) / len(returns) if returns else None,
        "memory_known_n": len(memory),
        "memory_unknown_n": expected - len(memory),
        "memory_mb_mean": sum(memory) / len(memory) if memory else None,
    }


# {
#   "責務": "1ゲームで基準と候補の対応のある差を求め、比較の状態を判定する",
#   "処理": ["同じseedの両記録を集める", "比較条件が違う組があれば比較不可にする", "記録の欠けたseedを欠測として残す", "全件abstainなら品質の主張をしない", "差の平均と固定seedの区間を求め、マージンで判定する"],
#   "引数": {"game_id": "ゲームID", "base": "基準の相手ID", "candidate": "候補の相手ID", "seeds": "昇順のseed列", "cells": "(ゲーム, seed, 相手)から記録への辞書", "margin": "判定に使う事前登録の幅", "bootstrap_seed": "区間推定の固定seed"},
#   "戻り値": {"comparison": "比較結果の辞書"}
# }
def _compare_pair(
    game_id: str,
    base: str,
    candidate: str,
    seeds: Sequence[int],
    cells: Mapping[tuple, EpisodeRecord],
    margin: float,
    bootstrap_seed: int,
) -> dict[str, Any]:
    """1ゲーム分の対応のある比較を行います。"""
    diffs: list[float] = []
    missing: list[int] = []
    comparable = True
    all_abstain = True
    for seed in seeds:
        base_record = cells.get((game_id, seed, base))
        candidate_record = cells.get((game_id, seed, candidate))
        if base_record is None or candidate_record is None:
            missing.append(seed)
            continue
        if _condition_key(base_record.condition) != _condition_key(
            candidate_record.condition
        ):
            comparable = False
            continue
        if base_record.outcome != "ABSTAIN" or candidate_record.outcome != "ABSTAIN":
            all_abstain = False
        if base_record.return_value is None or candidate_record.return_value is None:
            continue
        diffs.append(candidate_record.return_value - base_record.return_value)
    if not comparable:
        status = "NON_COMPARABLE"
    elif missing:
        status = "INCOMPLETE"
    elif all_abstain:
        status = "NO_QUALITY_CLAIM"
    else:
        status = "COMPUTED"
    interval: list[float] | None = None
    interval_status = "INTERVAL_UNRELIABLE"
    decision = "UNDECIDED"
    if comparable and len(diffs) >= MIN_INTERVAL_UNITS:
        lower, upper = _bootstrap_mean_interval(diffs, bootstrap_seed)
        interval = [lower, upper]
        interval_status = "OK"
        if status == "COMPUTED":
            if lower > margin:
                decision = "CANDIDATE_BETTER"
            elif upper < -margin:
                decision = "BASE_BETTER"
    return {
        "game_id": game_id,
        "base": base,
        "candidate": candidate,
        "status": status,
        "paired_n": len(diffs),
        "missing_seeds": missing,
        "mean_delta": sum(diffs) / len(diffs) if diffs and comparable else None,
        "interval": interval,
        "interval_status": interval_status,
        "decision": decision,
    }


# {
#   "責務": "全体の主張の状態を、比較・欠測の結果から1つに決める",
#   "処理": ["比較不可が1つでもあれば比較不可とする", "欠測または欠測のある比較があれば未完了とする", "全比較が全件abstainなら品質の主張をしない"],
#   "引数": {"comparisons": "比較結果の列", "missing": "欠測セルの列"},
#   "戻り値": {"claim": "主張の状態"}
# }
def _overall_claim(
    comparisons: Sequence[Mapping[str, Any]], missing: Sequence[Any]
) -> str:
    """全体の主張の状態を決めます。"""
    statuses = {comparison["status"] for comparison in comparisons}
    if "NON_COMPARABLE" in statuses:
        return "NON_COMPARABLE"
    if missing or "INCOMPLETE" in statuses:
        return "INCOMPLETE"
    if comparisons and statuses == {"NO_QUALITY_CLAIM"}:
        return "NO_QUALITY_CLAIM"
    return "COMPUTED"


# {
#   "責務": "Manifestと記録から、能力比較の汎用報告を作る（同じ入力なら入力順に関係なく同じ結果）",
#   "処理": ["Manifestと記録を検査する", "ゲーム・seed・相手の対応を作り、重複・未登録・holdout漏洩を拒否する", "相手ごとの集計と対応のある比較を作る", "欠測と失敗を報告に残す"],
#   "引数": {"manifest_raw": "JSONから読んだManifest", "episode_raws": "JSONから読んだEpisode記録の配列"},
#   "戻り値": {"report": "能力比較の報告辞書"}
# }
def build_generic_report(manifest_raw: Any, episode_raws: Any) -> dict[str, Any]:
    """汎用の能力比較報告を作ります。"""
    manifest = parse_manifest(manifest_raw)
    episodes = [
        parse_episode(raw, f"episodes[{index}]")
        for index, raw in enumerate(_items(episode_raws, "episodes"))
    ]
    _unique([episode.episode_id for episode in episodes], "episodes.episode_id")
    games = {game["game_id"]: game for game in manifest["games"]}
    seeds = sorted(manifest["seeds"])
    agents = sorted(manifest["agents"])
    cells: dict[tuple, EpisodeRecord] = {}
    for episode in episodes:
        if episode.game_id not in games:
            raise ValidationError(f"未登録のゲームです: {episode.episode_id}")
        if games[episode.game_id]["split"] != episode.split:
            raise ValidationError(
                f"splitがManifestと一致しません: {episode.episode_id}"
            )
        if episode.seed not in seeds or episode.agent_id not in agents:
            raise ValidationError(
                f"Manifestに無いseedまたは相手です: {episode.episode_id}"
            )
        key = (episode.game_id, episode.seed, episode.agent_id)
        if key in cells:
            raise ValidationError(
                f"同じ(ゲーム, seed, 相手)の記録が重複しています: {episode.episode_id}"
            )
        cells[key] = episode
    summaries = [
        _agent_summary(
            game["game_id"],
            agent,
            seeds,
            cells,
            unseen=game["split"] == "holdout"
            and game["game_id"] not in manifest["training_games"],
        )
        for game in manifest["games"]
        for agent in agents
    ]
    missing = [
        {"game_id": game["game_id"], "seed": seed, "agent_id": agent}
        for game in manifest["games"]
        for seed in seeds
        for agent in agents
        if (game["game_id"], seed, agent) not in cells
    ]
    comparisons = [
        _compare_pair(
            game["game_id"],
            base,
            candidate,
            seeds,
            cells,
            manifest["margin"],
            manifest["bootstrap_seed"],
        )
        for base, candidate in manifest["comparisons"]
        for game in manifest["games"]
    ]
    failures = [
        {
            "episode_id": episode.episode_id,
            "game_id": episode.game_id,
            "seed": episode.seed,
            "agent_id": episode.agent_id,
            "outcome": episode.outcome,
            "failed_reason": episode.failed_reason,
        }
        for episode in sorted(
            cells.values(), key=lambda item: (item.game_id, item.seed, item.agent_id)
        )
        if episode.outcome in FAILED_OUTCOMES
    ]
    conditions = sorted({_condition_key(episode.condition) for episode in episodes})
    return {
        "report_schema": REPORT_SCHEMA,
        "manifest_version": manifest["manifest_version"],
        "source_sha": manifest["source_sha"],
        "claim_status": _overall_claim(comparisons, missing),
        "comparable_conditions": [dict(zip(CONDITION_KEYS, key)) for key in conditions],
        "per_game_results": summaries,
        "paired_deltas": comparisons,
        "missing_cells": missing,
        "failures": failures,
        "claim_scope": "同じManifestと記録の範囲の比較であり、能力の認定ではありません。",
    }


# {
#   "責務": "1つの比較トラックについて、対戦の点数・区間・比較可否をまとめる",
#   "処理": ["同じ相手モデルがA・B両方にあれば比較不可にする", "INFRA_INVALIDと未確定は母数に入れない", "先後の組は1クラスタとして区間推定する"],
#   "引数": {"key": "トラックの識別値の組", "matches": "同じトラックの対戦記録", "bootstrap_seed": "区間推定の固定seed"},
#   "戻り値": {"track": "トラックの集計辞書"}
# }
def _track_summary(
    key: tuple[str, ...], matches: Sequence[MatchRecord], bootstrap_seed: int
) -> dict[str, Any]:
    """1トラックの集計を作ります。"""
    slot_a = {
        m.opponent_model_id
        for m in matches
        if m.opponent_slot == "A" and m.opponent_model_id
    }
    slot_b = {
        m.opponent_model_id
        for m in matches
        if m.opponent_slot == "B" and m.opponent_model_id
    }
    same_model = sorted(model for model in slot_a & slot_b if model is not None)
    counts = Counter(match.result for match in matches)
    valid = [match for match in matches if match.result in MATCH_POINTS]
    points = sum(MATCH_POINTS[match.result] for match in valid)
    clusters: dict[str, list[float]] = {}
    for match in valid:
        cluster = match.paired_opening_id or f"match:{match.match_id}"
        clusters.setdefault(cluster, []).append(MATCH_POINTS[match.result])
    cluster_values = [
        sum(values) / len(values) for _, values in sorted(clusters.items())
    ]
    if same_model:
        status = "NON_COMPARABLE"
    elif not valid:
        status = "NO_VALID_GAMES"
    else:
        status = "COMPUTED"
    interval: list[float] | None = None
    interval_status = "INTERVAL_UNRELIABLE"
    if status == "COMPUTED" and len(cluster_values) >= MIN_INTERVAL_UNITS:
        lower, upper = _bootstrap_mean_interval(cluster_values, bootstrap_seed)
        interval = [lower, upper]
        interval_status = "OK"
    return {
        "game_id": key[0],
        "mist_mode": key[1],
        "mist_checkpoint_sha": key[2],
        "clock_profile_id": key[3],
        "input_mode": key[4],
        "status": status,
        "same_model_both_slots": same_model,
        "wins_n": counts["WIN"],
        "draws_n": counts["DRAW"],
        "losses_n": counts["LOSS"],
        "infra_invalid_n": counts["INFRA_INVALID"],
        "unresolved_n": counts["UNRESOLVED"],
        "valid_n": len(valid),
        "points": points,
        "point_rate": points / len(valid) if valid else None,
        "clusters_n": len(clusters),
        "interval": interval,
        "interval_status": interval_status,
        "opponent_opaque_ids": sorted({match.opponent_opaque_id for match in matches}),
    }


# {
#   "責務": "対戦記録から、トラックごとの点数と区間を作る（公開報告は不透明なIDだけを含む）",
#   "処理": ["記録を検査して対戦IDの重複を拒否する", "ゲーム・モード・checkpoint・持ち時間・入力方式でトラックに分ける", "トラックごとに集計する"],
#   "引数": {"match_raws": "JSONから読んだ対戦記録の配列", "bootstrap_seed": "区間推定の固定seed"},
#   "戻り値": {"report": "対戦の比較報告辞書"}
# }
def build_match_report(match_raws: Any, bootstrap_seed: int = 0) -> dict[str, Any]:
    """対戦記録の比較報告を作ります。"""
    matches = [
        parse_match(raw, f"matches[{index}]")
        for index, raw in enumerate(_items(match_raws, "matches"))
    ]
    _check_match_ids(matches)
    tracks: dict[tuple[str, ...], list[MatchRecord]] = {}
    for match in sorted(matches, key=lambda item: item.match_id):
        key = (
            match.game_id,
            match.mist_mode,
            match.mist_checkpoint_sha,
            match.clock_profile_id,
            match.input_mode,
        )
        tracks.setdefault(key, []).append(match)
    summaries = [
        _track_summary(key, items, bootstrap_seed)
        for key, items in sorted(tracks.items())
    ]
    if any(track["status"] == "NON_COMPARABLE" for track in summaries):
        claim = "NON_COMPARABLE"
    else:
        claim = "COMPUTED" if summaries else "NO_VALID_GAMES"
    return {
        "report_schema": MATCH_REPORT_SCHEMA,
        "claim_status": claim,
        "tracks": summaries,
        "claim_scope": "同じ審判記録と条件の対戦だけを比較します。",
    }


# {
#   "責務": "JSON入力から比較報告を作り、標準出力またはファイルへ書く",
#   "処理": ["引数を読む", "kindで汎用報告か対戦報告かを選ぶ", "検査に失敗したら理由を標準エラーへ書き終了コード2を返す"],
#   "引数": {"argv": "コマンドライン引数の列（Noneなら実行時の引数）"},
#   "戻り値": {"exit_code": "成功なら0、検査または読込の失敗なら2"}
# }
def main(argv: Sequence[str] | None = None) -> int:
    """コマンドラインから報告を作ります。"""
    parser = argparse.ArgumentParser(
        description="能力比較の報告を作る純粋な集計器です。"
    )
    parser.add_argument(
        "input", type=Path, help="kindとmanifest/episodes、またはmatchesを含むJSON"
    )
    parser.add_argument(
        "--output", type=Path, default=None, help="報告の出力先（省略時は標準出力）"
    )
    args = parser.parse_args(argv)
    try:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(payload, Mapping):
            raise ValidationError("入力のトップはオブジェクトである必要があります。")
        if payload.get("kind") == "generic":
            report = build_generic_report(
                payload.get("manifest"), payload.get("episodes")
            )
        elif payload.get("kind") == "match":
            report = build_match_report(
                payload.get("matches"),
                _int(payload.get("bootstrap_seed", 0), "bootstrap_seed"),
            )
        else:
            raise ValidationError("kindは generic か match にしてください。")
    except (ValidationError, json.JSONDecodeError, OSError) as error:
        print(f"検査に失敗しました: {error}", file=sys.stderr)
        return 2
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output is None:
        print(text)
    else:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
