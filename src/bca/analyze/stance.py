"""LLM stance classification (黑 / 白 / 灰) with batching, caching and a mock provider.

The provider interface is OpenAI-compatible so DeepSeek/Qwen/GLM/Kimi/Ollama can
be swapped via --base-url/--model. The mock provider exists for offline demos and
tests; it is keyword-based and must not be presented as a real LLM result.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from bca.store.db import Store
from bca.utils import sha1_short

PROMPT_VER = "stance-v1"
STANCES = ("support", "oppose", "neutral", "off_topic", "unclear")
STANCE_ALIASES = {
    "support": "support",
    "支持": "support",
    "白": "support",
    "白子": "support",
    "oppose": "oppose",
    "反对": "oppose",
    "黑": "oppose",
    "黑子": "oppose",
    "neutral": "neutral",
    "中性": "neutral",
    "灰": "neutral",
    "灰子": "neutral",
    "off_topic": "off_topic",
    "off-topic": "off_topic",
    "offtopic": "off_topic",
    "无关": "off_topic",
    "unclear": "unclear",
    "不确定": "unclear",
    "无法判断": "unclear",
}
FLAG_VALUES = (
    "玩梗",
    "复读",
    "提问",
    "建议",
    "攻击",
    "广告",
    "饭圈",
    "反串",
    "讨论他人",
    "无关",
    "情绪宣泄",
)


class StanceParseError(ValueError):
    pass


@dataclass(slots=True)
class TargetContext:
    title: str
    author: str
    content: str

    @classmethod
    def from_row(cls, row: Any) -> TargetContext:
        return cls(
            title=str(row["title"] or ""),
            author=str(row["author_name"] or ""),
            content=str(row["content"] or ""),
        )


@dataclass(slots=True)
class ClassifyItem:
    rpid: int
    message: str
    content_hash: str
    parent_message: str | None = None
    root_message: str | None = None
    like: int = 0
    ctime: int = 0


@dataclass(slots=True)
class StanceResult:
    rpid: int
    stance: str
    content_hash: str = ""
    sentiment: int = 0
    intensity: int = 0
    flags: list[str] = field(default_factory=list)
    confidence: float = 0.0
    reason: str = ""
    model: str = ""
    prompt_ver: str = PROMPT_VER
    raw: dict[str, Any] | None = None


class Provider(Protocol):
    name: str

    async def classify_batch(
        self, items: Sequence[ClassifyItem], context: TargetContext
    ) -> list[StanceResult]: ...


def normalize_stance(value: Any) -> str:
    key = str(value or "").strip().lower()
    return STANCE_ALIASES.get(key, "unclear")


def _clamp_int(value: Any, low: int, high: int, default: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clamp_float(value: Any, low: float, high: float, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _normalize_flags(value: Any) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[\s,，、/]+", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(x) for x in value]
    else:
        parts = []
    result: list[str] = []
    for part in parts:
        flag = part.strip()
        if not flag:
            continue
        # Keep unknown flags only if they look like a short label.
        if flag not in FLAG_VALUES and len(flag) > 8:
            continue
        if flag not in result:
            result.append(flag)
    return result[:6]


def _truncate(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text[:limit]


def build_messages(
    items: Sequence[ClassifyItem], context: TargetContext
) -> list[dict[str, str]]:
    examples = """示例：
- “说得好，这帮人真该骂” -> support，sentiment=-1（负面情绪，但立场支持作者）
- “菜就多练，别找借口” -> oppose，sentiment=-2
- “这波团战站位有问题” -> neutral，flags=["建议"]
- “隔壁XX今天也输了” -> off_topic，flags=["讨论他人"]
- “真是太厉害了（狗头）” -> unclear，flags=["反串","玩梗"]，confidence=0.4"""

    system = f"""你是 B 站评论区立场标注器。判断每条评论对“目标内容及其作者”的立场，而不是泛泛情感。

目标标题：{context.title}
作者：{context.author}
正文摘要：{_truncate(context.content, 500)}

stance 取值：
- support：支持、认同、维护、夸赞作者/内容；为作者辩护；鼓励
- oppose：反对、批评、嘲讽、攻击作者/内容；要求退役/道歉；认为作者有错
- neutral：中性陈述、提问、建议、玩梗，但无明确支持/反对
- off_topic：与目标无关（聊其他选手/主播、广告、纯打卡）
- unclear：信息不足、反讽无法判断、纯表情/复读

其他字段：
- sentiment：-2 非常负面，-1 负面，0 中性，1 正面，2 非常正面
- intensity：0-3
- flags：从 {list(FLAG_VALUES)} 中选，可多选
- confidence：0-1
- reason：不超过 15 字

规则：
1. 负面情绪不等于 oppose。例如“说得好，这帮人真该骂”是 support。
2. 脏话/攻击性不等于 oppose，要看指向。
3. 反讽/反串要结合语境；无法确定时 stance=unclear，flags 加“反串”。
4. 回复很短（“确实”“+1”“哈哈哈”）时，结合父评论判断；仍无法判断则 unclear。
5. 与目标无关的（讨论其他选手/主播/广告）标 off_topic，并加“讨论他人”或“无关”。
6. 不要因为评论提到“黑子/白子”就按字面判；看它实际支持谁。

{examples}

只输出 JSON，格式为：
{{"results":[{{"id":1,"stance":"support","sentiment":1,"intensity":2,"flags":["玩梗"],"confidence":0.8,"reason":"支持作者"}}]}}
必须返回全部 {{n}} 条，id 从 1 到 {{n}}。"""

    lines = []
    for index, item in enumerate(items, start=1):
        parent = _truncate(item.parent_message or "", 120)
        suffix = f" | 父评：{parent}" if parent else ""
        lines.append(f"{index} | {_truncate(item.message, 300)}{suffix}")

    user = (
        f"目标：{context.title}\n"
        f"评论（id | 文本 | 父评论上下文），共 {len(items)} 条：\n"
        + "\n".join(lines)
        + "\n请逐条输出 JSON，id 必须对应。"
    )
    return [
        {"role": "system", "content": system.replace("{n}", str(len(items)))},
        {"role": "user", "content": user},
    ]


def parse_response(
    text: str,
    items: Sequence[ClassifyItem],
    *,
    model: str,
    prompt_ver: str = PROMPT_VER,
) -> list[StanceResult]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise StanceParseError("模型返回里没有 JSON 对象")
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise StanceParseError(f"JSON 解析失败：{exc}") from exc

    raw_results = payload.get("results") or payload.get("data") or []
    if isinstance(raw_results, dict):
        raw_results = list(raw_results.values())
    if not isinstance(raw_results, list) or not raw_results:
        raise StanceParseError("JSON 里没有 results 列表")

    by_id: dict[int, dict[str, Any]] = {}
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        key = raw.get("id", raw.get("rpid"))
        try:
            by_id[int(key)] = raw
        except (TypeError, ValueError):
            continue

    results: list[StanceResult] = []
    for index, item in enumerate(items, start=1):
        raw = by_id.get(index) or by_id.get(item.rpid)
        if raw is None:
            results.append(
                StanceResult(
                    rpid=item.rpid,
                    stance="unclear",
                    content_hash=item.content_hash,
                    confidence=0.0,
                    reason="模型未返回",
                    model=model,
                    prompt_ver=prompt_ver,
                )
            )
            continue

        results.append(
            StanceResult(
                rpid=item.rpid,
                stance=normalize_stance(raw.get("stance")),
                content_hash=item.content_hash,
                sentiment=_clamp_int(raw.get("sentiment"), -2, 2),
                intensity=_clamp_int(raw.get("intensity"), 0, 3),
                flags=_normalize_flags(raw.get("flags")),
                confidence=_clamp_float(raw.get("confidence"), 0.0, 1.0),
                reason=_truncate(str(raw.get("reason") or ""), 40),
                model=model,
                prompt_ver=prompt_ver,
                raw=raw,
            )
        )
    return results


class MockProvider:
    """Keyword baseline for demos/tests. Never label this as an LLM result."""

    name = "mock"

    SUPPORT = (
        "支持",
        "加油",
        "别自责",
        "相信",
        "期待",
        "心疼",
        "辛苦",
        "真棒",
        "厉害",
        "打得好",
        "很强",
        "牛",
        "说得对",
        "认可",
        "佩服",
        "尽力",
    )
    OPPOSE = (
        "菜",
        "恶心",
        "退役",
        "垃圾",
        "失望",
        "离谱",
        "洗",
        "甩锅",
        "背锅",
        "不配",
        "烂",
        "嘴硬",
        "找借口",
        "魔怔",
        "妈妈粉",
        "黑子",
        "破防",
        "逆天",
    )
    ATTACK = ("恶心", "垃圾", "滚", "傻", "脑残", "废物", "贱", "狗")
    MEME = ("笑死", "哈哈", "+1", "确实", "💛", "[大哭]", "[委屈]", "狗头", "doge")

    async def classify_batch(
        self, items: Sequence[ClassifyItem], context: TargetContext
    ) -> list[StanceResult]:
        results: list[StanceResult] = []
        for item in items:
            message = item.message
            support = any(word in message for word in self.SUPPORT)
            oppose = any(word in message for word in self.OPPOSE)
            other = any(word in message for word in ("隔壁", "其他选手", "另一个主播"))
            question = any(ch in message for ch in ("?", "？", "为什么", "怎么"))
            meme = any(word in message for word in self.MEME)
            attack = any(word in message for word in self.ATTACK)

            if other:
                stance = "off_topic"
                sentiment = 0
                confidence = 0.55
            elif support and not oppose:
                stance = "support"
                sentiment = 1
                confidence = 0.62
            elif oppose and not support:
                stance = "oppose"
                sentiment = -2 if attack else -1
                confidence = 0.62
            elif not message.strip():
                stance = "unclear"
                sentiment = 0
                confidence = 0.1
            else:
                stance = "neutral"
                sentiment = 0
                confidence = 0.35

            flags: list[str] = []
            if meme:
                flags.append("复读" if message.strip() in ("+1", "确实", "哈哈") else "玩梗")
            if question:
                flags.append("提问")
            if any(word in message for word in ("建议", "应该")):
                flags.append("建议")
            if attack:
                flags.append("攻击")
            if any(word in message for word in ("妈妈粉", "女粉", "黑子", "白子")):
                flags.append("饭圈")
            if other:
                flags.append("讨论他人")

            results.append(
                StanceResult(
                    rpid=item.rpid,
                    stance=stance,
                    content_hash=item.content_hash,
                    sentiment=sentiment,
                    intensity=3 if attack else 1,
                    flags=flags[:6],
                    confidence=confidence,
                    reason="mock 关键词",
                    model=self.name,
                    prompt_ver="mock-v1",
                    raw={"mock": True},
                )
            )

        await asyncio.sleep(0)
        return results


class OpenAICompatProvider:
    """DeepSeek / Qwen / GLM / Kimi / Ollama via the OpenAI-compatible API."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        json_mode: bool = True,
        max_tokens: int = 4096,
        temperature: float = 0.0,
        timeout: float = 120.0,
        max_retries: int = 3,
    ) -> None:
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "使用 DeepSeek/OpenAI 兼容接口需要安装 openai：\n"
                "  uv sync --extra llm"
            ) from exc

        self.name = model
        self.model = model
        self.json_mode = json_mode
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.max_retries = max_retries
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout)

    async def classify_batch(
        self, items: Sequence[ClassifyItem], context: TargetContext
    ) -> list[StanceResult]:
        import openai

        messages = build_messages(items, context)
        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                kwargs: dict[str, Any] = {
                    "model": self.model,
                    "messages": messages,
                    "temperature": self.temperature,
                    "max_tokens": self.max_tokens,
                }
                if self.json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                response = await self._client.chat.completions.create(**kwargs)
                text = response.choices[0].message.content or ""
                return parse_response(text, items, model=self.name)
            except (TimeoutError, openai.APIError, StanceParseError, ValueError) as exc:
                last_error = exc
                if attempt == self.max_retries - 1:
                    raise
                await asyncio.sleep(min(30.0, 2.0**attempt) + random.uniform(0, 1))
        raise last_error or RuntimeError("classification failed")


@dataclass(slots=True)
class ClassifyStats:
    total: int = 0
    batches: int = 0
    failed_batches: int = 0
    classified: int = 0
    model: str = ""
    errors: list[str] = field(default_factory=list)
    started_at: int = 0
    finished_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "batches": self.batches,
            "failed_batches": self.failed_batches,
            "classified": self.classified,
            "model": self.model,
            "errors": self.errors,
            "duration_sec": max(0, self.finished_at - self.started_at),
        }


async def run_classification(
    store: Store,
    oid: int,
    type: int,
    context: TargetContext,
    provider: Provider,
    *,
    batch_size: int = 25,
    concurrency: int = 4,
    limit: int = 0,
    order: str = "likes",
    force: bool = False,
    max_chars: int = 300,
    on_progress: Callable[[int, int], None] | None = None,
) -> ClassifyStats:
    rows = store.pending_classification_items(
        oid, type, limit=limit, order=order, force=force
    )
    items = [
        ClassifyItem(
            rpid=int(row["rpid"]),
            message=str(row["message"] or "")[:max_chars],
            content_hash=str(row["content_hash"] or sha1_short(str(row["message"] or ""))),
            parent_message=str(row["parent_message"] or "") or None,
            root_message=str(row["root_message"] or "") or None,
            like=int(row["like_count"] or 0),
            ctime=int(row["ctime"] or 0),
        )
        for row in rows
    ]

    stats = ClassifyStats(total=len(items), model=provider.name, started_at=int(time.time()))
    if not items:
        stats.finished_at = int(time.time())
        return stats

    batches = [
        items[index : index + batch_size] for index in range(0, len(items), batch_size)
    ]
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def process(batch: Sequence[ClassifyItem]) -> None:
        async with semaphore:
            try:
                results = await provider.classify_batch(batch, context)
            except Exception as exc:  # noqa: BLE001 - one bad batch must not kill the run
                stats.failed_batches += 1
                if len(stats.errors) < 5:
                    stats.errors.append(str(exc))
                return
            store.save_classifications(results)
            stats.batches += 1
            stats.classified += len(results)
            if on_progress:
                on_progress(stats.classified, stats.total)

    await asyncio.gather(*(process(batch) for batch in batches))
    stats.finished_at = int(time.time())
    return stats


def estimate_classification(
    rows: Sequence[Any], *, batch_size: int = 25
) -> dict[str, float | int]:
    total = len(rows)
    if total == 0:
        return {
            "total": 0,
            "batches": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
        }
    batches = math.ceil(total / max(1, batch_size))
    chars = sum(min(len(str(row["message"] or "")), 300) for row in rows)
    input_tokens = int(batches * 900 + chars * 1.2 + total * 10)
    output_tokens = int(total * 60)
    # DeepSeek public price snapshot; label this as an estimate in the CLI.
    cost = input_tokens / 1_000_000 * 0.28 + output_tokens / 1_000_000 * 0.42
    return {
        "total": total,
        "batches": batches,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": round(cost, 4),
    }
