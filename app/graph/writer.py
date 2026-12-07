"""报告写作：把证据交给模型成文，规则版兜底。

职责
    - 以「研究问题 + 编号证据」为输入，让模型写一份有结构的报告；
    - 解析模型用到的引用编号，把它映射回证据行；
    - 模型不可用、超时、输出为空时，退回规则版 ``build_report()``。

为什么必须让模型来写
    规则版只能把证据原句按相关度堆在一起，读起来像摘录，**不会回答研究问题**。
    真正要的是「针对每个问题给出判断，并标注依据」——这需要模型组织语言，
    但依据仍必须是给定的证据，不能自由发挥。

边界
    - 模型只负责组织与判断，事实来源只能是传入的证据；
    - 引用编号由我们分配，模型只能引用已有编号，不能自造；
    - 校验仍由 verifier 做「引用句是否在原文里」，与谁写的无关。
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.core.logging import get_logger
from app.graph.budget import LlmUsage, estimate_tokens, usage_from_payload

logger = get_logger(__name__)

_MAX_EVIDENCES = 24
_QUOTE_CHARS = 220

PROMPT = """你是资深研究助理，请根据给定资料写一份中文研究报告。

报告结构（严格按这个顺序）：
1. 开头「## 结论」，两种形态按课题类型二选一：
   - **选型/比价类**（问「该选哪个」「谁更便宜」）：给出「什么规模/什么条件下选谁」的判断；
   - **影响/趋势/行业类**（问「会带来什么变化」「行业会怎样」）：说清**正在发生什么变化、
     谁受益谁受损、变化靠什么机制传导**。这种情况下**不要**写「推荐选用 X」「应优先试点」
     这类采购建议——读者要的是判断趋势，不是采购清单。
2. 紧接着一张表，列随课题类型变：
   - 选型类：场景 | 推荐方案 | 关键依据；
   - 影响类：**变化 | 支撑证据 | 行业影响**（写清楚这个变化改变了什么，
     例如点击率、广告位收益、内容授权、岗位需求）。
3. 然后逐个研究问题展开。每个问题用**短标题**（不超过 14 字，如「## 1. 广告位规则」
   「## 2. 内容授权」），不要直接抄问题原句。
4. 每个问题小节固定三段：
   - 先给 1–2 句结论；
   - 再给支撑事实/数据，**可对比时**才用 Markdown 表格；
   - 最后一行「数据缺口：…」写明还缺什么、为什么缺（没有缺口就省略这一行）。

**表格使用规则（很重要）**：
- 只有「两个及以上对象、在同一组维度上并列对比」时才用表格；单对象罗列属性用列表或句子。
- 表格里至少要有一列的值**彼此不同**：如果某一列每行都一样（例如四个模型的窗口都写 1M），
  这张表就没有信息量，改写成一句话（「四个模型均为 1M」）。
- **表格不要放「依据 / 出处 / 来源 / 引用」这类列**：引用编号写在表格前后的句子里，
  或写在首列的对象名旁边。表格只放事实本身。
- **每一列都必须有证据填得满**：某列大多数格子只能写「未载 / 不详 / 未知」时，
  说明这列不该存在——直接删掉这一列，不要用它占位。宁可少一列，也不要交一张
  一半是空白的表（实测模型给「术语演变」建了「年代」列，五行全是「未载」）。
- 一张表最多 5 行；超过说明该拆成两段文字。

写作约束：
- **每个论断都必须能由它引用的那句原文直接支撑**：引用后要能指着那句话读出这个结论。
  引用句里没有的信息（数字、对比、成本结构、因果），一律不写进论断；需要外推时，
  要么降级成「若…则…」的条件句并标明依据，要么干脆不写。
- **不许把一条证据当万能钥匙**：同一编号最多支撑相邻的两处论断；同一个 [n] 反复出现
  在成本、治理、性能三个小节，说明引用是套上去的，不是读出来的。
- **一手来源优先**：官方文档、定价页、论文、代码仓的摘录可以下强判断；
  二手科普（博客、问答、教程）只能支撑「常见做法是…」这类弱表述。
- 每条事实性结论后紧跟引用编号，形如 [1]；编号只能取给定资料的编号。
- 关键结论用 **加粗**，每节最多一处；表格单元格不超过 20 字。
- 禁止用「现有资料不足以回答」作为小节的全部内容：已知什么先写清楚，缺什么再写在「数据缺口」。
- 只用给定资料，不得编造数字或来源；没有资料的维度直接不写，不要用常理补齐。
- **不要评论检索过程或资料质量**：不写「检索 lost 命中的是词典条目」「资料未覆盖」这类元评论，
  也不要罗列你排除了哪些页面；只写结论与依据。
- 全文 700–1100 字，不要输出代码块。

研究课题：{topic}

研究问题：
{questions}

资料（每条：[编号] 摘录 —— 来源标题 url）：
{evidences}

现在直接输出 Markdown 报告正文。"""


def _format_evidences(evidences: list[dict[str, Any]]) -> str:
    """把证据渲染成提示词里的编号清单。"""
    lines = []
    for item in evidences:
        quote = str(item["quote"]).replace("\n", " ")[:_QUOTE_CHARS]
        lines.append(f"[{item['n']}] {quote} —— {item.get('title') or ''} {item.get('url') or ''}")
    return "\n".join(lines)


def renumber_citations(markdown: str, valid: set[int]) -> tuple[str, dict[int, int]]:
    """把正文里的引用编号重排成 1..k 连续。

    :param markdown: 模型输出正文。
    :param valid: 证据里真实存在的编号集合。
    :return: ``(新正文, 旧编号 -> 新编号)``。

    为什么必须重排：证据是按序号 1..N 喂给模型的，但模型只会引用其中一部分，
    正文里就出现 [19][2][15] 这种跳号，读者无从对应。重排后引用列表就是 1,2,3…。
    模型自造的编号（不在证据里）直接删掉，避免出现指不到的引用。
    """
    mapping = {old: index + 1 for index, old in enumerate(sorted(valid))}

    def replace(match: re.Match[str]) -> str:
        new = mapping.get(int(match.group(1)))
        return f"[{new}]" if new else ""

    return re.sub(r"\[(\d{1,2})\]", replace, markdown), mapping


#: 表格里出现这些词，说明这一格只是「没数据」的占位，对读者没有信息量。
#: 「未载」是实测漏网的一个：模型会建一列「年代」再逐格填「未载」，
#: 于是报告里出现一整列空表，看起来像资料极差（其实只是它不该建这一列）。
_PLACEHOLDER = re.compile(
    r"资料未说明|未说明|未覆盖|无法判断|暂无法|资料不足|不明确|未知|未载|未提供|未给出|不详|暂无|N/?A|无数据"
)
_SEPARATOR = re.compile(r"^\|[\s:|-]+\|$")


#: 结论段里可能出现的模型名；用它在正文里核对「结论提到的型号有没有被展开」。
_MODEL_NAME = re.compile(
    r"\b(GPT|Claude|Gemini|DeepSeek|Llama|Qwen|Kimi|GLM|Grok)[-\s]?[A-Za-z0-9.]*", re.I
)


def prune_unbacked_conclusion(markdown: str) -> str:
    """删掉结论里「正文从未展开过的型号」所在的那句话。

    真实失败案例：结论推荐「GPT-6.2 Astra / GPT-6.2 Sol」，正文从
    「## 1.」往后一次都没出现这两个名字——结论凭空多出两个型号，读者无从核对。
    宁可结论少一句，也不要出现无出处的推荐。

    :param markdown: 报告正文。
    :return: 处理后的正文；没有结论段或删完为空时原样返回。
    """
    match = re.search(r"^##\s*结论\s*$", markdown, re.M)
    if not match:
        return markdown
    start = match.end()
    nxt = re.search(r"^##\s+", markdown[start:], re.M)
    end = start + (nxt.start() if nxt else len(markdown) - start)
    conclusion = markdown[start:end]
    body = markdown[: match.start()] + markdown[end:]

    sentences = re.split(r"(?<=[。！？])", conclusion)
    kept: list[str] = []
    removed = 0
    for sentence in sentences:
        names = [m.group(0).strip() for m in _MODEL_NAME.finditer(sentence)]
        if names and any(name.lower() not in body.lower() for name in names):
            removed += 1
            continue
        kept.append(sentence)
    new_conclusion = "".join(kept).strip()
    if not new_conclusion or removed == 0:
        return markdown
    return markdown[:start] + "\n" + new_conclusion + "\n" + markdown[end:]


def balance_bold(markdown: str) -> str:
    """把落单的 ``**`` 抹掉，避免出现「** 这一判断…」这种裸露标记。

    为什么会有落单：结论段删句时可能删掉粗体的开头，后半句就只剩一个 ``**``；
    渲染出来是字面的星号，读者看到的是格式错误而不是重点。

    :param markdown: 报告正文。
    :return: 每行 ``**`` 个数为偶数（落单的那个被删掉）的正文。
    """
    out: list[str] = []
    for line in markdown.split("\n"):
        if line.count("**") % 2 == 1:
            # 删掉最后一处孤立的 **，保留其余成对的粗体
            index = line.rfind("**")
            line = line[:index] + line[index + 2 :]
        out.append(line)
    return "\n".join(out)


def strip_citation_column(markdown: str) -> str:
    """把表格里的「依据 / 出处 / 来源 / 引用」列整列删掉。

    为什么在代码里兜底：提示词要求不放这一列，但模型仍会加回来（这是它训练时见惯的格式）。
    用户要的是表格只放事实，引用写在表格前后的句子里——那一列除了重复角标没有信息量，
    还会把表格挤到需要横向滚动。

    :param markdown: 报告正文（Markdown）。
    :return: 去掉该列后的正文；没有这类列时原样返回。
    """
    names = ("依据", "出处", "来源", "引用", "参考")
    out: list[str] = []
    lines = markdown.split("\n")
    drop_index: int | None = None

    for line in lines:
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            drop_index = None  # 离开表格就重置
            out.append(line)
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if drop_index is None and any(name in cell for cell in cells for name in names):
            drop_index = next(
                i for i, cell in enumerate(cells) if any(name in cell for name in names)
            )
        if drop_index is not None:
            cells = cells[:drop_index] + cells[drop_index + 1 :]
            out.append("| " + " | ".join(cells) + " |")
        else:
            out.append(line)
    return "\n".join(out)


def strip_placeholder_rows(markdown: str) -> str:
    """处理表格里的「资料未说明」占位。

    规则不是整行删掉——对比表里常常只有一侧缺数据，删掉整行会丢掉已知的那一侧。
    所以：
    1. 占位单元格替换成 ``—``；
    2. 如果一行里除首列外**全是** ``—``，这行没有信息量，整行删掉。

    :param markdown: 模型输出正文。
    :return: 清洗后的正文；表头与分隔行原样保留。
    """
    lines: list[str] = []
    for line in markdown.split("\n"):
        stripped = line.strip()
        if not stripped.startswith("|") or _SEPARATOR.match(stripped):
            lines.append(line)
            continue

        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        cleaned = ["—" if _PLACEHOLDER.search(cell) else cell for cell in cells]
        if all(cell == "—" for cell in cleaned[1:]):
            continue  # 整行都缺数据
        lines.append("| " + " | ".join(cleaned) + " |")
    return "\n".join(lines)


def strip_empty_columns(markdown: str, *, ratio: float = 0.6) -> str:
    """删掉「几乎所有单元格都是占位」的表格列。

    实测：模型给「术语演变」表建了一列「年代」，五行的年代全是「未载」——
    读者看到的是一整列空白，会误以为资料极差，其实只是这列根本不该存在。
    保留规则：首列永远保留（它是行标签），其余列占位比例超过阈值就整列删除。

    :param markdown: 报告正文（Markdown）。
    :param ratio: 占位单元格占比达到该值即删除该列。
    :return: 去掉空列后的正文。
    """

    def is_row(line: str) -> bool:
        text = line.strip()
        return text.startswith("|") and text.endswith("|")

    def cells_of(line: str) -> list[str]:
        return [cell.strip() for cell in line.strip().strip("|").split("|")]

    def rebuild(block: list[str]) -> list[str]:
        rows = [cells_of(line) for line in block]
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        data_rows = [row for index, row in enumerate(rows) if index == 0 or not _SEPARATOR.match(
            "| " + " | ".join(row) + " |"
        )]
        body_rows = data_rows[1:] or data_rows
        keep = [0]
        for column in range(1, width):
            filled = [row[column] for row in body_rows if row[column]]
            if not filled:
                continue
            placeholders = sum(
                1
                for cell in filled
                if _PLACEHOLDER.search(cell) or cell.strip() in {"—", "-", "–"}
            )
            if placeholders / len(filled) < ratio:
                keep.append(column)
        if len(keep) == width:
            return block
        rebuilt: list[str] = []
        for line in block:
            row = cells_of(line)
            row = row + [""] * (width - len(row))
            if _SEPARATOR.match(line.strip()):
                rebuilt.append("| " + " | ".join("---" for _ in keep) + " |")
            else:
                rebuilt.append("| " + " | ".join(row[column] for column in keep) + " |")
        return rebuilt

    output: list[str] = []
    lines = markdown.split("\n")
    index = 0
    while index < len(lines):
        if not is_row(lines[index]):
            output.append(lines[index])
            index += 1
            continue
        block: list[str] = []
        while index < len(lines) and is_row(lines[index]):
            block.append(lines[index])
            index += 1
        output.extend(rebuild(block))
    return "\n".join(output)


def parse_used_citations(markdown: str) -> list[int]:
    """取出正文里用到的引用编号（去重、升序）。"""
    numbers = {int(m) for m in re.findall(r"\[(\d{1,2})\]", markdown)}
    return sorted(numbers)


def strip_fence(markdown: str) -> str:
    """去掉模型偶尔包在外面的 ``` 代码块。"""
    text = markdown.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


async def llm_write_report(
    *,
    topic: str,
    questions: list[str],
    evidences: list[dict[str, Any]],
    llm: tuple[str, str, str],
    profile_brief: str = "",
    timeout: float = 90.0,
) -> tuple[str, list[int], LlmUsage] | None:
    """让模型写报告。

    :param topic: 研究课题。
    :param questions: 子问题列表。
    :param evidences: 带编号的证据，需含 ``n/quote/title/url``。
    :param llm: ``(base_url, api_key, model)``。
    :param timeout: 请求超时（秒），写作比拆题慢，给得多一些。
    :return: ``(markdown, 用到的编号, 用量)``；失败返回 ``None`` 由调用方兜底。
        写作是整个流程里最贵的一次调用，token 必须回传，否则预算与成本会严重低估。
    """
    if not evidences:
        return None

    base_url, api_key, model = llm
    prompt = PROMPT.format(
        topic=topic,
        questions="\n".join(f"{i + 1}. {q}" for i, q in enumerate(questions)),
        evidences=_format_evidences(evidences[:_MAX_EVIDENCES]),
    )
    # 研究画像：告诉写作层「这类课题该写成什么形态」。
    # 不接这一段，盘点题会被写成选型报告（结论+决策表）。
    if profile_brief:
        prompt = f"{prompt}\n\n【本次课题的研究画像（按它决定结构）】\n{profile_brief}"

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "temperature": 0.3,
                    "messages": [
                        {"role": "system", "content": "你只输出 Markdown 报告正文。"},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            response.raise_for_status()
            payload = response.json()
        content = payload["choices"][0]["message"]["content"]
        usage = usage_from_payload(payload)
        if usage.total == 0:
            estimate = estimate_tokens(prompt, content)
            usage = LlmUsage(prompt=estimate * 3 // 4, completion=estimate // 4)
    except Exception as exc:  # noqa: BLE001 - 任何失败都回退规则版
        logger.warning("writer.llm_failed", extra={"error": str(exc)})
        return None

    markdown = strip_fence(content)
    if len(markdown) < 80:
        logger.warning("writer.too_short", extra={"length": len(markdown)})
        return None

    used = [n for n in parse_used_citations(markdown) if 1 <= n <= len(evidences)]
    return markdown, used, usage


def build_prompt_preview(topic: str, questions: list[str], evidences: list[dict[str, Any]]) -> str:
    """调试用：返回实际发给模型的提示词（不含密钥）。"""
    return PROMPT.format(
        topic=topic,
        questions="\n".join(f"{i + 1}. {q}" for i, q in enumerate(questions)),
        evidences=_format_evidences(evidences[:_MAX_EVIDENCES]),
    )


def dump_evidences(rows: list[dict[str, Any]]) -> str:
    """调试用：把证据列表序列化成可读 JSON。"""
    return json.dumps(rows, ensure_ascii=False, indent=2)
