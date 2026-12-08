"""生成一份合成的评论区数据，用来演示报告，不会访问 B 站。

用法：
    uv run python scripts/seed_demo.py
    uv run bca report 11:999 --db data/demo.db --out out/demo.html --png
"""

from __future__ import annotations

import argparse
import random
import time

from bca.bili.models import (
    Comment,
    Content,
    FansDetail,
    LevelInfo,
    Member,
    ReplyControl,
    UpAction,
    Vip,
)
from bca.bili.resolve import Target
from bca.store.db import Store

PROVINCES = [
    "北京", "上海", "广东", "江苏", "浙江", "四川", "湖北", "湖南", "山东",
    "河南", "福建", "安徽", "陕西", "重庆", "辽宁", "吉林", "黑龙江", "江西",
    "广西", "云南", "贵州", "山西", "河北", "天津", "海南", "甘肃", "新疆",
    "内蒙古", "宁夏", "青海", "西藏", "香港", "台湾", "澳门",
]
COUNTRIES = [
    "美国", "日本", "韩国", "英国", "德国", "法国", "澳大利亚", "加拿大",
    "新加坡", "马来西亚", "泰国", "俄罗斯", "西班牙", "意大利", "荷兰", "巴西",
]
MEDALS = [
    "shy", "hzs", "sugarfree", "孤雪", "A-SOUL", "嘉然", "贝拉", "向晚",
    "乃琳", "七海", "阿梓", "电棍", "otto", "姿态", "乌兹", "faker",
    "t1", "edg", "rng", "wbg", "jdg", "blg",
]
MESSAGES = [
    "这个操作真的太强了", "你是真的菜", "建议多练练", "支持shy", "黑子说话",
    "妈妈粉真的恶心", "笑死我了", "确实", "+1", "💛", "[大哭]", "[委屈]",
    "加油", "退役吧", "这波不怪他", "队友在干嘛", "教练背锅", "shy别自责",
    "你行你上", "纯路人说一句", "别带节奏", "水军真多", "前排", "吃瓜",
    "这也能洗？", "心气比他们高", "沉淀一下", "复盘一下比赛", "版本问题",
    "职业选手不容易", "赛场见真章", "别急着下结论", "期待下一场",
]


def build(db_path: str, *, seed: int = 42, roots: int = 150, replies: int = 60) -> tuple[int, int]:
    random.seed(seed)
    store = Store(db_path)
    oid, type_ = 999, 11
    now = int(time.time())

    store.upsert_target(
        Target(
            oid=oid,
            type=type_,
            url="https://t.bilibili.com/999",
            title="合成测试动态",
            author_mid=1,
            author_name="测试UP",
            content="这是一个用于验证报告链路的合成动态；所有评论都是脚本生成的，不是真实用户发言。",
        ).to_row(now)
    )

    def location() -> str:
        return random.choice(PROVINCES) if random.random() < 0.82 else random.choice(COUNTRIES)

    def make_comment(rpid: int, root: int = 0, parent: int = 0) -> Comment:
        mid = random.randint(1, 45)
        medal = random.choice(MEDALS) if random.random() < 0.45 else None
        return Comment(
            rpid=rpid,
            root=root,
            parent=parent,
            mid=mid,
            ctime=now - random.randint(0, 86_400),
            like=random.randint(0, 500) if random.random() < 0.3 else random.randint(0, 30),
            member=Member(
                mid=str(mid),
                uname=f"用户{mid}",
                sex=random.choice(["男", "女", "保密"]),
                level_info=LevelInfo(current_level=random.randint(0, 6)),
                vip=Vip(
                    vipType=random.choice([0, 0, 0, 1, 2]),
                    vipStatus=random.choice([0, 0, 1]),
                ),
                official_verify={
                    "type": random.choice([-1, -1, -1, 0]),
                    "desc": "认证用户" if random.random() < 0.1 else "",
                },
                fans_detail=FansDetail(
                    medal_name=medal, level=random.randint(1, 30)
                )
                if medal
                else None,
            ),
            content=Content(message=random.choice(MESSAGES)),
            reply_control=ReplyControl(
                location=f"IP属地：{location()}",
                following=random.choice([True, False]),
            ),
            up_action=UpAction(
                like=random.random() < 0.05,
                reply=random.random() < 0.03,
            ),
        )

    root_comments = [make_comment(1000 + i) for i in range(roots)]
    store.upsert_comments(root_comments, oid=oid, type=type_, now=now)

    reply_comments: list[Comment] = []
    for i in range(replies):
        parent_root = random.choice(root_comments)
        parent = (
            parent_root.rpid
            if random.random() < 0.7 or not reply_comments
            else random.choice(reply_comments).rpid
        )
        reply_comments.append(
            make_comment(2000 + i, root=parent_root.rpid, parent=parent)
        )
    store.upsert_comments(reply_comments, oid=oid, type=type_, now=now)
    store.recompute_depths(oid, type_)

    run_id = store.start_run(oid, type_, "hot", 2000)
    store.finish_run(
        run_id,
        status="done",
        complete=False,
        stats={
            "all_count": roots + replies,
            "roots_seen": roots,
            "replies_seen": replies,
            "stopped_reason": "demo",
        },
    )
    counts = store.counts(oid, type_)
    store.close()
    return counts["roots"], counts["replies"]


def main() -> None:
    parser = argparse.ArgumentParser(description="生成合成评论数据用于演示")
    parser.add_argument("--db", default="data/demo.db", help="SQLite 输出路径")
    args = parser.parse_args()
    roots, replies = build(args.db)
    print(f"已写入 {args.db}：根评论 {roots} 条，子评论 {replies} 条")
    print(
        "下一步：\n"
        f"  uv run bca classify 11:999 --db {args.db} --provider mock\n"
        f"  uv run bca report 11:999 --db {args.db} --out out/demo.html --png"
    )


if __name__ == "__main__":
    main()
