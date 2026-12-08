"""热点词统计：jieba 分词 + 停用词 + 表情/emoji 统计。

策略是“够用、可解释”：先清掉 @、URL、表情转义、标点，再用 jieba 分词，
过滤单字/停用词/纯数字，最后按频次排序。词云只是入口，表格里给出准确计数。
"""

from __future__ import annotations

import logging
import re
import warnings
from collections import Counter

with warnings.catch_warnings():
    # jieba is not warning-clean on newer Pythons; its regex warnings are noise.
    warnings.simplefilter("ignore", SyntaxWarning)
    import jieba

jieba.setLogLevel(logging.WARNING)

URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
AT_RE = re.compile(r"@[^\s@]{1,32}")
EMOTE_RE = re.compile(r"\[[^\[\]\s]{1,16}\]")
HTML_RE = re.compile(r"<[^>]{1,40}>")
CLEAN_RE = re.compile(r"[^一-鿿A-Za-z0-9]+")

# 只保留内容词；不要把“支持/反对/建议/举报”这类带立场的词删掉。
STOPWORDS = frozenset(
    """
    的 了 吗 呢 吧 啊 呀 哦 嗯 哈 啦 嘛 咯 唉 诶 喂 哎
    是 在 有 和 与 就 都 也 又 还 很 太 更 最 不 没 被 把 让 给 对 从 到 为 以 于 而 且 或
    我 你 他 她 它 我们 你们 他们 她们 自己 大家 别人 有人 谁 啥 这 那 这些 那些 这里 那里 这么 那么
    这样 那样 什么 怎么 为什么 哪里 哪个 多少 几个 一下 一点 一直 一定 一样 一些 有点 非常 特别 比较
    但是 可是 不过 然后 因为 所以 如果 虽然 而且 并且 还是 就是 也是 都是 只是 真的 确实 其实 已经
    现在 以前 以后 可能 应该 需要 可以 不能 不要 没有 不是 不会 觉得 感觉 知道 认为 希望 喜欢
    时候 时间 地方 东西 事情 问题 今天 昨天 明天 今年 去年 明年 视频 评论 弹幕 直播间 主播 作者
    粉丝 观众 网友 回复 点赞 关注 转发 表情 一句话 一句 这个 那个 这种 那种 那种
    哈哈 哈哈哈 哈哈哈哈 笑死 我笑死 真的 确实 离谱 无语 不是吧 好家伙 有一说一 说真的
    就是 就是说 反正 总之 其实 主要是 主要是 感觉 我觉得 我认为 你看 你说 我说 你看
    可以 行吧 好吧 对啊 是啊 对啊 是啊 可能吧 应该是 不至于 没必要 无所谓 随便
    """.split()
)

CUSTOM_WORDS = """
黑子 白子 灰子 饭圈 妈妈粉 女粉 魔怔 破防 阴阳怪气 乐子人 水军 带节奏 洗地 孝子 急了 绷不住
笑死 复盘 沉淀 心气 开哥 孤雪 豆哥 up主 直播间 弹幕 一键三连 取关 拉黑 举报 封禁 超管 房管
打野 中单 辅助 教练 队友 版本 比赛 职业 退役 复出 转会 冠军 亚军 四强 小组赛 淘汰赛 决赛
手感 走位 瞄准 枪法 意识 操作 配合 沟通 心态 自责 自省 道歉 借口 背锅 甩锅 洗白 拉踩 对线
引战 吵架 站队 表态 路人 纯路人 路人粉 事业粉 颜粉 唯粉 毒唯 私生 饭圈化 控评 刷屏 复读
造谣 网暴 开盒 人肉 律师函 道歉信 长文 小作文 通稿 水贴 吃瓜 围观 看戏 节奏 风向 舆论 公关
运营 策划 官方 俱乐部 战队 选手 解说 主持人 评论区 热搜 话题 三连 投币 收藏
""".split()

for _word in CUSTOM_WORDS:
    jieba.add_word(_word)


def clean_text(text: str) -> str:
    text = URL_RE.sub(" ", text or "")
    text = AT_RE.sub(" ", text)
    text = EMOTE_RE.sub(" ", text)
    text = HTML_RE.sub(" ", text)
    text = CLEAN_RE.sub(" ", text)
    return text


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for token in jieba.cut(clean_text(text), cut_all=False):
        word = token.strip().lower()
        if not word or word in STOPWORDS:
            continue
        if word.isdigit():
            continue
        if len(word) == 1:
            continue
        tokens.append(word)
    return tokens


def _is_emoji(ch: str) -> bool:
    cp = ord(ch)
    if cp == 0xFE0F:  # variation selector
        return False
    return (
        0x1F300 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or cp in (0x2764, 0x2B50, 0x2B06, 0x2B07)
    )


def word_stats(messages: list[str], top_n: int = 100) -> dict[str, object]:
    counter: Counter[str] = Counter()
    emotes: Counter[str] = Counter()
    emojis: Counter[str] = Counter()

    for message in messages:
        counter.update(tokenize(message))
        emotes.update(EMOTE_RE.findall(message or ""))
        for ch in message or "":
            if _is_emoji(ch):
                emojis[ch] += 1

    top_words = [
        {"word": word, "count": count}
        for word, count in counter.most_common(top_n)
    ]
    top_emotes = [
        {"text": text, "count": count, "kind": "emote"}
        for text, count in emotes.most_common(top_n)
    ]
    top_emoji = [
        {"text": text, "count": count, "kind": "emoji"}
        for text, count in emojis.most_common(top_n)
    ]
    combined = sorted(top_emotes + top_emoji, key=lambda x: int(x["count"]), reverse=True)[
        :top_n
    ]

    return {
        "top_words": top_words,
        "top_emotes": combined,
        "total_tokens": sum(counter.values()),
        "unique_words": len(counter),
    }
