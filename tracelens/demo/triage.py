"""Demo 领域逻辑：客服工单结构化抽取的离线规则抽取器。

`MockProvider` 与 demo 示例都复用这里的规则，保证「seed 演示数据」与「示例 trace」
出自同一套可复现逻辑，而不是写死的数字。
"""

from __future__ import annotations

import json
from typing import Any

CATEGORIES = ("退款", "物流", "质量", "账号", "其他")
PRIORITIES = ("P0", "P1", "P2")
SENTIMENTS = ("负向", "中性", "正向")

# 关键词按「v3 规则」的优先级排列：退款诉求优先。
CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "退款": ("退款", "退钱", "退货", "返还", "退费", "退单"),
    "物流": (
        "物流",
        "快递",
        "发货",
        "到货",
        "签收",
        "配送",
        "运单",
        "包裹",
        "顺丰",
        "中通",
        "派送",
    ),
    "质量": ("质量", "破损", "损坏", "故障", "瑕疵", "坏了", "开裂", "无法使用", "漏液", "异响"),
    "账号": ("账号", "登录", "密码", "绑定", "验证码", "注销", "实名", "会员"),
}

P0_KEYWORDS = ("紧急", "立即", "马上", "严重", "投诉", "12315", "曝光", "工商", "报警", "安全")
P1_KEYWORDS = (
    "退款",
    "退货",
    "破损",
    "损坏",
    "故障",
    "无法",
    "丢件",
    "丢失",
    "未收到",
    "没收到",
    "没有收到",
    "漏液",
    "开裂",
    "异响",
    "坏了",
    "不对",
    "错误",
)

NEGATIVE_KEYWORDS = (
    "差",
    "慢",
    "垃圾",
    "生气",
    "投诉",
    "失望",
    "崩溃",
    "无语",
    "敷衍",
    "破损",
    "损坏",
    "故障",
    "瑕疵",
    "退款",
    "没收到",
    "未收到",
    "没有收到",
    "丢失",
    "丢件",
    "无法",
    "失败",
    "错误",
    "不对",
    "漏液",
    "开裂",
    "异响",
    "恶劣",
    "欺骗",
    "被盗",
    "盗",
)
POSITIVE_KEYWORDS = ("满意", "谢谢", "感谢", "很好", "不错", "点赞", "喜欢", "很棒", "及时", "专业")

SUMMARY_BY_CATEGORY = {
    "退款": "客户要求退款处理",
    "物流": "客户咨询物流进度",
    "质量": "客户反馈商品质量问题",
    "账号": "客户遇到账号相关问题",
    "其他": "客户咨询其他问题",
}

# v2 的抽取顺序：先匹配物流/质量/账号，退款排最后 —— 这正是 v2 在
# 「带退款诉求的混合工单」上会判错、v3 修正的地方。
V2_CATEGORY_ORDER = ("物流", "质量", "账号", "退款")
V3_CATEGORY_ORDER = ("退款", "物流", "质量", "账号")


def extract_ticket(prompt: str) -> str:
    """从渲染后的 prompt 中取出真实工单文本（最后一段「工单原文：」之后的内容）。"""
    marker = "工单原文："
    index = prompt.rfind(marker)
    if index == -1:
        # 兼容直接传入工单文本的场景
        return prompt.strip()[-2000:]
    return prompt[index + len(marker) :].strip()


def _match_category(ticket: str, order: tuple[str, ...]) -> str:
    for category in order:
        if any(word in ticket for word in CATEGORY_KEYWORDS[category]):
            return category
    return "其他"


def _match_priority(ticket: str) -> str:
    if any(word in ticket for word in P0_KEYWORDS):
        return "P0"
    if any(word in ticket for word in P1_KEYWORDS):
        return "P1"
    return "P2"


def _match_sentiment(ticket: str) -> str:
    negative = any(word in ticket for word in NEGATIVE_KEYWORDS)
    positive = any(word in ticket for word in POSITIVE_KEYWORDS)
    if negative:
        return "负向"
    if positive:
        return "正向"
    return "中性"


def triage(ticket: str, *, refund_first: bool = True) -> dict[str, str]:
    """离线规则抽取，返回 demo 约定的四个字段。"""
    order = V3_CATEGORY_ORDER if refund_first else V2_CATEGORY_ORDER
    category = _match_category(ticket, order)
    return {
        "category": category,
        "priority": _match_priority(ticket),
        "sentiment": _match_sentiment(ticket),
        "summary": SUMMARY_BY_CATEGORY[category],
    }


def triage_json(ticket: str, *, refund_first: bool = True) -> str:
    return json.dumps(triage(ticket, refund_first=refund_first), ensure_ascii=False)


def expected_for(ticket: str) -> dict[str, Any]:
    """生成 demo 数据集的 ground truth（与 v3 规则一致）。"""
    return triage(ticket, refund_first=True)
