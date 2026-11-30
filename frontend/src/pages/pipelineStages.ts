/**
 * The twelve stages from idea to live trading, and what this project does about each.
 *
 * Two things are being described at once, and keeping them apart matters:
 *
 *   1. The stage itself — what a quant researcher actually does, taken from
 *      `design/strategy-template/pipeline.md`. That document is general; it
 *      would read the same for any platform.
 *   2. What `support` says — whether *this* codebase does anything for that
 *      stage. That is the part with an expiry date.
 *
 * The support level is deliberately unflattering. Four stages have no
 * implementation at all, and seven are partial because their evaluation exists
 * but their execution does not: factors are scored by IC, no portfolio is ever
 * built, and nothing reaches an order. A page that claimed otherwise would be
 * read once and distrusted afterwards.
 *
 * Guidance is static by design. Every field here is a statement about the
 * platform, not about the reader's work in progress, so none of it needs a
 * backend.
 */

/** How much of a stage this project covers. */
export type Support =
  /** Implemented end to end; usable without leaving the system. */
  | "supported"
  /** Partially implemented, or implemented for one side (evaluation without execution). */
  | "partial"
  /** Nothing here. The stage is done outside the system, or not at all. */
  | "none";

export interface Stage {
  /** Position in the pipeline, 1-12. */
  id: number;
  /** Display name. */
  name: string;
  /** English name, kept because the source document pairs them. */
  nameEn: string;
  /** One sentence a reader can scan before deciding to open the stage. */
  summary: string;
  /** The concrete work, condensed from the source document's task table. */
  tasks: readonly string[];
  /** Artefacts that should exist when the stage ends. */
  outputs: readonly string[];
  /** What has to be true before moving on. */
  done: string;
  /** How this project does it, or that it does not. */
  project: string;
  /** Coverage level. */
  support: Support;
  /** Route to open, when this project has somewhere to go. */
  link?: string;
}

export const STAGES: readonly Stage[] = [
  {
    id: 1,
    name: "研究方向与研究假设",
    nameEn: "Research Initiation",
    summary: "先把想法变成一句可证伪的话，再决定值不值得做。",
    tasks: [
      "确定研究方向（动量、反转、宏观、行业轮动、套利）",
      "分析市场结构与投资机会",
      "收集论文、研报、开源策略",
      "生成明确的研究假设",
      "可行性评估：数据、交易机制、成本",
      "定义搜索空间：模板维度与参数范围",
    ],
    outputs: ["Research Hypothesis", "Research Plan", "Search Space"],
    done: "假设明确且可验证，所需数据基本可获得。",
    project:
      "可以在对话里直接描述方向，factor-mining 会把它提炼成假设并给出 economic_logic。但「这句话是否可证伪」目前没有校验，需要人工把关。",
    support: "partial",
    link: "/agent",
  },
  {
    id: 2,
    name: "数据准备与数据验证",
    nameEn: "Data Engineering",
    summary: "数据不对，后面全错——这一步的价值在于排除，而不是收集。",
    tasks: [
      "数据源选择与获取",
      "缺失值、异常值、重复值处理",
      "交易日对齐、频率转换",
      "复权处理",
      "完整性、一致性、连续性检查",
      "防止未来函数：公告时间、滞后处理",
      "训练集 / 验证集 / 测试集划分",
    ],
    outputs: ["Data Snapshot", "Data Quality Report", "数据集版本"],
    done: "完整性、时间正确性和可用性达到研究要求。",
    project:
      "本地仓 11 个数据集，daily_kline / adj_factor / daily_basic 均为 703 个分区（2024-01-02..2026-11-27）。local-ingest 提供 status / run / jobs / auto 四条命令，data_coverage 工具能回答「这个窗口本地能不能供数」。未来函数检查在生成 prompt 里有约束，但没有运行时校验。",
    support: "supported",
    link: "/data",
  },
  {
    id: 3,
    name: "因子研究与因子挖掘",
    nameEn: "Factor Discovery",
    summary: "评价的是信息有效性，不是策略收益——两者之间隔着组合构建。",
    tasks: [
      "因子发现：传统、论文、AI 生成",
      "因子构建：公式、算子、窗口、字段",
      "横截面或时序计算",
      "有效性评价：IC / ICIR / Rank IC / t 值",
      "分层分析：分位数收益、单调性",
      "稳定性：跨年份、跨市场状态",
      "相关性：冗余、相似、正交",
      "筛选与入库",
    ],
    outputs: ["Factor Definition", "Evaluation Report", "Factor Repository"],
    done: "计算正确、无数据泄漏，达到对应因子类型的评价标准。",
    project:
      "factor-mining 跑 propose → generate → evaluate 循环，产出因子代码、IC 与 verdict，写入 research-artifacts。当前 20 条假设全部 refuted，IC 在 ±0.035 以内——说明流程通了，但还没有挖到有效的东西。",
    support: "supported",
    link: "/research-lab",
  },
  {
    id: 4,
    name: "策略构建",
    nameEn: "Strategy Construction",
    summary: "把因子变成可执行的配置：选哪些、怎么排、多久换一次。",
    tasks: [
      "确定策略类型（单因子、多因子、趋势、套利）",
      "选择策略模板",
      "绑定因子及其参数",
      "定义买卖持有条件",
      "绑定股票池",
      "组合构建：选股数、权重",
      "调仓规则",
      "风险规则：止损、仓位",
      "冻结为策略版本",
    ],
    outputs: ["Strategy Configuration", "Strategy Version", "Specification"],
    done: "配置完整、参数合法、依赖存在，能被回测引擎执行。",
    project:
      "没有这一层。系统只到因子，没有「因子 + 选股规则 + 调仓规则」的组合体。design/strategy-template 给出了七维模板的设计，但尚未实现。",
    support: "none",
  },
  {
    id: 5,
    name: "策略回测",
    nameEn: "Backtesting",
    summary: "回测结果不是通过的证明，只是进入验证的依据。",
    tasks: [
      "回测环境：区间、初始资金、基准",
      "交易规则模拟：买卖、撮合、调仓",
      "交易成本：手续费、滑点、冲击",
      "交易限制：涨跌停、停牌、T+1、流动性",
      "持仓与交易记录",
      "收益与风险计算",
      "绩效归因：因子、行业、交易贡献",
    ],
    outputs: ["Equity Curve", "Trade Records", "Holdings", "Metrics"],
    done: "完整执行、符合预定规则、结果可复现。",
    project:
      "alpha_bench 只做因子层评测（IC、分层、多空），没有持仓序列、没有撮合、没有交易成本。也就是说：能回答「因子有没有信号」，不能回答「策略赚不赚钱」。",
    support: "partial",
    link: "/alpha-zoo",
  },
  {
    id: 6,
    name: "策略验证",
    nameEn: "Validation",
    summary: "专门用来证伪自己：过拟合、数据泄漏、偶然收益。",
    tasks: [
      "样本外验证",
      "滚动验证（Walk Forward）",
      "时间稳定性",
      "市场状态验证：牛 / 熊 / 震荡",
      "参数邻域稳定性",
      "成本敏感性",
      "统计显著性：Bootstrap、多重检验",
      "基准比较与容量验证",
    ],
    outputs: ["Validation Report", "Robustness Report", "Overfitting Assessment"],
    done: "通过适用于自身策略类型的验证门槛。",
    project:
      "run_bench_strict 支持样本外与稳健性检查（deflated Sharpe、多重检验修正），refine 工具能做参数邻域搜索。但都停留在因子层，没有策略层的 capacity 与成本敏感性。",
    support: "partial",
  },
  {
    id: 7,
    name: "策略优化",
    nameEn: "Optimization",
    summary: "优化不等于调参——换因子、换信号、换频率都是优化。",
    tasks: [
      "参数优化：窗口、阈值、权重",
      "因子增删替换",
      "信号条件调整",
      "组合优化：选股数、权重",
      "频率优化：日 / 周 / 月",
      "风险优化",
      "Regime 适配",
      "多策略融合",
    ],
    outputs: ["New Version", "Optimization Report", "Parent-Child Relationship"],
    done: "优化有充分对比证据，并重新经过验证。",
    project:
      "refine 工具能对单个因子做参数邻域搜索，并记录父子关系。但没有策略版本的概念，所以「优化」的对象只能是因子，不是策略。",
    support: "partial",
  },
  {
    id: 8,
    name: "策略评审与准入",
    nameEn: "Review & Approval",
    summary: "三种结论：通过、有条件通过、拒绝——不能只有「不通过」。",
    tasks: [
      "审查研究假设的合理性",
      "审查回测与样本外表现",
      "审查统计显著性",
      "审查成本与容量",
      "审查风险控制规则",
      "审查依赖关系",
      "确定模拟盘要求",
    ],
    outputs: ["Approval", "Promotion Decision", "准入报告"],
    done: "获得明确的准入结论（PASS / CONDITIONAL / REJECT）。",
    project:
      "没有评审流程。research-artifacts 有 verification_status 字段，但那是单条结论的状态，不是「这个策略能否上线」的判定。",
    support: "none",
  },
  {
    id: 9,
    name: "模拟盘运行",
    nameEn: "Paper Trading",
    summary: "检验的是一致性：实时结果和回测的偏差有多大。",
    tasks: [
      "实时数据接入",
      "实时信号计算",
      "模拟订单与成交",
      "持仓与资金管理",
      "实时风险监控",
      "与回测结果对比",
    ],
    outputs: ["Paper Records", "实时净值", "回测偏差报告"],
    done: "观察期内运行稳定，偏差在可接受范围。",
    project:
      "有 paper-trading 页面，但它的输入是已完成的回测，不是实时行情——是一个展示层，不是运行时。没有实时数据接入，也没有信号调度。",
    support: "partial",
    link: "/paper-trading",
  },
  {
    id: 10,
    name: "实盘准入与部署",
    nameEn: "Live Deployment",
    summary: "策略、账户、风控、运维四项都通过才能上线。",
    tasks: [
      "资金配置",
      "交易账户与通道",
      "固定策略版本与配置",
      "执行检查：委托、撤单、成交、重试",
      "风控检查：仓位、回撤、限额",
      "故障恢复",
      "日志、告警、监控",
      "应急机制：暂停、平仓、人工接管",
    ],
    outputs: ["Deployment Package", "Live Version", "Execution Config"],
    done: "策略、账户、交易、风控、运维均通过上线检查。",
    project: "没有实盘通道，也没有交易账户体系。这一层完全在系统之外。",
    support: "none",
  },
  {
    id: 11,
    name: "实盘运行与监控",
    nameEn: "Live Monitoring",
    summary: "重点看偏差：实际收益、成交价、持仓、风险暴露与预期的差距。",
    tasks: [
      "行情与信号监控",
      "订单、成交监控",
      "持仓监控",
      "收益与基准比较",
      "回撤、波动率、风险暴露",
      "滑点、成交率、交易成本",
      "异常监控与告警",
      "因子 IC 衰减检测",
    ],
    outputs: ["Live Performance Report", "Risk Report", "Alert Records"],
    done: "无未处理的严重异常，或处于授权的受控状态。",
    project:
      "有 Portfolio 与 Runtime 页面，但数据来源是回测结果与本地任务状态，不是实盘。能看「回测表现如何」，不能看「实盘现在怎么样」。",
    support: "partial",
    link: "/portfolio",
  },
  {
    id: 12,
    name: "策略迭代与生命周期管理",
    nameEn: "Lifecycle Management",
    summary: "四种处置：继续、优化、暂停、退役——每一档都有明确触发条件。",
    tasks: [
      "衰减检测：IC、收益、交易表现变化",
      "市场适应性分析",
      "重新评估原始假设",
      "参数优化与新版本",
      "新旧版本对比与升级",
      "策略暂停与退役",
      "历史归档",
    ],
    outputs: ["Lifecycle Decision", "Version History", "Archive"],
    done: "每一档处置都有明确的触发条件与记录。",
    project:
      "research-artifacts 的机制层设计正是为这件事准备的（机制 × 作用域 × 结论 × next_step），设计已完成但尚未实现。当前 20 条记录只能存，还不能被下一次挖矿读到。",
    support: "none",
    link: "/research-artifacts",
  },
];

/** Stages grouped by how much of them this project covers. */
export const SUPPORT_SUMMARY = {
  supported: STAGES.filter((s) => s.support === "supported").length,
  partial: STAGES.filter((s) => s.support === "partial").length,
  none: STAGES.filter((s) => s.support === "none").length,
} as const;
