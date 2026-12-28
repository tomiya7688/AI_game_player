"""Capability-aware selection of the decision provider for one session (Issue #498)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from ai_game_player.model_call_record import selection_facts
from ai_game_player.provider import OllamaProvider, RuleProvider
from ai_game_player.remote_transmission import is_remote_endpoint
from ai_game_player.runtime.composition import (
    CompositionResolver,
    ResolutionError,
    ResolutionFailure,
)
from ai_game_player.runtime.manifest import (
    CapabilityManifest,
    CapabilityManifestRegistry,
)
from ai_game_player.runtime_log import RuntimeLog

DECISION_CAPABILITY = "decision.choose"
OUTCOME_CAPABILITY = "decision.outcome"

# 理由: 記録の失敗を警告logへ残すため、モジュール専用のloggerを使う。
_LOGGER = logging.getLogger(__name__)


# {
#   "責務": {"DecisionProviderEntry": "判断Provider 1件の登録内容を保持する。"},
#   "フィールド": {"name": "GUIと設定で使う名前", "manifest": "Capability Manifest", "factory": "model と endpoint からProviderを作る関数", "remote": "外部送信を伴うか。endpointで決まる場合は判定関数。未指定は伴うとみなす"}
# }
@dataclass(frozen=True)
class DecisionProviderEntry:
    name: str
    manifest: CapabilityManifest
    factory: Callable[[str, str], Any]
    remote: bool | Callable[[str], bool] = True

    # {
    #   "責務": "指定endpointで使うと外部送信になるかを返す。",
    #   "処理": ["判定関数ならendpointを渡し、真偽値ならそのまま返す"],
    #   "引数": {"endpoint": "接続先"},
    #   "戻り値": {"bool": "remoteならTrue"}
    # }
    def is_remote(self, endpoint: str) -> bool:
        return self.remote(endpoint) if callable(self.remote) else self.remote


# {
#   "責務": {"ProviderResolution": "Providerの選択結果と理由を保持する。"},
#   "フィールド": {"requested": "要求された名前", "manifest_id": "選んだManifest ID", "provider": "初期化済みProvider", "degraded": "代替や機能低下の有無", "reasons": "使わなかった候補と理由", "elapsed_ms": "解決の所要時間"}
# }
@dataclass(frozen=True)
class ProviderResolution:
    requested: str
    manifest_id: str
    provider: Any
    degraded: bool
    reasons: tuple[ResolutionFailure, ...]
    elapsed_ms: float


# {
#   "責務": {"ProviderUnavailableError": "利用できるProviderがないことを理由つきで伝える。"},
#   "フィールド": {"requested": "要求された名前", "reasons": "候補ごとの理由"}
# }
class ProviderUnavailableError(LookupError):
    # {
    #   "責務": "理由を保持し、利用者が読める文面を作る。",
    #   "処理": ["候補ごとの理由を1行に連結する"],
    #   "引数": {"requested": "要求された名前", "reasons": "候補ごとの理由"},
    #   "戻り値": []
    # }
    def __init__(self, requested: str, reasons: tuple[ResolutionFailure, ...]) -> None:
        detail = "; ".join(f"{item.manifest_id}: {item.reason}" for item in reasons)
        super().__init__(f"Decision provider unavailable: {requested} ({detail})")
        self.requested = requested
        self.reasons = reasons


# {
#   "責務": {"DecisionProviderCatalog": "判断Providerの登録と無効化を管理し、CompositionResolverで選択する。"},
#   "フィールド": {"_entries": "名前ごとの登録（登録順が表示順）", "_disabled": "無効化した名前", "_allow_remote_fallback": "remoteへの代替を利用者が許可したか"}
# }
class DecisionProviderCatalog:
    # {
    #   "責務": "登録を受け取って初期化する。",
    #   "処理": ["各登録を重複検査して追加する"],
    #   "引数": {"entries": "初期登録", "allow_remote_fallback": "remoteへの代替の許可。既定は不許可"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        entries: Iterable[DecisionProviderEntry] = (),
        *,
        allow_remote_fallback: bool = False,
    ) -> None:
        self._entries: dict[str, DecisionProviderEntry] = {}
        self._disabled: set[str] = set()
        self._allow_remote_fallback = allow_remote_fallback
        for item in entries:
            self.register(item)

    # {
    #   "責務": "Providerを1件登録する。",
    #   "処理": ["名前とManifest IDの重複を拒否して追加する"],
    #   "引数": {"item": "登録内容"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "名前かManifest IDが登録済み"}
    # }
    def register(self, item: DecisionProviderEntry) -> None:
        if item.name in self._entries or any(
            other.manifest.manifest_id == item.manifest.manifest_id
            for other in self._entries.values()
        ):
            raise ValueError(f"decision provider already registered: {item.name}")
        self._entries[item.name] = item

    # {
    #   "責務": "登録名のManifest IDを返す（#627の記録用）。",
    #   "処理": ["登録を確認してIDを返す"],
    #   "引数": {"name": "登録名"},
    #   "戻り値": {"str": "Manifest ID"}
    # }
    def manifest_id(self, name: str) -> str:
        return self._entry(name).manifest.manifest_id

    # {
    #   "責務": "登録Manifestが宣言する能力を返す（#627の記録用）。",
    #   "処理": ["Manifest IDが一致する登録を探す"],
    #   "引数": {"manifest_id": "Manifest ID"},
    #   "戻り値": {"frozenset": "宣言能力。未登録なら空"}
    # }
    def capabilities(self, manifest_id: str) -> frozenset[str]:
        for item in self._entries.values():
            if item.manifest.manifest_id == manifest_id:
                return item.manifest.capabilities
        return frozenset()

    # {
    #   "責務": "Providerを無効化する。",
    #   "処理": ["登録を確認して無効の集合へ加える"],
    #   "引数": {"name": "登録名"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "未登録"}
    # }
    def disable(self, name: str) -> None:
        self._entry(name)
        self._disabled.add(name)

    # {
    #   "責務": "無効化を解除する。",
    #   "処理": ["登録を確認して無効の集合から除く"],
    #   "引数": {"name": "登録名"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "未登録"}
    # }
    def enable(self, name: str) -> None:
        self._entry(name)
        self._disabled.discard(name)

    # {
    #   "責務": "選択できるProvider名を返す。",
    #   "処理": ["無効化した名前を除き登録順に並べる"],
    #   "引数": {},
    #   "戻り値": {"tuple[str, ...]": "表示名"}
    # }
    def names(self) -> tuple[str, ...]:
        return tuple(name for name in self._entries if name not in self._disabled)

    # {
    #   "責務": "名前のProviderがCapabilityを宣言しているかを返す。",
    #   "処理": ["未登録はFalseにする"],
    #   "引数": {"name": "登録名", "capability": "Capability"},
    #   "戻り値": {"bool": "宣言していればTrue"}
    # }
    def supports(self, name: str, capability: str) -> bool:
        item = self._entries.get(name)
        return item is not None and capability in item.manifest.capabilities

    # {
    #   "責務": "選んだProviderと宣言された代替先だけから、利用できるProviderを初期化する。",
    #   "処理": ["代替の列を作り、許可のないremoteを除く", "列だけを持つregistryでCompositionResolverを実行する", "代替がなく生成関数が失敗した場合は元の例外を送出する"],
    #   "引数": {"name": "登録名", "model": "モデル名", "endpoint": "接続先", "capability": "必要なCapability"},
    #   "戻り値": {"ProviderResolution": "選択結果。Providerの解放は呼び出し側が行う"},
    #   "エラー": {"ValueError": "未登録の名前や代替先", "ProviderUnavailableError": "利用できる候補がない"}
    # }
    def resolve(
        self,
        name: str,
        model: str,
        endpoint: str,
        *,
        capability: str = DECISION_CAPABILITY,
    ) -> ProviderResolution:
        started = time.perf_counter()
        requested = self._entry(name)
        chain, skipped = self._chain(requested, endpoint, capability)
        errors: list[Exception] = []
        registry = CapabilityManifestRegistry()
        factories: dict[str, Callable[[], Any]] = {}
        for index, item in enumerate(chain):
            following = chain[index + 1 :]
            registry.register(
                replace(
                    item.manifest,
                    fallback_manifest_id=following[0].manifest.manifest_id
                    if following
                    else None,
                )
            )
            factories[item.manifest.manifest_id] = self._factory(
                item, model, endpoint, errors
            )
        if not chain:
            raise ProviderUnavailableError(name, tuple(skipped))
        resolver = CompositionResolver(
            registry, factories, default_health_check=lambda _provider: True
        )
        try:
            feature = resolver.resolve(
                capability, preferred_manifest_id=chain[0].manifest.manifest_id
            )
        except ResolutionError as error:
            if errors and len(chain) == 1 and not skipped:
                raise errors[0]
            raise ProviderUnavailableError(name, (*skipped, *error.failures)) from error
        selected = feature.manifest.manifest_id
        replaced = selected != requested.manifest.manifest_id
        resolution = ProviderResolution(
            requested=name,
            manifest_id=selected,
            provider=feature.provider,
            degraded=feature.degraded or replaced,
            reasons=(*skipped, *feature.reasons) if replaced else feature.reasons,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )
        _attach_model_call_selection(feature.provider, resolution, self)
        return resolution

    # {
    #   "責務": "名前から登録を取り出す。",
    #   "処理": ["未登録なら従来と同じ文面で失敗する"],
    #   "引数": {"name": "登録名"},
    #   "戻り値": {"DecisionProviderEntry": "登録内容"},
    #   "エラー": {"ValueError": "未登録"}
    # }
    def _entry(self, name: str) -> DecisionProviderEntry:
        item = self._entries.get(name)
        if item is None:
            raise ValueError(f"Unsupported decision provider: {name}")
        return item

    # {
    #   "責務": "要求された登録から代替の列を作る。",
    #   "処理": ["宣言された代替先を順にたどる", "Capabilityがない候補と許可のないremoteの代替先を除く"],
    #   "引数": {"requested": "要求された登録", "endpoint": "接続先", "capability": "必要なCapability"},
    #   "戻り値": {"tuple": "使える列と、除いた候補の理由"},
    #   "エラー": {"ValueError": "代替先が未登録"}
    # }
    def _chain(
        self, requested: DecisionProviderEntry, endpoint: str, capability: str
    ) -> tuple[list[DecisionProviderEntry], list[ResolutionFailure]]:
        by_id = {item.manifest.manifest_id: item for item in self._entries.values()}
        chain: list[DecisionProviderEntry] = []
        skipped: list[ResolutionFailure] = []
        visited: set[str] = set()
        current: DecisionProviderEntry | None = requested
        while current is not None and current.manifest.manifest_id not in visited:
            manifest_id = current.manifest.manifest_id
            visited.add(manifest_id)
            if capability not in current.manifest.capabilities:
                skipped.append(ResolutionFailure(manifest_id, "capability missing"))
            elif (
                current is not requested
                and not self._allow_remote_fallback
                and current.is_remote(endpoint)
            ):
                skipped.append(
                    ResolutionFailure(manifest_id, "remote fallback is not permitted")
                )
            else:
                chain.append(current)
            fallback_id = current.manifest.fallback_manifest_id
            if fallback_id is not None and fallback_id not in by_id:
                raise ValueError(f"fallback provider not registered: {fallback_id}")
            current = by_id.get(fallback_id) if fallback_id is not None else None
        return chain, skipped

    # {
    #   "責務": "Resolver向けの引数なし生成関数を作る。",
    #   "処理": ["無効化された登録は生成せず失敗させる", "生成関数の例外を記録して送出する"],
    #   "引数": {"item": "登録内容", "model": "モデル名", "endpoint": "接続先", "errors": "元の例外の記録先"},
    #   "戻り値": {"Callable": "Providerを作る関数"}
    # }
    def _factory(
        self,
        item: DecisionProviderEntry,
        model: str,
        endpoint: str,
        errors: list[Exception],
    ) -> Callable[[], Any]:
        def create() -> Any:
            if item.name in self._disabled:
                raise RuntimeError("provider is disabled")
            try:
                return item.factory(model, endpoint)
            except Exception as error:
                errors.append(error)
                raise

        return create


# {
#   "責務": "解決したProviderへ、呼び出し記録用の選択の事実を付ける（#627）",
#   "処理": ["選んだManifestの宣言能力と代替理由の分類を付ける", "付けられないProviderは付けず、表示側で未確認にする"],
#   "引数": {"provider": "解決したProvider", "resolution": "選択結果", "catalog": "登録"},
#   "戻り値": []
# }
def _attach_model_call_selection(
    provider: Any,
    resolution: ProviderResolution,
    catalog: DecisionProviderCatalog,
) -> None:
    try:
        provider.model_call_selection = selection_facts(
            resolution.requested,
            resolution.manifest_id,
            catalog.manifest_id(resolution.requested),
            catalog.capabilities(resolution.manifest_id),
            resolution.degraded,
            resolution.reasons,
        )
    except Exception as error:
        # 記録用の属性はSession開始の必須条件にしない。型名だけを残して未確認で続ける
        _LOGGER.warning(
            "model call selection was not attached error=%s", type(error).__name__
        )


# {
#   "責務": "組み込みの判断Providerを登録したcatalogを作る。",
#   "処理": ["ローカル規則とOllamaをGUIの従来の名前で、代替先なしで登録する"],
#   "引数": {},
#   "戻り値": {"DecisionProviderCatalog": "標準の登録"}
# }
def default_catalog() -> DecisionProviderCatalog:
    return DecisionProviderCatalog(
        (
            DecisionProviderEntry(
                "ローカル規則",
                CapabilityManifest(
                    manifest_id="decision.rule",
                    capabilities=frozenset({DECISION_CAPABILITY}),
                    config_namespace="providers.decision.rule",
                ),
                lambda _model, _endpoint: RuleProvider(),
                remote=False,
            ),
            DecisionProviderEntry(
                "Ollama",
                CapabilityManifest(
                    manifest_id="decision.ollama",
                    capabilities=frozenset({DECISION_CAPABILITY, OUTCOME_CAPABILITY}),
                    config_namespace="providers.decision.ollama",
                ),
                lambda model, endpoint: OllamaProvider(model, endpoint),
                remote=is_remote_endpoint,
            ),
        )
    )


# {
#   "責務": "従来の名前別factory辞書を登録へ変換する。",
#   "処理": ["組み込みと同じ名前はそのManifestとremote区分を使う", "ほかの名前には汎用のManifestを割り当て、remoteとみなす"],
#   "引数": {"factories": "Provider名別の生成関数"},
#   "戻り値": {"DecisionProviderCatalog": "渡された名前だけを持つ登録"}
# }
def catalog_from_factories(
    factories: Mapping[str, Callable[[str, str], Any]],
) -> DecisionProviderCatalog:
    builtin = default_catalog()._entries
    catalog = DecisionProviderCatalog()
    for index, (name, factory) in enumerate(factories.items()):
        known = builtin.get(name)
        manifest = (
            known.manifest
            if known is not None
            else CapabilityManifest(
                manifest_id=f"decision.injected_{index}",
                capabilities=frozenset({DECISION_CAPABILITY}),
                config_namespace=f"providers.decision.injected_{index}",
            )
        )
        remote = known.remote if known is not None else True
        catalog.register(DecisionProviderEntry(name, manifest, factory, remote=remote))
    return catalog


# {
#   "責務": "代替や機能低下があった選択結果をRuntimeLogへ残す。",
#   "処理": ["要求どおりの選択は記録しない（従来の記録の列を変えない）", "選択と非選択の理由、所要時間を記録する", "記録の失敗はOSErrorとRuntimeErrorだけを捕捉し、例外型名だけを警告logに残す（パス・メッセージは出さない）", "選択結果は記録の成否によらず呼び出し元へ返す"],
#   "引数": {"runtime_log": "記録先。Noneなら何もしない", "resolution": "選択結果"},
#   "戻り値": [],
#   "エラー": {"OSError・RuntimeError以外": "想定外の失敗なので呼び出し元へそのまま伝える"}
# }
def record_resolution(
    runtime_log: RuntimeLog | None, resolution: ProviderResolution
) -> None:
    if runtime_log is None or not (resolution.degraded or resolution.reasons):
        return
    try:
        runtime_log.write(
            "provider_resolution",
            context={
                "requested": resolution.requested,
                "selected": resolution.manifest_id,
                "degraded": resolution.degraded,
                "reasons": [
                    {"manifest_id": item.manifest_id, "reason": item.reason}
                    for item in resolution.reasons
                ],
                "elapsed_ms": round(resolution.elapsed_ms, 3),
            },
        )
    except (OSError, RuntimeError) as error:
        # 理由: RuntimeLog.writeは保存先の失敗をOSErrorかRuntimeErrorで伝える。OSErrorの文言には保存先のパスが含まれるため、型名だけを残す。
        _LOGGER.warning(
            "provider resolution was not recorded error=%s", type(error).__name__
        )
