"""Versioned PlayerDefinition 構成スキーマと Store / Import / Export（Issue #577）。

Misk・最小カスタムPlayer・学習済みカスタムPlayerを同一の汎用スキーマで表す。
大容量のモデル重みや未検証アセット、秘密情報、実行コードの埋め込みを拒否し、
安全Core設定（safety_core_mode="locked"）はカスタムPlayerでも常に固定する。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any

PLAYER_DEFINITION_SCHEMA_VERSION = 1
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_REQUIRED_FIELDS = frozenset(
    {
        "schema_version",
        "profile_id",
        "display_name",
        "version",
        "template_id",
        "instance_id",
        "parent_profile_id",
        "model_refs",
        "asset_refs",
        "expression_profile_id",
        "learning_profile_id",
        "exploration_profile_id",
        "resource_profile_id",
        "flow_profile_id",
        "reasoner_stack_id",
        "per_game_overrides",
        "safety_core_mode",
        "metadata",
    }
)
_SECRET_KEY_TOKENS = (
    "secret",
    "api_key",
    "apikey",
    "token",
    "password",
    "credential",
    "private_key",
    "authorization",
)
_CODE_TOKENS = ("__import__", "eval(", "exec(", "subprocess.", "os.system(")


# {
#   "責務": "PlayerDefinition検証・復号エラーを固定code付きで表す。",
#   "フィールド": {"code": "エラー分類コード"}
# }
class PlayerDefinitionError(ValueError):
    # {
    #   "責務": "固定codeと説明文で例外を初期化する。",
    #   "処理": ["codeを保持しsuper().__init__を呼ぶ"],
    #   "引数": {"code": "エラー分類コード", "message": "詳細メッセージ"},
    #   "戻り値": []
    # }
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


# {
#   "責務": "Playerの版つき構成メタデータを不変データとして保持する。",
#   "フィールド": {
#     "profile_id": "Player Profile ID",
#     "display_name": "表示名",
#     "version": "1以上の整数バージョン",
#     "template_id/instance_id/parent_profile_id": "テンプレート・実体・派生元の参照",
#     "model_refs/asset_refs": "登録済みモデル・検証済みアセットの参照ID",
#     "expression_profile_id": "表現設定の参照ID",
#     "learning_profile_id": "学習設定の参照ID",
#     "exploration_profile_id": "探索設定の参照ID",
#     "resource_profile_id": "資源予算設定の参照ID",
#     "flow_profile_id": "FlowProfile参照ID",
#     "reasoner_stack_id": "Reasoner Stack参照ID",
#     "per_game_overrides": "(game_id, override_ref_id)のtuple",
#     "safety_core_mode": "常にlocked固定",
#     "metadata": "秘密・コードを含まない(key, value)のtuple",
#     "schema_version": "スキーマ版（1固定）"
#   }
# }
@dataclass(frozen=True, slots=True)
class PlayerDefinition:
    profile_id: str
    display_name: str
    version: int
    template_id: str | None = None
    instance_id: str | None = None
    parent_profile_id: str | None = None
    model_refs: tuple[str, ...] = ()
    asset_refs: tuple[str, ...] = ()
    expression_profile_id: str | None = None
    learning_profile_id: str | None = None
    exploration_profile_id: str | None = None
    resource_profile_id: str | None = None
    flow_profile_id: str | None = None
    reasoner_stack_id: str | None = None
    per_game_overrides: tuple[tuple[str, str], ...] = ()
    safety_core_mode: str = "locked"
    metadata: tuple[tuple[str, str], ...] = ()
    schema_version: int = PLAYER_DEFINITION_SCHEMA_VERSION

    # {
    #   "責務": "PlayerDefinition生成時に不変条件と安全性境界を検査する。",
    #   "処理": [
    #     "schema_version・version・ID形式を検査する",
    #     "safety_core_modeがlocked固定であることを検査する",
    #     "metadataに秘密キー名や実行コード片が含まれないことを検査する"
    #   ],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"PlayerDefinitionError": "契約・安全性違反"}
    # }
    def __post_init__(self) -> None:
        if (
            type(self.schema_version) is not int
            or self.schema_version != PLAYER_DEFINITION_SCHEMA_VERSION
        ):
            raise PlayerDefinitionError(
                "unsupported_schema_version",
                f"expected {PLAYER_DEFINITION_SCHEMA_VERSION}, got {self.schema_version}",
            )
        _check_id(self.profile_id, "profile_id")
        if (
            not isinstance(self.display_name, str)
            or not 1 <= len(self.display_name.strip()) <= 80
        ):
            raise PlayerDefinitionError(
                "invalid_display_name", "display_name must be 1..80 characters"
            )
        if type(self.version) is not int or self.version < 1:
            raise PlayerDefinitionError(
                "invalid_version", "version must be a positive integer"
            )
        if self.safety_core_mode != "locked":
            raise PlayerDefinitionError(
                "safety_core_immutable", "safety_core_mode must remain 'locked'"
            )
        for field_name in (
            "template_id",
            "instance_id",
            "parent_profile_id",
            "expression_profile_id",
            "learning_profile_id",
            "exploration_profile_id",
            "resource_profile_id",
            "flow_profile_id",
            "reasoner_stack_id",
        ):
            value = getattr(self, field_name)
            if value is not None:
                _check_id(value, field_name)
        for ref in self.model_refs:
            _check_id(ref, "model_refs")
        for ref in self.asset_refs:
            _check_id(ref, "asset_refs")
        if len(set(self.model_refs)) != len(self.model_refs):
            raise PlayerDefinitionError("duplicate_ref", "duplicate model_refs entry")
        if len(set(self.asset_refs)) != len(self.asset_refs):
            raise PlayerDefinitionError("duplicate_ref", "duplicate asset_refs entry")
        seen_games: set[str] = set()
        for game_id, override_id in self.per_game_overrides:
            _check_id(game_id, "per_game_overrides.game_id")
            _check_id(override_id, "per_game_overrides.override_id")
            if game_id in seen_games:
                raise PlayerDefinitionError(
                    "duplicate_game_override", f"duplicate game_id: {game_id}"
                )
            seen_games.add(game_id)
        for key, val in self.metadata:
            if not isinstance(key, str) or not isinstance(val, str):
                raise PlayerDefinitionError(
                    "invalid_metadata", "metadata entries must be string pairs"
                )
            lower_key = key.lower()
            if any(tok in lower_key for tok in _SECRET_KEY_TOKENS):
                raise PlayerDefinitionError(
                    "secret_forbidden", f"secret-like metadata key rejected: {key}"
                )
            lower_val = val.lower()
            if any(tok in lower_val for tok in _CODE_TOKENS):
                raise PlayerDefinitionError(
                    "code_forbidden", f"executable code pattern rejected in {key}"
                )

    # {
    #   "責務": "PlayerDefinitionをJSONシリアライズ可能な辞書へ変換する。",
    #   "処理": ["全必須fieldを明示したdictを返す"],
    #   "引数": [],
    #   "戻り値": {"dict": "export用辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "version": self.version,
            "template_id": self.template_id,
            "instance_id": self.instance_id,
            "parent_profile_id": self.parent_profile_id,
            "model_refs": list(self.model_refs),
            "asset_refs": list(self.asset_refs),
            "expression_profile_id": self.expression_profile_id,
            "learning_profile_id": self.learning_profile_id,
            "exploration_profile_id": self.exploration_profile_id,
            "resource_profile_id": self.resource_profile_id,
            "flow_profile_id": self.flow_profile_id,
            "reasoner_stack_id": self.reasoner_stack_id,
            "per_game_overrides": dict(self.per_game_overrides),
            "safety_core_mode": self.safety_core_mode,
            "metadata": dict(self.metadata),
        }

    # {
    #   "責務": "辞書から厳格に検証してPlayerDefinitionを復元する。",
    #   "処理": ["未知fieldと欠落fieldを拒否し型を変換する"],
    #   "引数": {"data": "JSON objectに当たるMapping"},
    #   "戻り値": {"PlayerDefinition": "復元した定義"},
    #   "エラー": {"PlayerDefinitionError": "未知field・欠落・型不正・秘密混入"}
    # }
    @classmethod
    def from_dict(cls, data: Any) -> PlayerDefinition:
        if not isinstance(data, Mapping):
            raise PlayerDefinitionError("malformed", "definition must be an object")
        keys = set(data.keys())
        unknown = sorted(keys - _REQUIRED_FIELDS)
        if unknown:
            raise PlayerDefinitionError(
                "unknown_field", f"unexpected field(s): {', '.join(unknown)}"
            )
        missing = sorted(_REQUIRED_FIELDS - keys)
        if missing:
            raise PlayerDefinitionError(
                "missing_field", f"missing field(s): {', '.join(missing)}"
            )
        overrides = data["per_game_overrides"]
        metadata = data["metadata"]
        model_refs = data["model_refs"]
        asset_refs = data["asset_refs"]
        if not isinstance(overrides, Mapping) or not isinstance(metadata, Mapping):
            raise PlayerDefinitionError(
                "malformed", "per_game_overrides and metadata must be objects"
            )
        if not isinstance(model_refs, list) or not isinstance(asset_refs, list):
            raise PlayerDefinitionError(
                "malformed", "model_refs and asset_refs must be lists"
            )
        return cls(
            schema_version=data["schema_version"],
            profile_id=data["profile_id"],
            display_name=data["display_name"],
            version=data["version"],
            template_id=data["template_id"],
            instance_id=data["instance_id"],
            parent_profile_id=data["parent_profile_id"],
            model_refs=tuple(model_refs),
            asset_refs=tuple(asset_refs),
            expression_profile_id=data["expression_profile_id"],
            learning_profile_id=data["learning_profile_id"],
            exploration_profile_id=data["exploration_profile_id"],
            resource_profile_id=data["resource_profile_id"],
            flow_profile_id=data["flow_profile_id"],
            reasoner_stack_id=data["reasoner_stack_id"],
            per_game_overrides=tuple(sorted(overrides.items())),
            safety_core_mode=data["safety_core_mode"],
            metadata=tuple(sorted(metadata.items())),
        )


# {
#   "責務": "識別子文字列が安全な参照ID形式であることを検査する。",
#   "処理": ["str型かつ正規表現一致を確認する"],
#   "引数": {"value": "検査対象", "field_name": "エラー用項目名"},
#   "戻り値": [],
#   "エラー": {"PlayerDefinitionError": "形式不正"}
# }
def _check_id(value: Any, field_name: str) -> None:
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise PlayerDefinitionError(
            "invalid_id", f"{field_name} must match {_ID_PATTERN.pattern}"
        )


# {
#   "責務": "導入済みモデル・検証済みアセットとの参照整合性を検査する。",
#   "処理": ["未登録のmodel_refsまたはasset_refsがあれば明示拒否する"],
#   "引数": {
#     "definition": "検査対象PlayerDefinition",
#     "known_models": "導入済みモデル参照IDの集合",
#     "known_assets": "検証済みアセット参照IDの集合"
#   },
#   "戻り値": [],
#   "エラー": {"PlayerDefinitionError": "未導入モデル・未検証アセットの参照"}
# }
def validate_player_references(
    definition: PlayerDefinition,
    *,
    known_models: Iterable[str],
    known_assets: Iterable[str],
) -> None:
    model_set = set(known_models)
    asset_set = set(known_assets)
    missing_models = [ref for ref in definition.model_refs if ref not in model_set]
    if missing_models:
        raise PlayerDefinitionError(
            "missing_model", f"unknown model ref(s): {', '.join(missing_models)}"
        )
    missing_assets = [ref for ref in definition.asset_refs if ref not in asset_set]
    if missing_assets:
        raise PlayerDefinitionError(
            "missing_asset", f"unknown asset ref(s): {', '.join(missing_assets)}"
        )


# {
#   "責務": "PlayerDefinitionを整形済みJSON文字列へexportする。",
#   "処理": ["to_dict()の結果をUTF-8想定のJSONへ変換する"],
#   "引数": {"definition": "対象PlayerDefinition"},
#   "戻り値": {"str": "JSON文字列"}
# }
def export_player_definition_json(definition: PlayerDefinition) -> str:
    return json.dumps(
        definition.to_dict(), ensure_ascii=False, indent=2, sort_keys=True
    )


# {
#   "責務": "JSON文字列を厳格に解析しPlayerDefinitionへimportする。",
#   "処理": ["重複キーを許さずJSONを復号しfrom_dict()で検証する"],
#   "引数": {"raw_json": "JSON文字列"},
#   "戻り値": {"PlayerDefinition": "復元した定義"},
#   "エラー": {"PlayerDefinitionError": "JSON構文・重複キー・契約違反"}
# }
def import_player_definition_json(raw_json: str) -> PlayerDefinition:
    def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise PlayerDefinitionError("duplicate_key", f"duplicate key: {key}")
            result[key] = value
        return result

    try:
        parsed = json.loads(raw_json, object_pairs_hook=_reject_duplicates)
    except json.JSONDecodeError as exc:
        raise PlayerDefinitionError("invalid_json", str(exc)) from exc
    return PlayerDefinition.from_dict(parsed)


# {
#   "責務": "PlayerDefinitionの登録・参照・原子的ファイル保存を管理する。",
#   "フィールド": {"_definitions": "profile_idをキーにしたPlayerDefinition辞書"}
# }
class PlayerDefinitionStore:
    # {
    #   "責務": "空のStoreを初期化する。",
    #   "処理": ["保持辞書を初期化する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self._definitions: dict[str, PlayerDefinition] = {}

    # {
    #   "責務": "PlayerDefinitionを登録または新しいversionで更新する。",
    #   "処理": ["既存より低い・同じversionは拒否して保存する"],
    #   "引数": {"definition": "登録するPlayerDefinition"},
    #   "戻り値": [],
    #   "エラー": {"PlayerDefinitionError": "versionが単調増加でない"}
    # }
    def register(self, definition: PlayerDefinition) -> None:
        existing = self._definitions.get(definition.profile_id)
        if existing is not None and definition.version <= existing.version:
            raise PlayerDefinitionError(
                "stale_version",
                f"{definition.profile_id}: {definition.version} <= {existing.version}",
            )
        self._definitions[definition.profile_id] = definition

    # {
    #   "責務": "profile_idに対応する定義を取得する。",
    #   "処理": ["辞書から返す（無ければNone）"],
    #   "引数": {"profile_id": "検索するID"},
    #   "戻り値": {"PlayerDefinition|None": "見つかれば定義"}
    # }
    def get(self, profile_id: str) -> PlayerDefinition | None:
        return self._definitions.get(profile_id)

    # {
    #   "責務": "登録済み定義の一覧をID順で返す。",
    #   "処理": ["profile_idでソートしたtupleを返す"],
    #   "引数": [],
    #   "戻り値": {"tuple": "PlayerDefinitionの列"}
    # }
    def list_all(self) -> tuple[PlayerDefinition, ...]:
        return tuple(self._definitions[k] for k in sorted(self._definitions))

    # {
    #   "責務": "指定定義をファイルへ原子的に書き出す。",
    #   "処理": ["一時ファイルへ書いてreplaceで置き換える"],
    #   "引数": {"profile_id": "対象ID", "path": "出力先パス"},
    #   "戻り値": [],
    #   "エラー": {"PlayerDefinitionError": "未登録ID"}
    # }
    def export_to_file(self, profile_id: str, path: Path) -> None:
        definition = self._definitions.get(profile_id)
        if definition is None:
            raise PlayerDefinitionError("not_found", f"unknown profile: {profile_id}")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(export_player_definition_json(definition), encoding="utf-8")
        tmp.replace(path)

    # {
    #   "責務": "ファイルから定義を読み込み検証して登録する。",
    #   "処理": ["JSONを読みimport_player_definition_jsonとregisterを呼ぶ"],
    #   "引数": {"path": "入力ファイルパス"},
    #   "戻り値": {"PlayerDefinition": "登録した定義"}
    # }
    def import_from_file(self, path: Path) -> PlayerDefinition:
        definition = import_player_definition_json(path.read_text(encoding="utf-8"))
        self.register(definition)
        return definition
