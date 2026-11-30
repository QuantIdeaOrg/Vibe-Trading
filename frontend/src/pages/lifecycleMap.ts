/**
 * Static geometry and relationships for the lifecycle map.
 *
 * Kept apart from `pipelineStages.ts` on purpose: that file says what each
 * stage *is*, this one says where it sits and what it connects to. Merging them
 * would mean every copy edit to a stage description also risks moving a box.
 *
 * Layout is five columns, each stacking its stages vertically. A first attempt
 * arranged the groups in two rows of three, which left a large hole under the
 * first two groups and pushed the third one off the right edge of any window
 * narrower than 900px. Columns keep every edge either vertical or a short
 * horizontal hop between neighbours.
 *
 * Coordinates are hand-written. The diagram has a dozen fixed nodes that never
 * move, so a layout engine would be solving a problem this page does not have -
 * and an automatic one would rearrange the whole map when a single note changed
 * length.
 *
 * Editor note: y grows downward, nodes are 96x68, group headers occupy the top
 * 34px of their container.
 */

import type { Support } from "./pipelineStages";

/** Five regions, following the workflow rather than the stage numbering. */
export type GroupId = "research" | "discovery" | "strategy" | "promotion" | "operations";

export interface GroupBox {
  id: GroupId;
  /** Displayed as "01 · Research". */
  ordinal: string;
  title: string;
  /** One line under the title, explaining why the stages belong together. */
  note: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface FlowNode {
  id: string;
  /**
   * Link to `STAGES`. Absent for routes through the pipeline that are not
   * stages of it - "use existing factors" is one such route.
   */
  stageId?: number;
  group: GroupId;
  /** Short label; the full name lives in `STAGES`. */
  label: string;
  x: number;
  y: number;
  /** Shown instead of stage content when `stageId` is absent. */
  standalone?: {
    summary: string;
    tasks: readonly string[];
    link?: string;
  };
}

export type EdgeType = "normal" | "branch" | "merge" | "feedback";

export interface FlowEdge {
  id: string;
  source: string;
  target: string;
  type: EdgeType;
  label?: string;
  /**
   * What a reader learns by clicking the edge: one connection, several
   * outcomes. This is the layer a bare arrow cannot carry.
   */
  conditions?: readonly { when: string; then: string }[];
}

export const NODE_WIDTH = 96;
export const NODE_HEIGHT = 68;

/** Horizontal pitch between group columns. */
const COL = 196;
/** Left edge of the first group. */
const LEFT = 16;

export const GROUPS: readonly GroupBox[] = [
  {
    id: "research",
    ordinal: "01",
    title: "Research",
    note: "问题与材料",
    x: LEFT,
    y: 16,
    width: 180,
    height: 178,
  },
  {
    id: "discovery",
    ordinal: "02",
    title: "Discovery",
    note: "两条并列路径",
    x: LEFT + COL,
    y: 16,
    width: 180,
    height: 178,
  },
  {
    id: "strategy",
    ordinal: "03",
    title: "Strategy Research",
    note: "构建 → 回测 → 验证 → 优化",
    x: LEFT + COL * 2,
    y: 16,
    width: 180,
    height: 310,
  },
  {
    id: "promotion",
    ordinal: "04",
    title: "Promotion",
    note: "逐级放行",
    x: LEFT + COL * 3,
    y: 16,
    width: 180,
    height: 244,
  },
  {
    id: "operations",
    ordinal: "05",
    title: "Operations",
    note: "运行与反馈",
    x: LEFT + COL * 4,
    y: 16,
    width: 180,
    height: 178,
  },
];

/** Centre a node inside its column. */
const at = (column: number, y: number) => ({
  x: LEFT + COL * column + (180 - NODE_WIDTH) / 2,
  y,
});

const ROW_1 = 58;
const ROW_2 = 122;
const ROW_3 = 186;
const ROW_4 = 250;

export const NODES: readonly FlowNode[] = [
  { id: "n1", stageId: 1, group: "research", label: "研究假设", ...at(0, ROW_1) },
  { id: "n2", stageId: 2, group: "research", label: "数据准备", ...at(0, ROW_2) },

  { id: "n3", stageId: 3, group: "discovery", label: "因子挖掘", ...at(1, ROW_1) },
  {
    id: "n3b",
    group: "discovery",
    label: "已有因子",
    ...at(1, ROW_2),
    standalone: {
      summary: "跳过挖掘，直接使用因子库或外部研究中的现成因子。",
      tasks: ["从 Factor Zoo 选因子", "引入 Alpha158 / GTJA 等成熟因子集", "导入外部研究成果"],
      link: "/alpha-zoo",
    },
  },

  { id: "n4", stageId: 4, group: "strategy", label: "策略构建", ...at(2, ROW_1) },
  { id: "n5", stageId: 5, group: "strategy", label: "回测", ...at(2, ROW_2) },
  { id: "n6", stageId: 6, group: "strategy", label: "验证", ...at(2, ROW_3) },
  { id: "n7", stageId: 7, group: "strategy", label: "策略优化", ...at(2, ROW_4) },

  { id: "n8", stageId: 8, group: "promotion", label: "策略评审", ...at(3, ROW_1) },
  { id: "n9", stageId: 9, group: "promotion", label: "模拟盘", ...at(3, ROW_2) },
  { id: "n10", stageId: 10, group: "promotion", label: "实盘部署", ...at(3, ROW_3) },

  { id: "n11", stageId: 11, group: "operations", label: "实盘监控", ...at(4, ROW_1) },
  { id: "n12", stageId: 12, group: "operations", label: "迭代管理", ...at(4, ROW_2) },
];

export const EDGES: readonly FlowEdge[] = [
  { id: "e1-2", source: "n1", target: "n2", type: "normal" },

  { id: "e2-3", source: "n2", target: "n3", type: "branch", label: "挖掘" },
  {
    id: "e2-3b",
    source: "n2",
    target: "n3b",
    type: "branch",
    label: "用现成",
    conditions: [
      { when: "研究方向已有成熟因子", then: "直接用 Alpha158 / GTJA191 等，跳过挖掘" },
      { when: "只想验证组合效果", then: "从因子库选几个已知有效的因子" },
    ],
  },

  { id: "e3-4", source: "n3", target: "n4", type: "merge" },
  { id: "e3b-4", source: "n3b", target: "n4", type: "merge" },

  { id: "e4-5", source: "n4", target: "n5", type: "normal" },
  { id: "e5-6", source: "n5", target: "n6", type: "normal" },

  {
    id: "e6-7",
    source: "n6",
    target: "n7",
    type: "branch",
    label: "需要优化",
    conditions: [
      { when: "参数不稳定", then: "调整窗口、阈值，回到回测" },
      { when: "因子失效", then: "回到阶段 3，换因子" },
      { when: "组合表现不佳", then: "回到阶段 4，改选股或权重" },
      { when: "数据问题", then: "回到阶段 2，修数据" },
    ],
  },
  {
    id: "e7-4",
    source: "n7",
    target: "n4",
    type: "feedback",
    label: "重新构建",
  },
  {
    id: "e7-6",
    source: "n7",
    target: "n6",
    type: "feedback",
    label: "重新验证",
  },

  {
    id: "e6-8",
    source: "n6",
    target: "n8",
    type: "branch",
    label: "通过",
    conditions: [
      { when: "全部验证通过", then: "进入评审" },
      { when: "有条件通过", then: "补充验证后重新评审" },
      { when: "未通过", then: "回到优化，或终止" },
    ],
  },

  { id: "e8-9", source: "n8", target: "n9", type: "normal", label: "PASS" },
  { id: "e9-10", source: "n9", target: "n10", type: "normal" },
  { id: "e10-11", source: "n10", target: "n11", type: "normal" },

  { id: "e11-12", source: "n11", target: "n12", type: "normal" },
  {
    id: "e12-1",
    source: "n12",
    target: "n1",
    type: "feedback",
    label: "重新研究",
    conditions: [
      { when: "CONTINUE", then: "继续运行，不回到研究" },
      { when: "OPTIMIZE", then: "进入阶段 7 优化" },
      { when: "PAUSE", then: "暂停，等待调查" },
      { when: "RETIRE", then: "退役归档，闭环结束" },
    ],
  },
];

/** Nodes plus the stage content they point at, for the detail panel. */
export function nodeById(id: string): FlowNode | undefined {
  return NODES.find((n) => n.id === id);
}

/** Support level for a node, or undefined for route nodes that are not stages. */
export function supportOf(
  node: FlowNode,
  lookup: (id: number) => Support | undefined,
): Support | undefined {
  return node.stageId === undefined ? undefined : lookup(node.stageId);
}

/** Total canvas size, derived so the SVG viewBox cannot drift from the boxes. */
export const CANVAS = {
  width: Math.max(...GROUPS.map((g) => g.x + g.width)) + 16,
  height: Math.max(...GROUPS.map((g) => g.y + g.height)) + 16,
} as const;
