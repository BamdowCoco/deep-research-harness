# 质量检查：近期主流大模型（OpenAI、Anthropic、DeepSeek）的能力与定价档位差异

- 运行：`506f9546-aae7-42a1-b3ae-4f6d3a1ea38a`
- 状态：completed　步骤：6　token：27423（输入 9980 / 输出 17443，缓存 1024）
- 费用：8 分

## 1. 子问题

- 数量：5（合规）
- 证据分布：最少 2 条 / 最多 11 条
- 零证据：0 个
- 证据偏薄（<2 条）：0 个
- 疑似重复：0 对

## 2. 证据

- 总条数：33
- 低分（<0.12）：0 条（0%）
- 一手域名占比：12%（4/33）
- 域名数：10，最大单域名占比 18%
- 分布：help.openai.com 6、hub.baai.ac.cn 6、support.claude.com 5、api-docs.deepseek.com 4、raw.githubusercontent.com 3、about.fast.io 2

## 3. 报告

- 字数：2316
- 引用角标：40 处，覆盖 20 个来源
- 编号连续 1..k：是
- 缺口说明（资料未…）：12 处
- 未覆盖问题小节：无
- 检索过程元评论：0 处
- 表格占位行：0

## 4. 步骤耗时与检索统计

| 节点 | 状态 | 耗时 | token | 说明 |
|---|---|---|---|---|
| planner | ok | 9.4s | 2791 |  |
| search | ok | 101.8s | 11084 | 丢弃 {'off_topic': 31}；通道 {'web': 105, 'arxiv': 15, 'github': 9}；抓取 10 篇 |
| evidence_judge | ok | 25.6s | 0 | 证据 33，补搜 6 次 |
| writer | ok | 45.2s | 13548 | 引用 20 处 |
| writer | running | — | 0 | 引用 None 处 |
| verifier | ok | 15ms | 0 |  |

## 5. 值得处理的问题

- 一手来源偏少：结论容易依赖二手解读，建议加强论文/官方文档通道。

## 6. 模型评审

- 子问题 3/5　证据 1/5　报告 1/5
- 结论：证据几乎全部与子问题错位且多为二手来源，报告在自认“数据缺口”的情况下仍给出选型结论，不成立。

**问题**

- 证据与子问题系统性错位：问『Anthropic Claude 各档定位/上下文/输出上限与缓存、batch 计费』的证据里塞的是 about.fast.io（OpenAI 最大输出博客）、learn.microsoft.com（gpt-5.4/5.5 交错思考）、developers.openai.com（GPT-6.2 Astra 推荐）、hub.baai.ac.cn（DeepSeek 安全评测），没有一条来自 anthropic.com/platform.claude.com 的模型卡或定价页。
- 问『DeepSeek 开放平台档位/上下文/缓存命中计费』的 8 条证据中有 5 条是 help.openai.com 的挪威语/丹麦语/斯洛文尼亚语 Enterprise 定价页，与 DeepSeek 无关；另有 cj.sina.com.cn（新浪财经转载）充当 DeepSeek 定价依据，非一手。
- 问『OpenAI 官方文档档位划分/上下文/最大输出/多模态』的证据被 www.nops.io（Claude 定价博客）、api-docs.deepseek.com、hub.baai.ac.cn 占据，唯一接近的 www.fast.io 也非 OpenAI 官方来源。
- 同一 support.claude.com 页面被以简中/繁中/法文三种语言重复摘录四次，分别挂到『基准与能力范围』和『上下文长度』两个子问题下，且原句只是聊天端 200K 上下文提示，既非模型卡基准也非 API 输出上限。
- 关键数值仅来自二手转述：V3/R1 的 0.5/2/8 与 1/4/16 元引 cj.sina.com.cn[14][15]，而非 DeepSeek 定价页；报告据此在结论表中直接推荐『预算敏感选 DeepSeek V3/R1』。
- 证据中出现 GPT-6.2 / Sonnet 5 / Opus 4.8 / deepseek-v4-flash / deepseek-v4.1-flash-1017 等无法在公开一手文档核实的模型名，且 raw.githubusercontent.com 的 price_comments 片段被当作 Anthropic 计费规则来源[6]，来源不明、可追溯性差。
- 报告全文反复出现『摘录能确认的是』『数据缺口：……缺』等检索过程元评论，且把缺口当作正文结论的一部分（第1/2/3/4/5节每条末尾），违反报告规范。
- 结论与证据不匹配：结论段称『三家完整档位、上下文窗口、最大输出与免费额度仍缺，不能给出按规模一刀切的结论』，却在同一段给出包含 5 行推荐的选型表，并断言『有缓存命中且预算敏感时，选择 DeepSeek V3/R1』——该推荐仅由一条新浪转载价格支撑。
- '长上下文文档问答优先 DeepSeek-R1，因 FRAMES 表现亮眼[1]'中 [1] 是 hub.baai.ac.cn 的媒体解读，非 DeepSeek 模型卡/技术报告的评测数值，且报告未给出任何分数，属于以二手定性描述支撑选型。
- 第4节『三家计费差异』表中 OpenAI 的『计价单位=Enterprise 按 token』『缓存计费=未给出』『批处理=未给出』，实际是把三条不完整摘录拼成对比，无法构成三家差异结论；免费额度一行直接空缺。
- 子问题重叠：第4子问题（计费单位/单价/缓存/批处理/免费额度）基本是第2、3子问题内容的合并复述；第5子问题（基准与能力范围）与第1、3子问题中的上下文/多模态描述边界不清，会导致同一证据被重复计入不同子问题。
- 第1子问题把『档位划分+上下文窗口+最大输出+多模态』四件事捆成一个问题，任一要素缺失即无法判定该子问题是否被回答，当前报告正是因此整体失守。

**可执行的改动**

- 重做证据采集：每个子问题只允许挂本厂商一手域名——OpenAI 用 platform.openai.com/docs/models 与 openai.com/index/*模型卡；Anthropic 用 platform.claude.com/docs（models overview、pricing、prompt-caching、batch-processing）与 anthropic.com/news 模型卡；DeepSeek 用 api-docs.deepseek.com（pricing、models）。删除 about.fast.io、www.nops.io、cj.sina.com.cn、hub.baai.ac.cn、help.openai.com 外语页等全部二手或错位条目。
- 把所有无法在官方域名核实的模型名（GPT-6.2 / GPT-6.2 Sol / GPT-6.2 Astra / Sonnet 5 / Opus 4.8 / deepseek-v4-flash 等）逐一回查官方模型列表；查不到的一律从正文、表格和证据中删除，不得以『摘录』名义保留。
- 把第1子问题拆成三条：①OpenAI 在售模型清单与档位命名；②各档上下文窗口与最大输出 token；③各档多模态输入/输出支持。第4子问题改为只做『同一口径横向对照表』，不重复陈述第2、3子问题的规则原文。
- 第2子问题补入 Anthropic 官方 models overview 的每档 context window 与 max output 原句，以及 pricing 页中 cache write 5m/1h 乘数、cache read 乘数、batch 50% 的具体表述，替代当前 raw.githubusercontent.com 的 price_comments 片段。
- 第3子问题改用 api-docs.deepseek.com 定价页原文给出缓存命中/未命中/输出的单位与数值，删除新浪财经转述的 0.5/2/8 与 1/4/16，或将其标注为『二手，仅作旁证，不进入结论』。
- 删除全文所有『数据缺口：……缺』『摘录能确认的是』等过程性表述；缺口统一收敛到文末一节『未能核实项』，且该节内容不得出现在结论与推荐表中。
- 结论段与推荐表二选一：若要保留推荐表，每行必须绑定一条对应厂商官方一手来源且给出具体数值/条款；否则删除整张表，结论只保留『在已验证项上可判定的事项』。
- 删除『长上下文文档问答优先 DeepSeek-R1』这条推荐，除非补上 DeepSeek 模型卡/技术报告中 FRAMES 的具体分数与对比基线；否则改为『未获得可比的官方长上下文评测数值，暂不排序』。
- 第4节对照表的空单元格（OpenAI 缓存/批处理、三家免费额度、DeepSeek 批处理）必须补齐官方原文，补不齐则从表中删除该行/列，而不是留『未给出』并据此下差异结论。
