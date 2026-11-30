import { useState } from "react";
import { ArrowRight, CheckCircle2, CircleDashed, ExternalLink, MinusCircle } from "lucide-react";
import { Link } from "react-router";
import { cn } from "@/lib/utils";
import { STAGES, SUPPORT_SUMMARY, type Stage, type Support } from "./pipelineStages";
import {
  CANVAS,
  EDGES,
  GROUPS,
  NODE_HEIGHT,
  NODE_WIDTH,
  NODES,
  type FlowEdge,
  type FlowNode,
} from "./lifecycleMap";

const SUPPORT_STYLE: Record<Support, { bar: string; dot: string; text: string; label: string }> = {
  supported: { bar: "bg-emerald-500", dot: "bg-emerald-500", text: "text-emerald-700", label: "已实现" },
  partial: { bar: "bg-amber-400", dot: "bg-amber-400", text: "text-amber-700", label: "部分实现" },
  none: { bar: "bg-muted-foreground/30", dot: "bg-muted-foreground/30", text: "text-muted-foreground", label: "未实现" },
};

// The theme stores colours as bare HSL triples (`24 45% 38%`), so inline SVG
// attributes have to wrap them in hsl(). Tailwind's class-based utilities do
// that themselves; `stroke="var(--border)"` does not, and silently paints
// nothing.
const EDGE_STYLE: Record<FlowEdge["type"], { stroke: string; dash?: string }> = {
  normal: { stroke: "hsl(var(--border))" },
  branch: { stroke: "hsl(var(--border))" },
  merge: { stroke: "hsl(var(--border))" },
  feedback: { stroke: "hsl(var(--muted-foreground))", dash: "4 3" },
};

/** Stage content for a node, resolving route nodes through their fallback. */
function contentOf(node: FlowNode): Stage | undefined {
  return node.stageId === undefined ? undefined : STAGES.find((s) => s.id === node.stageId);
}

/** Midpoints for an edge, biased toward whichever axis separates the two boxes. */
function anchors(from: FlowNode, to: FlowNode) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  if (Math.abs(dx) >= Math.abs(dy)) {
    // Horizontal: leave the right edge, arrive on the left edge.
    const rightward = dx > 0;
    return {
      x1: rightward ? from.x + NODE_WIDTH : from.x,
      y1: from.y + NODE_HEIGHT / 2,
      x2: rightward ? to.x : to.x + NODE_WIDTH,
      y2: to.y + NODE_HEIGHT / 2,
      horizontal: true,
      rightward,
    };
  }
  // Vertical: leave the bottom, arrive on the top.
  const downward = dy > 0;
  return {
    x1: from.x + NODE_WIDTH / 2,
    y1: downward ? from.y + NODE_HEIGHT : from.y,
    x2: to.x + NODE_WIDTH / 2,
    y2: downward ? to.y : to.y + NODE_HEIGHT,
    horizontal: false,
    rightward: dx > 0,
  };
}

function edgePath(from: FlowNode, to: FlowNode, edge: FlowEdge) {
  // Return edges take a detour: straight lines would cut through whichever
  // stages sit between the two ends, and a line through three boxes reads as a
  // chain rather than a loop.
  if (edge.type === "feedback" && edge.route === "via-bottom") {
    const y = Math.max(from.y, to.y) + NODE_HEIGHT + 20;
    const xs = from.x + NODE_WIDTH / 2;
    const xt = to.x + NODE_WIDTH / 2;
    return `M ${xs} ${from.y + NODE_HEIGHT} L ${xs} ${y} L ${xt} ${y} L ${xt} ${to.y + NODE_HEIGHT}`;
  }
  if (edge.type === "feedback" && edge.route === "via-left") {
    const x = 6;
    const ys = from.y + NODE_HEIGHT / 2;
    const yt = to.y + NODE_HEIGHT / 2;
    return `M ${from.x} ${ys} L ${x} ${ys} L ${x} ${yt} L ${to.x} ${yt}`;
  }

  const a = anchors(from, to);
  if (a.horizontal) {
    const mx = (a.x1 + a.x2) / 2;
    return `M ${a.x1} ${a.y1} C ${mx} ${a.y1}, ${mx} ${a.y2}, ${a.x2} ${a.y2}`;
  }
  const my = (a.y1 + a.y2) / 2;
  return `M ${a.x1} ${a.y1} C ${a.x1} ${my}, ${a.x2} ${my}, ${a.x2} ${a.y2}`;
}

/**
 * Label placement, chosen so the text never sits on top of its own line:
 * horizontal edges label above the midpoint, vertical edges label to the right,
 * routed edges label at the midpoint of the segment they leave from.
 */
function labelPoint(from: FlowNode, to: FlowNode, edge: FlowEdge) {
  if (edge.type === "feedback" && edge.route === "via-bottom") {
    const y = Math.max(from.y, to.y) + NODE_HEIGHT + 20;
    return { x: (from.x + to.x) / 2 + NODE_WIDTH / 2, y: y - 5, anchor: "middle" as const };
  }
  if (edge.type === "feedback" && edge.route === "via-left") {
    return { x: 10, y: (from.y + to.y) / 2, anchor: "start" as const };
  }
  const a = anchors(from, to);
  if (a.horizontal) {
    return { x: (a.x1 + a.x2) / 2, y: (a.y1 + a.y2) / 2 - 5, anchor: "middle" as const };
  }
  return { x: a.x1 + 6, y: (a.y1 + a.y2) / 2 + 3, anchor: "start" as const };
}

export function PipelineGuide() {
  const [activeNode, setActiveNode] = useState<string>("n3");
  const [activeEdge, setActiveEdge] = useState<string | null>(null);

  const node = NODES.find((n) => n.id === activeNode);
  const edge = EDGES.find((e) => e.id === activeEdge);
  const stage = node ? contentOf(node) : undefined;

  const byId = new Map(NODES.map((n) => [n.id, n]));

  return (
    <div className="mx-auto max-w-[1180px] space-y-5 p-6">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Strategy Lifecycle Map</h1>
        <p className="text-sm text-muted-foreground">从研究想法到策略实盘的完整生命周期。</p>
        <p className="text-xs text-muted-foreground">
          箭头表示业务逻辑上的关系，<strong className="font-medium">不代表系统会自动执行这些流程</strong>。
        </p>
        <div className="flex flex-wrap items-center gap-4 pt-1 text-xs">
          {(["supported", "partial", "none"] as const).map((key) => (
            <span key={key} className="flex items-center gap-1.5">
              <span className={cn("h-2 w-2 rounded-full", SUPPORT_STYLE[key].dot)} />
              <span className={SUPPORT_STYLE[key].text}>
                {SUPPORT_SUMMARY[key]} {SUPPORT_STYLE[key].label}
              </span>
            </span>
          ))}
        </div>
      </header>

      {/* Flow runs downward, so the diagram is taller than it is wide and the
          detail fits beside it without squeezing anything. Below `lg` the panel
          drops underneath, where the map keeps its own width. */}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="overflow-x-auto rounded-lg border bg-card p-3">
          <div className="relative" style={{ width: CANVAS.width, height: CANVAS.height }}>
            <svg
              width={CANVAS.width}
              height={CANVAS.height}
              className="absolute inset-0"
              aria-hidden
            >
              <defs>
                <marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
                  <path d="M0,0 L8,4 L0,8 z" fill="hsl(var(--border))" />
                </marker>
                <marker id="arrow-fb" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
                  <path d="M0,0 L8,4 L0,8 z" fill="hsl(var(--muted-foreground))" />
                </marker>
              </defs>

              {GROUPS.map((g) => (
                <g key={g.id}>
                  <rect
                    x={g.x}
                    y={g.y}
                    width={g.width}
                    height={g.height}
                    rx={10}
                    className="fill-muted/30 stroke-border"
                    strokeWidth={1}
                  />
                  <text x={g.x + 12} y={g.y + 18} className="fill-muted-foreground text-[10px] font-medium">
                    {g.ordinal} · {g.title}
                  </text>
                  <text x={g.x + 12} y={g.y + 30} className="fill-muted-foreground/70 text-[9px]">
                    {g.note}
                  </text>
                </g>
              ))}

              {EDGES.map((e) => {
                const from = byId.get(e.source);
                const to = byId.get(e.target);
                if (!from || !to) return null;
                const style = EDGE_STYLE[e.type];
                const active = activeEdge === e.id;
                const d = edgePath(from, to, e);
                const lp = e.label ? labelPoint(from, to, e) : null;
                return (
                  <g key={e.id} className="cursor-pointer" onClick={() => setActiveEdge(e.id)}>
                    <path d={d} fill="none" stroke="transparent" strokeWidth={12} />
                    <path
                      d={d}
                      fill="none"
                      stroke={active ? "hsl(var(--primary))" : style.stroke}
                      strokeWidth={active ? 2 : 1.3}
                      strokeDasharray={style.dash}
                      markerEnd={e.type === "feedback" ? "url(#arrow-fb)" : "url(#arrow)"}
                    />
                    {lp && e.label && (
                      <text
                        x={lp.x}
                        y={lp.y}
                        textAnchor={lp.anchor}
                        className={cn("text-[9px]", active ? "fill-primary" : "fill-muted-foreground")}
                      >
                        {e.label}
                      </text>
                    )}
                  </g>
                );
              })}
            </svg>

            {NODES.map((n) => {
              const s = contentOf(n);
              const level = s?.support;
              const isActive = activeNode === n.id;
              return (
                <button
                  key={n.id}
                  type="button"
                  onClick={() => {
                    setActiveNode(n.id);
                    setActiveEdge(null);
                  }}
                  className={cn(
                    "absolute flex flex-col items-stretch overflow-hidden rounded-md border bg-card text-left transition",
                    "hover:border-primary/60 hover:shadow-sm",
                    isActive && "border-primary shadow-sm ring-1 ring-primary/30",
                  )}
                  style={{ left: n.x, top: n.y, width: NODE_WIDTH, height: NODE_HEIGHT }}
                >
                  <span className="flex-1 px-2 pt-1.5">
                    <span className="block text-[10px] font-semibold leading-tight">
                      {n.stageId ?? "·"} {n.label}
                    </span>
                  </span>
                  <span
                    className={cn(
                      "h-[3px] w-full",
                      level ? SUPPORT_STYLE[level].bar : "bg-border",
                    )}
                  />
                </button>
              );
            })}
          </div>
        </div>

        <aside className="space-y-3">
          {edge ? (
            <EdgeDetail edge={edge} onClose={() => setActiveEdge(null)} />
          ) : node && stage ? (
            <StageDetail stage={stage} onClose={() => setActiveNode("n3")} />
          ) : node?.standalone ? (
            <RouteDetail node={node} onClose={() => setActiveNode("n3")} />
          ) : (
            <p className="rounded-lg border bg-card p-4 text-xs text-muted-foreground">
              点击阶段查看详情，或点击连线查看两个阶段之间的多种去向。
            </p>
          )}
        </aside>
      </div>
    </div>
  );
}

function DetailShell({
  title,
  subtitle,
  support,
  children,
  onClose,
}: {
  title: string;
  subtitle?: string;
  support?: Support;
  children: React.ReactNode;
  onClose: () => void;
}) {
  const style = support ? SUPPORT_STYLE[support] : null;
  return (
    <div className="rounded-lg border bg-card">
      <div className="flex items-start justify-between gap-2 border-b p-4">
        <div className="min-w-0 space-y-1">
          <h2 className="text-sm font-semibold leading-tight">{title}</h2>
          {subtitle && <p className="text-[11px] text-muted-foreground">{subtitle}</p>}
          {style && (
            <span className={cn("inline-flex items-center gap-1 text-[11px]", style.text)}>
              <span className={cn("h-1.5 w-1.5 rounded-full", style.dot)} />
              {style.label}
            </span>
          )}
        </div>
        <button type="button" onClick={onClose} className="text-[11px] text-muted-foreground hover:underline">
          收起
        </button>
      </div>
      <div className="space-y-4 p-4">{children}</div>
    </div>
  );
}

function StageDetail({ stage, onClose }: { stage: Stage; onClose: () => void }) {
  return (
    <DetailShell
      title={`${stage.id}. ${stage.name}`}
      subtitle={stage.nameEn}
      support={stage.support}
      onClose={onClose}
    >
      <p className="text-xs leading-relaxed text-muted-foreground">{stage.summary}</p>

      <Section title="要做什么">
        <ul className="space-y-1">
          {stage.tasks.map((task) => (
            <li key={task} className="flex gap-1.5 text-[11px] leading-relaxed">
              <MinusCircle className="mt-0.5 h-3 w-3 shrink-0 text-muted-foreground/50" />
              <span>{task}</span>
            </li>
          ))}
        </ul>
      </Section>

      <Section title="产出什么">
        <ul className="flex flex-wrap gap-1">
          {stage.outputs.map((out) => (
            <li key={out} className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
              {out}
            </li>
          ))}
        </ul>
      </Section>

      <Section title="完成条件">
        <p className="text-[11px] leading-relaxed">{stage.done}</p>
      </Section>

      <Section title="本系统怎么做">
        <p className="text-[11px] leading-relaxed text-muted-foreground">{stage.project}</p>
        {stage.link && (
          <Link
            to={stage.link}
            className="mt-2 inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
          >
            打开 {stage.link} <ExternalLink className="h-3 w-3" />
          </Link>
        )}
      </Section>
    </DetailShell>
  );
}

function RouteDetail({ node, onClose }: { node: FlowNode; onClose: () => void }) {
  const info = node.standalone!;
  return (
    <DetailShell title={node.label} subtitle="流水线上的一条路，不是 12 个阶段之一" onClose={onClose}>
      <p className="text-xs leading-relaxed text-muted-foreground">{info.summary}</p>
      <Section title="从哪里来">
        <ul className="space-y-1">
          {info.tasks.map((task) => (
            <li key={task} className="flex gap-1.5 text-[11px] leading-relaxed">
              <ArrowRight className="mt-0.5 h-3 w-3 shrink-0 text-muted-foreground/50" />
              <span>{task}</span>
            </li>
          ))}
        </ul>
      </Section>
      {info.link && (
        <Link to={info.link} className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline">
          打开 {info.link} <ExternalLink className="h-3 w-3" />
        </Link>
      )}
    </DetailShell>
  );
}

function EdgeDetail({ edge, onClose }: { edge: FlowEdge; onClose: () => void }) {
  const from = NODES.find((n) => n.id === edge.source);
  const to = NODES.find((n) => n.id === edge.target);
  return (
    <DetailShell
      title={`${from?.label ?? edge.source} → ${to?.label ?? edge.target}`}
      subtitle={edge.type === "feedback" ? "反馈回路" : edge.label}
      onClose={onClose}
    >
      {edge.conditions?.length ? (
        <Section title="这条连线上的多种去向">
          <ul className="space-y-2">
            {edge.conditions.map((c) => (
              <li key={c.when} className="rounded border-l-2 border-primary/40 bg-muted/40 px-2 py-1.5">
                <p className="text-[11px] font-medium">{c.when}</p>
                <p className="text-[11px] text-muted-foreground">{c.then}</p>
              </li>
            ))}
          </ul>
        </Section>
      ) : (
        <p className="text-xs text-muted-foreground">步骤推进，没有分支条件。</p>
      )}
      {edge.type === "feedback" && (
        <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground">
          <CircleDashed className="mt-0.5 h-3 w-3 shrink-0" />
          虚线表示回流：这次的结果不满足条件，回到前面的阶段重来。
        </p>
      )}
    </DetailShell>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <h3 className="flex items-center gap-1 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
        <CheckCircle2 className="h-3 w-3" />
        {title}
      </h3>
      {children}
    </div>
  );
}
