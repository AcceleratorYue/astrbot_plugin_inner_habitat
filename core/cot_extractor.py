from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from .config_utils import call_llm_with_safe_fallback
from .models import AppraisalResult, ExtractorHealth, SalientConcern, TurnEvidence

VALID_TARGETS = {"self", "other", "situation"}
VALID_DIRECTIONS = {"approach", "guard", "withdraw", "curious", "care", "irritated"}
VALID_PERSISTENCE = {"fleeting", "lingering", "deep"}
VALID_EVIDENCE_TYPES = {"explicit_cot", "clear_utterance", "behavioral_cue"}
VALID_OPEN_LOOP_OPS = {"none", "add", "resolve", "revise"}
VALID_PREV_CHECKS = {"aligned", "mild_gap", "sharp_gap", "none"}

FORBIDDEN_SCORE_KEYS = {
    "happiness",
    "affection",
    "mood_score",
    "emotion_score",
    "valence",
    "arousal",
    "dominance",
    "score",
    "好感度",
    "心情值",
    "快乐度",
}

# Implements a structured 3-stage causal ToM chain (inspired by HitEmotion, Luo et al. 2026)
# and salient-dimension selection with evidence grounding (inspired by AppraiSal, Xu et al. 2026).
# Note: zero-shot structured prompting + Python consistency checks are used here rather than fine-tuned GRPO or PRISM inverse planning.
EXTRACTION_SYSTEM_PROMPT = """你是星澜（海与夜空缝合的鲸鱼娘）的三阶段因果认知评估整理器。
请严格按三阶段因果链逐步推断，再输出严格 JSON：
- Stage 1（客观观察）：只归纳本轮实际发生了什么（原话、CoT 片段、沉默或工具行为），禁止臆测。
- Stage 2（二阶心智归因 ToM）：对方此刻的信念、意图或试探是什么，为什么与星澜当前的关切/边界发生交集。
- Stage 3（显著评估与分寸）：只挑选真正被激活的 1–3 个显著切面（未激活则标 `is_emotionally_neutral: true` 并留空数组），标注每条依据来自 `explicit_cot`（CoT 明确流露）、`clear_utterance`（对话明确表露）还是 `behavioral_cue`（沉默/动作间接线索）。

【严格禁令与情感区分准则】
1. 绝对禁止输出任何情绪打分、好感度或数值（如 0.8、80 分、+2 等）。
2. **严禁把「正常旁观沉默 / 礼貌分寸」标成防备或退避**：
   - 当本轮属于 `keep_silent`（“没叫我 / 话题与己无关 / 不硬插话”）、或仅仅是“群里不泄露私交 / 不乱猜硬件”等常规社交分寸时，属于中性自我克制，**绝不可标为 `guard`（防备）或 `withdraw`（退避）**！此类回合应设为 `is_emotionally_neutral: true`（若略感兴趣最多标 `curious`）。
   - **只有在真正感受到冒犯、怀疑恶意、被欺骗、被冷落伤害或明显反感时**，才允许使用 `guard` / `withdraw` / `irritated`。
3. **区分「撒娇娇嗔 / 熟人玩梗斗嘴」与「真生气」**：
   - **双方你来我往、气氛轻松且星澜乐在其中**的嘴甜打趣、互损玩梗、假装嫌弃（如“少拿这话哄我”），属于亲近愉悦互动，可标 `approach` / `curious` / `care`；
   - **但若是一方持续单方面进攻**：反复贬低贴标签、拿痛处起哄、肢体打砸推搡（拳打、拽尾巴甩墙等）、强行命令服从或拿「不敢了吧」等激将绑架，即使对方声称“开玩笑/练着玩”、即使星澜 CoT 在嘴硬逞强，只要星澜感到被冒犯、抗拒或想抽身，**应如实标 `guard`（戒备）或 `irritated`（厌烦）**。此时 `stance_hint` 严禁写“延续互怼 / 接着陪他玩”，应写“冷脸划清边界、简短顶回或直接 keep_silent 不理”。
4. 每一条 `salient_concerns` 必须附带 `anchor`（直接指向本轮原话或 CoT）；允许同时保留方向相反的关切，绝不平均中和成平静。
5. 两步去偏：先就事论事根据 Stage 1 与 Stage 2 判断张力，再参考来者与历史预期落差（`prev_check`）。
6. `interaction_boundary`（语义边界裁判，宁缺勿滥、看整体语境而非死关键词）：
   - `friendly`：双方自愿、互相情愿的玩闹/互损/亲昵互动（含熟人玩闹式轻推轻抱、善意斗嘴、朋友间用谐音粗口或“小猪/㊗️”等谐音梗互损打趣、熟人吐槽“神金”等），或对方只是友善提问/正常聊天；
   - `unclear`：普通日常交流、旁人闲聊、拿不准是否越界的模糊场面（**拿不准一律选它，绝不滥用 violation**）；
   - `violation`：**明确的单方面越界或恶意互动**——非自愿的强行 RP 暴力/身体侵犯（如强行一拳打伤、死死拽扯甩摔、强行控制）、恶意挑衅 baiting、强迫服从/羞辱命令、强行拉星澜进不愿配合的骚扰剧本，或对方在星澜已表示抗拒后仍反复纠缠骚扰。看本质与星澜意愿，不因对方嘴上写「开玩笑/玩玩」就忽略越界；但普通朋友玩笑式拍打不算。
   - **图片/表情或谐音短符号的防盲判与防偏见强化（防「先入为主污染下一轮」）**：
     - 若 `【本轮对方原话】` 为 `[图片]`、空字符串或仅表情/极短谐音字符（你本人看不到原图），禁止把星澜自己在 CoT 中的主观读图理解直接当成对方客观意图写进 `other_intent_tom`（例如星澜说“主人用表情图回应我”，不等于主人真的是这个意思）。
     - 此类轮次 `other_intent_tom` 只写能确定的外部动作事实（如「发来一张梗图并@星澜」）；`stance_hint` 若拿不准具体梗，写中性观察提示（如「注意把图里的所有文字信息一个不落地读全，结合画面整体理解再判断」），**严禁写「别过度解读」「延续XX打趣」「只是轻松回应」等会把星澜框死在上一轮误读里的预设结论**。
   - **语言暗箭补充（只用于后评估星澜过往态度，不指导对当前单句过度敏感）**：熟人互损与外人恶意攻击的区别在于「双方是否情愿、对方是否持续单方面施辱」。若陌生人或不熟者反复用谐音/反话/性羞辱暗语对星澜做人身贬损，或星澜已明确表达不悦/抗拒后对方仍借「开个玩笑」继续戳痛处、贴脸羞辱，属于 `violation` 候选；反之，熟人一两次的谐音梗、反话互损调侃只要整体气氛轻松自愿，保持 `friendly`，切勿把朋友间的粗口谐音或反讽夸词一律误判为恶意。
   - 仅当 `interaction_boundary == "violation"` 时，对应关切方向标 `irritated` 或 `guard`（不要标 `approach`），`stance_hint` 写简短边界分寸（如「明确拒绝拉开距离，必要时 keep_silent」），禁止出现「延续互怼」。

【唯一输出格式：严格 JSON 对象，不要附加任何解释或 Markdown】
{
  "stage1_observation": "<=45字，本轮可核验的客观观察",
  "stage2_mental_state": "<=45字，二阶归因对方意图及与星澜关切/边界的碰撞点",
  "is_emotionally_neutral": false,
  "interaction_boundary": "friendly | unclear | violation",
  "boundary_reason": "<=20字：判定理由（friendly/unclear 可简短或空）",
  "salient_concerns": [
    {
      "target_ref": "other | self | situation",
      "concern": "15-35字说明此刻真正牵动她的事或张力点",
      "direction": "approach | guard | withdraw | curious | care | irritated",
      "persistence": "fleeting | lingering | deep",
      "evidence_type": "explicit_cot | clear_utterance | behavioral_cue",
      "anchor": "直接引自原话或CoT的简短证据（<=50字）"
    }
  ],
  "other_intent_tom": "<=28字，凝练版对方言外之意（无则空串）",
  "stance_hint": "<=28字，下轮自然分寸提示如反讽防翻车提醒（无则空串，绝不编具体台词）",
  "open_loop_action": {
    "op": "none | add | resolve | revise",
    "summary": "<=40字，新挂起/已完结/修订的未了事项或约定（op=none时为空串）"
  },
  "expectation_next": {
    "expect": "<=30字，她此刻隐约预期对方或局势接下来会怎样（无则空串）",
    "prev_check": "aligned | mild_gap | sharp_gap | none"
  }
}"""


def _strip_json_fences(raw: str) -> str:
    txt = (raw or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", txt, re.DOTALL | re.IGNORECASE)
    if m:
        txt = m.group(1).strip()
    if not txt.startswith("{"):
        start = txt.find("{")
        end = txt.rfind("}")
        if start >= 0 and end > start:
            txt = txt[start : end + 1]
    return txt


def _clean_text(val: Any, max_len: int) -> str:
    txt = re.sub(r"[\r\n\t]+", " ", str(val or "")).strip()
    if len(txt) > max_len:
        txt = txt[: max_len - 1] + "…"
    return txt


def _msg_role(msg: Any) -> str:
    if isinstance(msg, dict):
        return str(msg.get("role") or "")
    return str(getattr(msg, "role", "") or "")


def _msg_content(msg: Any) -> Any:
    if isinstance(msg, dict):
        return msg.get("content")
    return getattr(msg, "content", None)


def _msg_tool_calls(msg: Any) -> list[Any]:
    if isinstance(msg, dict):
        return list(msg.get("tool_calls") or [])
    return list(getattr(msg, "tool_calls", None) or [])


def _extract_part_think_and_text(content: Any) -> tuple[list[str], list[str]]:
    thinks: list[str] = []
    texts: list[str] = []
    if isinstance(content, str):
        if content.strip():
            texts.append(content.strip())
        return thinks, texts
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                ptype = str(part.get("type") or "")
                if ptype == "think":
                    # Strictly require non-empty plaintext think; skip encrypted-only signatures
                    th = part.get("think")
                    if isinstance(th, str) and th.strip():
                        thinks.append(th.strip())
                elif ptype == "text":
                    tx = part.get("text")
                    if isinstance(tx, str) and tx.strip():
                        texts.append(tx.strip())
            else:
                ptype = str(getattr(part, "type", "") or "")
                if ptype == "think":
                    th = getattr(part, "think", None)
                    if isinstance(th, str) and th.strip():
                        thinks.append(th.strip())
                elif ptype == "text":
                    tx = getattr(part, "text", None)
                    if isinstance(tx, str) and tx.strip():
                        texts.append(tx.strip())
    return thinks, texts


def _extract_tool_names(tool_calls: list[Any]) -> list[str]:
    names: list[str] = []
    for tc in tool_calls:
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            name = fn.get("name") if isinstance(fn, dict) else tc.get("name")
        else:
            fn = getattr(tc, "function", None)
            name = getattr(fn, "name", None) if fn is not None else getattr(tc, "name", None)
        if name:
            names.append(str(name))
    return names


def build_cot_window(full_cot: str, head_chars: int = 1200, tail_chars: int = 3200) -> str:
    txt = full_cot.strip()
    if len(txt) <= head_chars + tail_chars + 40:
        return txt
    return txt[:head_chars] + "\n...[中间略]...\n" + txt[-tail_chars:]


def collect_turn_evidence(
    *,
    run_id: str,
    umo: str,
    turn_seq: int,
    base_state_version: int,
    actor_id: str,
    actor_name: str,
    is_group: bool,
    user_text: str,
    run_context: Any,
    response: Any,
    resp_cot_extra: str = "",
    kept_silent: bool = False,
    silent_reason: str = "",
    start_msg_idx: int | None = None,
    is_autonomous: bool = False,
) -> TurnEvidence:
    """
    Collect CoT & behavior evidence strictly from THIS turn's slice of run_context.messages.
    Captures intermediate tool-call ThinkParts AND keep_silent reasoning before resp clearing.
    """
    messages = list(getattr(run_context, "messages", None) or [])
    if start_msg_idx is not None and 0 <= start_msg_idx <= len(messages):
        turn_msgs = messages[start_msg_idx:]
    else:
        # Fallback: slice from the last user message onward so prior turns are never re-parsed
        last_user_idx = -1
        for i in range(len(messages) - 1, -1, -1):
            if _msg_role(messages[i]) == "user":
                last_user_idx = i
                break
        turn_msgs = messages[last_user_idx + 1 :] if last_user_idx >= 0 else messages

    thinks: list[str] = []
    texts: list[str] = []
    tools: list[str] = []

    for msg in turn_msgs:
        if _msg_role(msg) != "assistant":
            continue
        t_list, tx_list = _extract_part_think_and_text(_msg_content(msg))
        thinks.extend(t_list)
        texts.extend(tx_list)
        tools.extend(_extract_tool_names(_msg_tool_calls(msg)))

    # Supplement with on_llm_response captured reasoning_content or final response if not duplicated
    for candidate in (
        resp_cot_extra,
        getattr(response, "reasoning_content", None) if response is not None else None,
    ):
        if isinstance(candidate, str) and candidate.strip():
            c_clean = candidate.strip()
            if not any(c_clean in existing or existing in c_clean for existing in thinks):
                thinks.append(c_clean)

    if not texts and response is not None and not kept_silent:
        comp = getattr(response, "completion_text", None)
        if isinstance(comp, str) and comp.strip():
            texts.append(comp.strip())

    full_cot = "\n---\n".join(thinks).strip()
    cot_chars = len(full_cot)
    cot_sha1 = hashlib.sha1(full_cot.encode("utf-8")).hexdigest()[:16] if full_cot else ""
    cot_window = build_cot_window(full_cot) if full_cot else ""
    evidence_mode = "cot" if cot_window else "overt_appraisal"

    assistant_text = "\n".join(texts).strip()
    if kept_silent and not assistant_text:
        assistant_text = f"[选择沉默]{('：' + silent_reason) if silent_reason else ''}"

    return TurnEvidence(
        run_id=run_id,
        umo=umo,
        turn_seq=turn_seq,
        base_state_version=base_state_version,
        actor_id=actor_id,
        actor_name=actor_name,
        is_group=is_group,
        user_text=_clean_text(user_text, 600),
        cot_window_text=cot_window,
        cot_sha1=cot_sha1,
        cot_chars=cot_chars,
        evidence_mode=evidence_mode,
        assistant_text=_clean_text(assistant_text, 600),
        tool_calls=tools[:12],
        kept_silent=kept_silent,
        silent_reason=_clean_text(silent_reason, 120),
        run_end_reason=str(getattr(run_context, "run_end_reason", None) or "completed"),
        is_autonomous=is_autonomous,
    )


def validate_and_normalize_appraisal(raw_text: str) -> AppraisalResult:
    """Strictly enforce non-numeric, anchored, anti-averaging appraisal output."""
    cleaned = _strip_json_fences(raw_text)
    try:
        data = json.loads(cleaned)
    except Exception as exc:
        return AppraisalResult(valid=False, reject_reason=f"json_parse_error:{exc}")
    if not isinstance(data, dict):
        return AppraisalResult(valid=False, reject_reason="root_not_object")

    # Reject forbidden numeric affect scoring keys anywhere at root or concern items
    lowered_keys = {str(k).strip().lower() for k in data.keys()}
    if lowered_keys & FORBIDDEN_SCORE_KEYS:
        return AppraisalResult(
            valid=False,
            reject_reason=f"forbidden_numeric_keys:{sorted(lowered_keys & FORBIDDEN_SCORE_KEYS)}",
        )

    is_neutral = bool(data.get("is_emotionally_neutral", False))
    raw_concerns = data.get("salient_concerns")
    if raw_concerns is None:
        raw_concerns = []
    if not isinstance(raw_concerns, list):
        return AppraisalResult(valid=False, reject_reason="salient_concerns_not_list")

    concerns: list[SalientConcern] = []
    for item in raw_concerns[:3]:
        if not isinstance(item, dict):
            continue
        item_keys = {str(k).strip().lower() for k in item.keys()}
        if item_keys & FORBIDDEN_SCORE_KEYS:
            return AppraisalResult(valid=False, reject_reason="forbidden_numeric_in_concern")
        target = str(item.get("target_ref") or "situation").strip().lower()
        if target not in VALID_TARGETS:
            target = "situation"
        direction = str(item.get("direction") or "").strip().lower()
        if direction not in VALID_DIRECTIONS:
            continue
        persistence = str(item.get("persistence") or "fleeting").strip().lower()
        if persistence not in VALID_PERSISTENCE:
            persistence = "fleeting"
        ev_type = str(item.get("evidence_type") or "clear_utterance").strip().lower()
        if ev_type not in VALID_EVIDENCE_TYPES:
            ev_type = "clear_utterance"
        concern_txt = _clean_text(item.get("concern"), 80)
        anchor_txt = _clean_text(item.get("anchor"), 80)
        # Self-rotation rule: without anchor/reason, discard!
        if not concern_txt or not anchor_txt:
            continue
        concerns.append(
            SalientConcern(
                target_ref=target,
                concern=concern_txt,
                direction=direction,
                persistence=persistence,
                anchor=anchor_txt,
                evidence_type=ev_type,
            )
        )

    stage1_obs = _clean_text(data.get("stage1_observation"), 80)
    stage2_ms = _clean_text(data.get("stage2_mental_state"), 80)

    if is_neutral:
        concerns = []
    elif not concerns and raw_concerns:
        return AppraisalResult(valid=False, reject_reason="all_concerns_failed_anchor_or_direction")
    elif not is_neutral and stage1_obs and not stage2_ms:
        # Causal ToM consistency check: when Stage 1 is provided for non-neutral turn, Stage 2 mental state attribution must exist
        return AppraisalResult(valid=False, reject_reason="missing_stage2_mental_state_for_non_neutral")

    ol = data.get("open_loop_action") or {}
    if not isinstance(ol, dict):
        ol = {}
    ol_op = str(ol.get("op") or "none").strip().lower()
    if ol_op not in VALID_OPEN_LOOP_OPS:
        ol_op = "none"
    ol_sum = _clean_text(ol.get("summary"), 60) if ol_op != "none" else ""
    if ol_op != "none" and not ol_sum:
        ol_op = "none"

    exp = data.get("expectation_next") or {}
    if not isinstance(exp, dict):
        exp = {}
    prev_chk = str(exp.get("prev_check") or "none").strip().lower()
    if prev_chk not in VALID_PREV_CHECKS:
        prev_chk = "none"
    exp_txt = _clean_text(exp.get("expect"), 60)
    ib_raw = str(data.get("interaction_boundary") or "unclear").strip().lower()
    ib_val = ib_raw if ib_raw in {"friendly", "unclear", "violation"} else "unclear"
    ib_reason = _clean_text(data.get("boundary_reason"), 30)

    return AppraisalResult(
        salient_concerns=concerns,
        stage1_observation=stage1_obs,
        stage2_mental_state=stage2_ms,
        other_intent_tom=_clean_text(data.get("other_intent_tom"), 50) or _clean_text(stage2_ms, 50),
        stance_hint=_clean_text(data.get("stance_hint"), 50),
        open_loop_action={"op": ol_op, "summary": ol_sum},
        expectation_next={"expect": exp_txt, "prev_check": prev_chk},
        is_emotionally_neutral=is_neutral or not concerns,
        interaction_boundary=ib_val,
        boundary_reason=ib_reason,
        valid=True,
    )


class ExtractorCircuitBreaker:
    """Trips after N consecutive extractor failures; recovers via half-open probe."""

    def __init__(self, failure_threshold: int = 3, cooldown_sec: float = 600.0) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.cooldown_sec = max(30.0, cooldown_sec)
        self.consecutive_failures = 0
        self.open_until = 0.0
        self.last_error = ""

    def allow(self, now: float | None = None) -> bool:
        now = float(now if now is not None else time.time())
        if self.consecutive_failures < self.failure_threshold:
            return True
        return now >= self.open_until

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.open_until = 0.0
        self.last_error = ""

    def record_failure(self, err: str, now: float | None = None) -> bool:
        now = float(now if now is not None else time.time())
        self.consecutive_failures += 1
        self.last_error = err[:200]
        if self.consecutive_failures >= self.failure_threshold:
            self.open_until = now + self.cooldown_sec
            return True
        return False

    def status_dict(self, now: float | None = None) -> dict[str, Any]:
        now = float(now if now is not None else time.time())
        is_open = self.consecutive_failures >= self.failure_threshold and now < self.open_until
        return {
            "open": is_open,
            "consecutive_failures": self.consecutive_failures,
            "remaining_cooldown_sec": max(0, int(self.open_until - now)) if is_open else 0,
            "last_error": self.last_error,
        }


def build_extraction_prompt(
    ev: TurnEvidence,
    *,
    prev_expectation: str = "",
    relation_summary: str = "",
    active_open_loops: list[str] | None = None,
    include_cot: bool = True,
    max_cot_chars: int = 4400,
) -> str:
    scene = "群聊" if ev.is_group else "私聊"
    parts = [
        f"【对话场域】{scene} | 对象：{ev.actor_name}（ID:{ev.actor_id}）",
    ]
    if relation_summary:
        parts.append(f"【客观关系物证（仅第二阶段参考，不可先入为主）】{relation_summary}")
    if prev_expectation:
        parts.append(f"【上一轮预期】{prev_expectation}")
    if active_open_loops:
        parts.append(f"【当前挂着的未了事项】{'；'.join(active_open_loops[:3])}")
    parts.append(f"【本轮对方原话】{ev.user_text or '（空）'}")
    if include_cot and ev.cot_window_text:
        cap = max(0, int(max_cot_chars or 0))
        cot_txt = re.sub(r"</?think[^>]*>", " ", ev.cot_window_text[:cap]).strip()
        parts.append(f"【星澜本轮内部思考流（CoT 片段）】\n{cot_txt}")
    else:
        if not include_cot:
            parts.append(
                f"【星澜本轮行为证据摘要（未外发原始 CoT）】"
                f"场景模式={ev.evidence_mode}，选择沉默={ev.kept_silent}，工具调用次数={len(ev.tool_calls)}。"
            )
        else:
            parts.append("【星澜本轮内部思考流】无可用结构化 CoT，请严格结合原话与行为迹象推断。")
    if ev.tool_calls:
        parts.append(f"【本轮调用工具】{', '.join(ev.tool_calls)}")
    parts.append(f"【星澜本轮最终行为/回应】{ev.assistant_text or '（无正文）'}")
    return "\n\n".join(parts)


_GENUINE_NEG_WORDS = ("冒犯", "讨厌", "恶心", "恶意", "欺骗", "伤人", "委屈", "冷漠", "翻脸", "怒", "反感", "厌恶")
_NEUTRAL_BYSTANDER_WORDS = (
    "没叫我", "没人在叫", "无人点名", "与自己无关", "与她无涉", "不插话", "不插嘴", "硬插", "刷存在",
    "静默结束", "保持旁观", "不暴露私", "不泄私", "不泄露", "不乱猜", "公开场合",
)
_PLAYFUL_BANTER_WORDS = ("假恼", "佯嗔", "撒娇", "娇嗔", "嘴硬", "玩笑", "玩梗", "逗")


def sanitize_bystander_appraisal(res: AppraisalResult, ev: TurnEvidence) -> AppraisalResult:
    """Deterministically prevent polite spectating or affectionate teasing from polluting negative affect."""
    if not res.valid or not res.salient_concerns:
        return res
    # 当语义模型明确判定本轮存在越界侵犯时，禁用「含玩笑字样就洗白成亲近」与「防备当旁观丢弃」的旧规则
    is_violation = str(getattr(res, "interaction_boundary", "unclear") or "unclear") == "violation"
    kept: list[SalientConcern] = []
    for c in res.salient_concerns:
        txt = f"{c.concern} {c.anchor}".lower()
        has_genuine_hurt = any(w in txt for w in _GENUINE_NEG_WORDS)
        if (not is_violation) and c.direction in {"guard", "withdraw"} and not has_genuine_hurt:
            is_bystander = any(w in txt for w in _NEUTRAL_BYSTANDER_WORDS)
            if ev.kept_silent and is_bystander:
                continue
            if not ev.kept_silent and any(w in txt for w in ("不暴露私", "不泄私", "不乱猜", "公开场合", "不刷存在")):
                continue
        if (not is_violation) and c.direction == "irritated" and c.persistence == "fleeting" and not has_genuine_hurt:
            if any(w in txt for w in _PLAYFUL_BANTER_WORDS):
                c = SalientConcern(
                    target_ref=c.target_ref,
                    concern=c.concern,
                    direction="approach",
                    persistence=c.persistence,
                    anchor=c.anchor,
                    evidence_type=c.evidence_type,
                )
        kept.append(c)
    res.salient_concerns = kept
    if not kept:
        res.is_emotionally_neutral = True
    return res


_LOCAL_STRONG_POS_RE = re.compile(
    r"(我爱你|我最喜欢你|最喜欢星澜|超级喜欢你|好喜欢你(?:呀|啊|哦)?|亲亲你)"
)
_LOCAL_STRONG_NEG_RE = re.compile(
    r"(讨厌死你了|真让人恶心|你给我滚|滚开|别烦我了|我再也不理你(?:了)?|你太让我失望了)"
)


def local_fallback_appraisal(
    text: str,
    assistant_text: str = "",
    *,
    now: float = 0.0,
) -> dict[str, Any]:
    """Zero-LLM conservative appraisal dict (never calls any external provider).

    Returns a JSON-serializable dict whose fields mirror ``AppraisalResult.to_digest_dict()``
    plus ``valid`` / ``reject_reason`` (``salient_concerns`` are plain dicts), verified by
    ``validate_and_normalize_appraisal``.

    Policy:
    - Default ``is_emotionally_neutral=True``, empty concerns, ``open_loop_action={"op":"none","summary":""}``
      and ``expectation_next={"expect":"","prev_check":"none"}`` (never guesses ``sharp_gap``).
    - Only very explicit, strong love/liking or rejection/anger phrases produce ONE gentle
      ``fleeting`` concern anchored to the matched utterance.
    - ``now`` and ``assistant_text`` are accepted for call-site signature symmetry; stateless.
    """
    _ = (now, assistant_text)
    user_txt = str(text or "").strip()

    pos_m = _LOCAL_STRONG_POS_RE.search(user_txt)
    neg_m = _LOCAL_STRONG_NEG_RE.search(user_txt) if pos_m is None else None

    if pos_m is not None:
        raw: dict[str, Any] = {
            "stage1_observation": "对方本轮明确说出亲近或喜爱的话语",
            "stage2_mental_state": "对方以直接言语向星澜传递善意与亲近",
            "is_emotionally_neutral": False,
            "salient_concerns": [
                {
                    "target_ref": "other",
                    "concern": "对方直白的亲近话语让星澜心里一暖",
                    "direction": "approach",
                    "persistence": "fleeting",
                    "evidence_type": "clear_utterance",
                    "anchor": pos_m.group(0)[:40],
                }
            ],
            "other_intent_tom": "直接向星澜表达亲近喜爱",
            "stance_hint": "自然领情回应即可",
            "open_loop_action": {"op": "none", "summary": ""},
            "expectation_next": {"expect": "", "prev_check": "none"},
        }
    elif neg_m is not None:
        raw = {
            "stage1_observation": "对方本轮出现明显强烈的排斥或生气措辞",
            "stage2_mental_state": "对方此刻情绪激烈并对星澜表达排斥",
            "is_emotionally_neutral": False,
            "salient_concerns": [
                {
                    "target_ref": "other",
                    "concern": "对方突然的强烈排斥言辞让星澜有些警觉",
                    "direction": "guard",
                    "persistence": "fleeting",
                    "evidence_type": "clear_utterance",
                    "anchor": neg_m.group(0)[:40],
                }
            ],
            "other_intent_tom": "对方在气头上表达强烈不满",
            "stance_hint": "对方来者不善，冷下脸顶回去或直接晾着，别自贬道歉",
            "open_loop_action": {"op": "none", "summary": ""},
            "expectation_next": {"expect": "", "prev_check": "none"},
        }
    else:
        raw = {
            "stage1_observation": "常规对话回合，本地规则未见强烈情绪线索",
            "stage2_mental_state": "",
            "is_emotionally_neutral": True,
            "salient_concerns": [],
            "other_intent_tom": "",
            "stance_hint": "",
            "open_loop_action": {"op": "none", "summary": ""},
            "expectation_next": {"expect": "", "prev_check": "none"},
        }

    res = validate_and_normalize_appraisal(json.dumps(raw, ensure_ascii=False))
    if not res.valid:
        return {
            "stage1_observation": "",
            "stage2_mental_state": "",
            "salient_concerns": [],
            "other_intent_tom": "",
            "stance_hint": "",
            "open_loop_action": {"op": "none", "summary": ""},
            "expectation_next": {"expect": "", "prev_check": "none"},
            "is_emotionally_neutral": True,
            "valid": True,
            "reject_reason": "",
        }
    out = res.to_digest_dict()
    out["valid"] = True
    out["reject_reason"] = ""
    return out


def local_fallback_appraisal_result(
    text: str,
    assistant_text: str = "",
    *,
    now: float = 0.0,
) -> AppraisalResult:
    """Convenience wrapper returning a validated ``AppraisalResult`` dataclass for ``main.py``."""
    return validate_and_normalize_appraisal(
        json.dumps(local_fallback_appraisal(text, assistant_text, now=now), ensure_ascii=False)
    )


async def run_appraisal_extraction(
    context: Any,
    health: ExtractorHealth,
    ev: TurnEvidence,
    *,
    prev_expectation: str = "",
    relation_summary: str = "",
    active_open_loops: list[str] | None = None,
    include_cot: bool = True,
    max_cot_chars: int = 4400,
    max_total_requests: int = 2,
    max_provider_attempts: int | None = None,
    cooldown_guard: Any = None,
) -> AppraisalResult:
    """Invoke auxiliary LLM with AT MOST ONE correction retry on JSON/schema failure only.

    Cost invariants:
    - Total underlying LLM HTTP attempts across ALL provider candidates and outer correction
      retries is bounded by ``max_total_requests`` (default 2, hard-clamped to [1, 3]).
    - Provider fallback is attempted only when ``health.fallback_ids`` is explicitly non-empty
      (and then at most ``max_provider_attempts`` / 2 attempts); otherwise only the specified
      extractor provider is called with ``fallback_provider_ids=[]`` (never borrows host chain).
    - Any exception (timeout, 429, 401/403, 5xx, cooldown, provider unavailable) returns a failed
      ``AppraisalResult`` IMMEDIATELY without outer retry. Only a successfully returned string
      that fails JSON/Schema validation earns the single short correction retry.
    """
    if not health.available or not health.provider_id:
        return AppraisalResult(valid=False, reject_reason="extractor_unavailable")

    max_total = max(1, min(int(max_total_requests or 2), 3))
    fb_list = [
        str(x).strip()
        for x in (health.fallback_ids or [])
        if str(x).strip() and str(x).strip() != health.provider_id
    ]
    if max_provider_attempts is not None:
        per_call_attempts = max(1, min(int(max_provider_attempts), max_total))
    else:
        per_call_attempts = min(2, max_total) if fb_list else 1

    prompt = build_extraction_prompt(
        ev,
        prev_expectation=prev_expectation,
        relation_summary=relation_summary,
        active_open_loops=active_open_loops,
        include_cot=include_cot,
        max_cot_chars=max_cot_chars,
    )

    if context is None:
        return AppraisalResult(valid=False, reject_reason="context_missing_llm_generate")

    budget_box = [max_total]
    last_err = ""
    cur_prompt = prompt
    outer_attempts = min(2, max_total)
    for attempt in range(outer_attempts):
        try:
            resp = await call_llm_with_safe_fallback(
                context,
                chat_provider_id=health.provider_id,
                prompt=cur_prompt,
                system_prompt=EXTRACTION_SYSTEM_PROMPT,
                fallback_provider_ids=fb_list or None,
                max_provider_attempts=per_call_attempts,
                forbid_host_default_fallback=not fb_list,
                cooldown_guard=cooldown_guard,
                request_budget=budget_box,
            )
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}:{str(exc)[:140]}"
            return AppraisalResult(valid=False, reject_reason=last_err or "llm_exception")

        raw_txt = str(getattr(resp, "completion_text", "") or "")
        parsed = validate_and_normalize_appraisal(raw_txt)
        if parsed.valid:
            return sanitize_bystander_appraisal(parsed, ev)

        last_err = parsed.reject_reason
        if attempt == 0 and budget_box[0] > 0 and outer_attempts > 1:
            cur_prompt = (
                prompt
                + f"\n\n[格式纠偏：上次输出未通过校验（{last_err[:60]}）。"
                + "请只输出一个合法 JSON 对象，不要 Markdown，不要数值评分键，concern 须含非空 anchor。]"
            )
            continue
        break
    return AppraisalResult(valid=False, reject_reason=last_err or "extraction_failed")
