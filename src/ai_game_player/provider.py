import json
from dataclasses import replace
from urllib.request import Request, urlopen

from ai_game_player.decision_context import DecisionContext
from ai_game_player.models import ActionCandidate, ActionDecision, ScreenObservation
from ai_game_player.no_allowed_candidates_error import NoAllowedCandidatesError
from ai_game_player.remote_transmission import (
    RemoteTransmissionGate,
    default_gate,
    is_remote_endpoint,
)


# {
#   "責務": "サービス応答が申告するモデル名を取り出す。申告がなければ推測しない（#627）",
#   "処理": ["JSONの最上位のmodelが空でない文字列の時だけ返す"],
#   "引数": {"body": "応答本文"},
#   "戻り値": {"str | None": "申告されたモデル名"}
# }
def _served_model(body: bytes) -> str | None:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    model = payload.get("model") if isinstance(payload, dict) else None
    return model if isinstance(model, str) and model else None


# {
#   責務: [
#     RuleProvider: 外部通信なしで許可候補を規則に従って選び、必要なら画面参照を添えて返す
#   ]
#   処理: [
#     1: 旧形式では認識確信度が最も高い候補を選ぶ
#     2: 判断材料を受け取る形式では、目的寄与・予測確信度・認識確信度の順で候補を比較する
#     3: 判断材料を受け取る形式では、回答を元の画面と状態へ結び付けるIDも返す
#     4: ゲーム画面の成功・失敗・進行状態は別の規則評価器へ委ねる
#   ]
# }
class RuleProvider:
    # {
    #   "責務": "呼び出し記録用の識別を返す。モデルを使わない規則であることを示す（#627）",
    #   "処理": ["固定の辞書を返す"],
    #   "引数": [],
    #   "戻り値": {"dict": "Provider名・区分・入力形式・送信範囲"}
    # }
    def describe_model_call(self) -> dict[str, object]:
        return {
            "provider": "rule",
            "uses_model": False,
            "destination": "in_process",
            "input_format": "structured_state",
            "sent_scope": "送信なし",
        }

    def assess_outcome(
        self, observation: ScreenObservation, previous: ScreenObservation | None = None
    ):
        from ai_game_player.outcome import OutcomeEvaluator

        return OutcomeEvaluator().assess(observation)

    def choose(
        self,
        candidates: list[ActionCandidate],
        observation: ScreenObservation | None = None,
        purpose: str = "",
        personality: str = "",
    ) -> ActionDecision:
        if not candidates:
            raise ValueError("許可された操作候補がありません")
        candidate = max(candidates, key=lambda value: value.confidence)
        return ActionDecision(
            candidate.action_id, "信頼度が最も高い安全な候補", "local_rule"
        )

    # {
    #   "責務": "DecisionContextの許可候補を、固定した投影と評価を反映して1件選ぶ。",
    #   "処理": ["許可候補が無ければ中止する", "Knowledgeが適用状態か、マクロ判断の合成値があればBaselineの採点を使う", "評価があればBaselineの採点を使う", "それ以外はutilityと確信度で選ぶ"],
    #   "引数": {"context": "許可状態と評価値を含む判断材料", "personality": "共通API互換用"},
    #   "戻り値": {"ActionDecision": "選択候補・理由・画面参照。実行前に別の検証器へ渡す"},
    #   "エラー": {"NoAllowedCandidatesError": "候補自体が空", "ValueError": "候補はあるが全件が実行不許可"}
    # }
    def choose_context(
        self, context: DecisionContext, personality: str = ""
    ) -> ActionDecision:
        allowed = [candidate for candidate in context.candidates if candidate.allowed]
        if not allowed:
            if context.candidates:
                raise ValueError("許可された操作候補がありません")
            raise NoAllowedCandidatesError("許可された操作候補がありません")
        scores = None
        knowledge_version = None
        evaluation_version = None
        has_evaluation = context.evaluation_projection is not None and any(
            quality.available
            for quality in context.evaluation_projection.candidate_qualities(
                context.snapshot_id
            ).values()
        )
        if context.knowledge_projection is not None:
            projection = context.knowledge_projection.to_dict()
            if (
                projection.get("status") == "applied" and projection.get("priors")
            ) or context.knowledge_projection.effective_priors:
                from ai_game_player.baseline_provider import BaselineDecisionProvider

                scored = BaselineDecisionProvider().decide(context)
                scores = scored.score_by_action
                allowed = [
                    candidate for candidate in allowed if candidate.action_id in scores
                ]
                knowledge_version = scored.knowledge_snapshot_version
        if has_evaluation and context.evaluation_projection is not None:
            from ai_game_player.baseline_provider import BaselineDecisionProvider

            scored = BaselineDecisionProvider().decide(context)
            scores = scored.score_by_action
            allowed = [
                candidate for candidate in allowed if candidate.action_id in scores
            ]
            knowledge_version = scored.knowledge_snapshot_version
            evaluation_version = context.evaluation_projection.to_dict()["profile"][
                "version"
            ]
        candidate = max(
            allowed,
            key=lambda value: (
                scores[value.action_id] if scores is not None else value.utility_score,
                value.utility_confidence,
                value.recognition_confidence,
                value.action_id,
            ),
        )
        reason = f"utility={candidate.utility_score:.3f}, confidence={candidate.utility_confidence:.3f}"
        if knowledge_version is not None:
            reason += f"; soft-knowledge={knowledge_version}"
        if evaluation_version is not None:
            reason += f"; evaluation={evaluation_version}"
        if "repetition" in {entry.evaluator for entry in candidate.evaluations}:
            reason += "; repetition-aware"
        return ActionDecision(
            candidate.action_id,
            reason,
            "local_rule_context",
            context.snapshot_id,
            str(context.state.get("screen_id", "")),
            str(context.state.get("signature", "")),
        )


# {
#   責務: [
#     OllamaProvider: ローカルOllamaサーバーへ画面判断や結果評価を要求し、検証前の応答を呼び出し元へ返す
#   ]
#   フィールド: [
#     model: Ollamaへ指定するモデル名。どのモデルの回答か記録するためにも使う
#     endpoint: OllamaサーバーのHTTP接続先。末尾のスラッシュは初期化時に取り除く
#     timeout: HTTP応答を待つ秒数。この時間を超えた通信は失敗として扱う
#     gate: 外部宛ての送信直前に同意と内容を検査する関門。未指定はプロセス共有の既定
#   ]
#   処理: [
#     1: 画面・目標・許可候補をJSONにしてOllamaの生成APIへ送る
#     2: 判断材料形式では、提示された画面と状態を回答へそのまま含めるよう要求する
#     3: 回答は検証前の値として保持し、形式・画面参照・候補の検査はDecisionVerifierへ委ねる
#     4: 低確信の操作結果評価にも同じサーバーを使い、その評価値はOutcomeDetectorが他の根拠と統合する
#   ]
# }
class OllamaProvider:
    @staticmethod
    def list_models(
        endpoint: str = "http://127.0.0.1:11434", timeout: int = 5
    ) -> list[str]:
        request = Request(endpoint.rstrip("/") + "/api/tags", method="GET")
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            models = payload.get("models", [])
            if not isinstance(models, list):
                raise ValueError("Ollama models must be an array")
            return [
                str(item["name"])
                for item in models
                if isinstance(item, dict) and item.get("name")
            ]
        except Exception as exc:
            raise RuntimeError(f"Ollamaモデル一覧を取得できません: {exc}") from exc

    def __init__(
        self,
        model: str,
        endpoint: str = "http://127.0.0.1:11434",
        timeout: int = 120,
        gate: RemoteTransmissionGate | None = None,
    ):
        self.model = model
        self.endpoint = endpoint.rstrip("/")
        self.timeout = timeout
        self.gate = gate
        # 直近の判断要求の送出・応答の証拠（#627）。呼び出し記録だけが読む
        self.last_call_evidence: dict[str, object] | None = None

    # {
    #   "責務": "呼び出し記録用の静的な識別を返す。接続先URLは含めない（#627）",
    #   "処理": ["接続先を端末内か外部かの区分にする", "送る情報の範囲を固定の文言で示す"],
    #   "引数": [],
    #   "戻り値": {"dict": "Provider名・設定モデル・区分・入力形式・送信範囲"}
    # }
    def describe_model_call(self) -> dict[str, object]:
        return {
            "provider": "ollama",
            "uses_model": True,
            "configured_model": self.model,
            "destination": "remote" if is_remote_endpoint(self.endpoint) else "local",
            "input_format": "structured_state_json",
            "sent_scope": "画面由来の構造化情報・候補・目的（画像なし）",
        }

    # {
    #   "責務": "送信直前に関門を通し、送ってよい内容だけを返す",
    #   "処理": ["指定の関門、無ければ共有の既定で検査する"],
    #   "引数": {"site": "inventoryの送信箇所名", "context": "送る予定の辞書", "request_key": "同じ依頼の再試行を示すキー"},
    #   "戻り値": {"context": "実際に送る辞書"},
    #   "エラー": {"RemoteTransmissionDenied": "外部宛てで送ってはいけない"}
    # }
    def _authorized(
        self,
        site: str,
        context: dict[str, object],
        request_key: str | None = None,
    ) -> dict[str, object]:
        gate = self.gate or default_gate()
        return gate.authorize(
            f"ai_game_player.provider:OllamaProvider.{site}",
            self.endpoint,
            context,
            request_key,
        )

    def assess_outcome(
        self, observation: ScreenObservation, previous: ScreenObservation | None = None
    ):
        from ai_game_player.outcome import OutcomeAssessment

        context = {
            "instruction": "画面状態を評価し、status(confidence,reason)をJSONで返す",
            "observation": observation.to_dict(),
            "previous": previous.to_dict() if previous else {},
        }
        context = self._authorized("assess_outcome", context)
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "prompt": json.dumps(context, ensure_ascii=False),
        }
        request = Request(
            self.endpoint + "/api/generate",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                parsed = json.loads(
                    json.loads(response.read().decode("utf-8"))["response"]
                )
            status = str(parsed["status"]).lower()
            if status not in {"success", "failure", "ongoing", "unknown"}:
                raise ValueError("invalid outcome status")
            confidence = float(parsed.get("confidence", 0.0))
            if not 0 <= confidence <= 1:
                raise ValueError("invalid outcome confidence")
            return OutcomeAssessment(status, confidence, str(parsed.get("reason", "")))
        except Exception as exc:
            raise RuntimeError(f"Ollama状態評価を解釈できません: {exc}") from exc

    # {
    #   責務: [
    #     choose: 従来形式の候補一覧をOllamaへ提示し、一覧内から選んだ回答を受け取る
    #   ]
    #   処理: [
    #     1: 選択肢が空なら要求を送らずに失敗させる
    #     2: 画面、達成目的、応答方針、許可候補をOllama要求へ含める
    #     3: 返答の候補IDが一覧内にあることと、理由が文字列であることを確かめる
    #     4: 理由が未指定なら空文字列として扱い、より厳密な形式検査は後段へ残す
    #   ]
    #   引数: [
    #     candidates: Ollamaに提示する実行許可済みの操作候補一覧
    #     observation: 候補を検出した画面。未指定なら画面情報なしで要求する
    #     purpose: Ollamaに伝える今回のゲーム内達成目的
    #     personality: Ollamaに伝える任意の応答方針
    #   ]
    #   戻り値: [
    #     ActionDecision: 選択候補と理由を含む応答。旧形式のため画面参照は別処理で補う
    #   ]
    #   エラー: [
    #     ValueError: 候補が空、応答IDが許可一覧にない、または判断理由が文字列でない場合
    #   ]
    # }
    def choose(
        self,
        candidates: list[ActionCandidate],
        observation: ScreenObservation | None = None,
        purpose: str = "",
        personality: str = "",
    ) -> ActionDecision:
        if not candidates:
            raise ValueError("許可された操作候補がありません")
        context = {
            "instruction": "許可候補から1つ選び、action_idとreasonをJSONで返す",
            "personality": personality,
            "purpose": purpose,
            "observation": observation.to_dict() if observation else {},
            "allowed_actions": [candidate.to_dict() for candidate in candidates],
        }
        decision = self._request_decision(context)
        allowed_action_ids = {candidate.action_id for candidate in candidates}
        if (
            not isinstance(decision.action_id, str)
            or decision.action_id not in allowed_action_ids
        ):
            raise ValueError("Ollamaが許可候補外の操作を選択しました")
        validation_error_codes = (decision.validation_error or "").split(";")
        if "invalid_decision_reason_type" in validation_error_codes:
            raise ValueError("Ollamaの判断理由が文字列ではありません")
        if decision.reason is None:
            decision = replace(decision, reason="")
        elif not isinstance(decision.reason, str):
            raise ValueError("Ollamaの判断理由が文字列ではありません")
        return decision

    # {
    #   責務: [
    #     choose_context: 現在の判断材料をOllamaへ渡し、画面参照を含む未検証の回答を受け取る
    #   ]
    #   処理: [
    #     1: 許可候補が空ならモデルへ要求せず失敗させる
    #     2: 候補・現在状態・目標と、回答へ含めるべき参照値を要求へまとめる
    #     3: Ollamaの出力を許可済みだとはみなさず、形式検査前の判断値として返す
    #   ]
    #   引数: [
    #     context: 現在画面、許可候補、目標、過去の操作結果を含む判断材料
    #     personality: Ollamaに伝える任意の応答方針
    #   ]
    #   戻り値: [
    #     ActionDecision: 候補選択と画面参照を含む未検証の回答。実行前に別の検証器へ渡す
    #   ]
    #   エラー: [
    #     ValueError: 判断材料に許可候補が1件もない場合
    #   ]
    # }
    def choose_context(
        self, context: DecisionContext, personality: str = ""
    ) -> ActionDecision:
        if not context.allowed_action_ids:
            raise ValueError("許可された操作候補がありません")
        prompt_context = {
            "instruction": "Decision Contextを根拠にallowed_action_idsから1つ選び、action_id、reason、snapshot_id、screen_id、state_signatureをJSONで返す。参照値は入力をそのままコピーする",
            "personality": personality,
            "decision_context": context.to_dict(),
        }
        return self._request_decision(prompt_context)

    # {
    #   責務: [
    #     _request_decision: 判断用JSONをOllamaへ送り、形式不備も含めた未信頼の回答を後段へ渡す
    #   ]
    #   処理: [
    #     1: 指定モデル名と判断材料を含むJSON要求を作る
    #     2: HTTP応答を読み、外側と内側のJSON構造を解析する
    #     3: 正常な文字列へ無理に変換せず、元の値と形式不備をActionDecisionへ保持する
    #   ]
    #   引数: [
    #     context: 画面・候補・目的を含む、Ollamaの判断要求に含める辞書
    #   ]
    #   戻り値: [
    #     ActionDecision: パーサーが読み取った回答。壊れたJSONはvalidation_error付きで返す
    #   ]
    #   エラー: [
    #     RuntimeError: サーバーへの接続または応答受信に失敗した場合。JSON形式不備は検証器へ渡す
    #   ]
    # }
    def _request_decision(self, context: dict[str, object]) -> ActionDecision:
        decision_context = context.get("decision_context")
        request_key = (
            str(decision_context.get("snapshot_id"))
            if isinstance(decision_context, dict)
            else None
        )
        context = self._authorized("_request_decision", context, request_key)
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "prompt": json.dumps(context, ensure_ascii=False),
        }
        request = Request(
            self.endpoint + "/api/generate",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        self.last_call_evidence = {"responded": False, "served_model": None}
        try:
            with urlopen(request, timeout=self.timeout) as response:
                response_body = response.read()
        except Exception as exc:
            raise RuntimeError(f"Ollamaへ判断を要求できません: {exc}") from exc
        self.last_call_evidence = {
            "responded": True,
            "served_model": _served_model(response_body),
        }

        # JSON構文や必須のresponse項目が壊れていても、通信障害と区別できるよう検証器向けの失敗値にする。
        try:
            response_payload = json.loads(response_body.decode("utf-8"))
            if not isinstance(response_payload, dict) or not isinstance(
                response_payload.get("response"), str
            ):
                raise ValueError("Ollama response must contain a string response field")
            parsed = json.loads(response_payload["response"])
            if not isinstance(parsed, dict):
                raise ValueError("Ollama decision response must be an object")
        except (UnicodeDecodeError, TypeError, ValueError) as exc:
            return ActionDecision(
                "",
                "",
                f"ollama:{self.model}",
                validation_error=f"invalid_decision_schema:{type(exc).__name__}",
            )

        # 数値などの不正型を文字列へ変えると誤って有効扱いされるため、値をそのまま検証器へ渡す。
        allowed_response_fields = {
            "action_id",
            "reason",
            "snapshot_id",
            "screen_id",
            "state_signature",
        }
        unexpected_fields = set(parsed).difference(allowed_response_fields)
        validation_errors = []
        if unexpected_fields:
            validation_errors.append(
                "unexpected_decision_fields:"
                + ",".join(sorted(str(name) for name in unexpected_fields))
            )
        if "reason" in parsed and not isinstance(parsed["reason"], str):
            validation_errors.append("invalid_decision_reason_type")
        validation_error = ";".join(validation_errors) or None
        return ActionDecision(
            parsed.get("action_id"),
            parsed.get("reason"),
            f"ollama:{self.model}",
            parsed.get("snapshot_id"),
            parsed.get("screen_id"),
            parsed.get("state_signature"),
            validation_error,
        )
