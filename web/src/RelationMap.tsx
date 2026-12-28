import {
  ReactFlow,
  ViewportPortal,
  useReactFlow,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { useEffect, type ReactNode } from "react";
import { Minus, Plus, Scan } from "lucide-react";
import "@xyflow/react/dist/base.css";
import type { Direction, Neighborhood } from "./graph";
import type { Person } from "./memory";

type Mark = Node<{ content: ReactNode }, "mark">;
const nodeTypes = { mark: ({ data }: NodeProps<Mark>) => data.content };
function node(
  id: string,
  x: number,
  y: number,
  size: number,
  content: ReactNode,
): Mark {
  return {
    id,
    type: "mark",
    position: { x: x - size / 2, y: y - size / 2 },
    width: size,
    height: size,
    data: { content },
  };
}

function Controls({ layout }: { layout: string }) {
  const flow = useReactFlow();
  useEffect(() => {
    let frame = 0;
    let width = -1,
      height = -1;
    function fit() {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(
        () => void flow.fitView({ padding: 0.06, maxZoom: 1.28 }),
      );
    }
    function resize() {
      if (width === window.innerWidth && height === window.innerHeight) return;
      width = window.innerWidth;
      height = window.innerHeight;
      fit();
    }
    resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      cancelAnimationFrame(frame);
    };
  }, [layout, flow]);
  return (
    <div className="mapTools">
      <button aria-label="放大" onClick={() => void flow.zoomIn()}>
        <Plus />
      </button>
      <button aria-label="缩小" onClick={() => void flow.zoomOut()}>
        <Minus />
      </button>
      <button
        aria-label="适合窗口"
        onClick={() => void flow.fitView({ padding: 0.06, maxZoom: 1.28 })}
      >
        <Scan />
      </button>
    </div>
  );
}

const palette = [
  "#e8f1e4",
  "#e3eef3",
  "#f8f1df",
  "#f0eaf4",
  "#e2f0ef",
  "#f9ebdf",
];
const colors = { new: "#165e4c", shift: "#a46526", stable: "#165e4c" };
function arc(
  arrow: Direction,
  x: number,
  y: number,
  radius: number,
  double: boolean,
  rootRadius: number,
  choose: () => void,
) {
  const length = Math.hypot(x, y);
  const sign = arrow.outgoing ? 1 : -1;
  const start = arrow.outgoing ? rootRadius : radius;
  const end = arrow.outgoing ? radius : rootRadius;
  const ax = arrow.outgoing ? 0 : x,
    ay = arrow.outgoing ? 0 : y;
  const bx = x - ax,
    by = y - ay;
  const bend = double ? 66 : 30;
  const mx = x / 2 - (bend * sign * y) / length,
    my = y / 2 + (bend * sign * x) / length;
  const a = Math.hypot(mx - ax, my - ay),
    b = Math.hypot(mx - bx, my - by);
  const sx = ax + ((mx - ax) * start) / a,
    sy = ay + ((my - ay) * start) / a;
  const tx = bx + ((mx - bx) * (end + 3)) / b,
    ty = by + ((my - by) * (end + 3)) / b;
  const path =
    "M " + sx + " " + sy + " Q " + mx + " " + my + " " + tx + " " + ty;
  const letters = Array.from(arrow.label);
  const short =
    letters.length > 8 ? letters.slice(0, 7).join("") + "…" : arrow.label;
  const color = colors[arrow.change];
  return (
    <g key={String(arrow.outgoing)} className="tiePath" onClick={choose}>
      <title>{arrow.label}</title>
      <path d={path} stroke="transparent" strokeWidth={18} fill="none" />
      <path
        d={path}
        stroke={color}
        strokeWidth={double ? 2.8 : 2}
        fill="none"
        markerEnd={"url(#tie-" + arrow.change + ")"}
      />
      <text
        x={(sx + tx + 2 * mx) / 4}
        y={(sy + ty + 2 * my) / 4}
        textAnchor="middle"
        dy=".34em"
        fill={color}
        fontSize={letters.length > 5 ? 17 : 22}
      >
        {short}
      </text>
    </g>
  );
}

function spots(count: number) {
  if (count === 1) return [[325, 0]];
  if (count === 2)
    return [
      [-345, 0],
      [345, 0],
    ];
  if (count === 3)
    return [
      [-305, -180],
      [320, 0],
      [-305, 180],
    ];
  if (count === 4)
    return [
      [-320, -180],
      [320, -180],
      [-320, 180],
      [320, 180],
    ];
  if (count === 5)
    return [
      [-300, -212],
      [290, -160],
      [-377, 0],
      [290, 160],
      [-300, 212],
    ];
  return [
    [-270, -222],
    [270, -222],
    [-376, 0],
    [376, 0],
    [-270, 222],
    [270, 222],
  ];
}

interface Props {
  person: Person;
  graph: Neighborhood;
  choose: (id: string) => void;
  expand: (faction: string) => void;
  profile: () => void;
}
export default function RelationMap({
  person,
  graph,
  choose,
  expand,
  profile,
}: Props) {
  const { visible, selected, grouped } = graph;
  const slots = graph.narrow
    ? [
        [-86, -220],
        [86, 220],
      ]
    : spots(visible.length);
  const rootRadius = grouped ? 62 : 73;
  const nodes = [
    node(
      person.id,
      0,
      0,
      rootRadius * 2,
      <button
        className="personDot centerDot"
        onClick={profile}
        aria-label={person.name + "的档案"}
      >
        <b title={person.name}>{person.name}</b>
      </button>,
    ),
  ];
  const drawing = visible.map((members, i) => {
    const [cx, cy] = slots[i];
    const side = Math.sign(cx);
    const pair =
      members.find((p) => p.person.id === selected?.person.id) ?? members[0];
    const { person: p, arrows } = pair;
    const radius = grouped ? 44 : 69;
    const x = cx - (grouped && members.length > 1 ? side * 59 : 0);
    const y = cy + (grouped ? (graph.narrow && cy > 0 ? -12 : 12) : 0);
    const name = p.faction || "未分势力";
    const active = selected?.person.id === p.id;
    nodes.push(
      node(
        p.id,
        x,
        y,
        radius * 2,
        <button
          className={
            "personDot " +
            (grouped ? "" : "soloDot ") +
            (active ? "chosenDot" : "")
          }
          title={p.name + " · " + name}
          onClick={() => choose(p.id)}
          aria-pressed={active}
        >
          <b>{p.name}</b>
          {!grouped && p.faction && <span>{p.faction}</span>}
        </button>,
      ),
    );
    if (grouped) {
      nodes.push({
        ...node(
          "group" + i,
          cx,
          cy + (graph.narrow && cy > 0 ? 69 : -69),
          0,
          <button
            className="mapGroup"
            onClick={() => expand(p.faction)}
            title={"展开" + name}
          >
            {name} · {members.length}
          </button>,
        ),
        width: 230,
        height: 40,
        position: { x: cx - 115, y: cy + (graph.narrow && cy > 0 ? 49 : -89) },
      });
      if (members.length > 1) {
        const second = members.find((q) => q !== pair)!.person;
        nodes.push(
          node(
            second.id,
            cx + side * 45,
            cy + (graph.narrow && cy > 0 ? -24 : 24),
            68,
            <button
              className="personDot leafDot"
              onClick={() => choose(second.id)}
              title={second.name}
            >
              <b>{second.name}</b>
            </button>,
          ),
        );
        if (members.length > 2)
          nodes.push(
            node(
              "more" + i,
              cx + side * 107,
              cy - 10,
              47,
              <button
                className="personDot moreDot"
                aria-label={"展开" + name + "的全部" + members.length + "人"}
                onClick={() => expand(p.faction)}
              >
                +{members.length - 2}
              </button>,
            ),
          );
      }
    }
    const [w, h] = grouped ? [155, 99] : [86, 86];
    for (const k of [-1, 1])
      nodes.push({
        ...node("extent" + i + "-" + k, cx + k * w, cy + k * h, 1, null),
        hidden: false,
        selectable: false,
      });
    return (
      <g key={p.id}>
        {grouped && (
          <ellipse
            cx={cx}
            cy={cy}
            rx={w}
            ry={h}
            fill={palette[i]}
            opacity=".77"
          />
        )}
        {arrows.map((a) =>
          arc(a, x, y, radius, arrows.length > 1, rootRadius, () =>
            choose(p.id),
          ),
        )}
      </g>
    );
  });
  return (
    <div className="relationCanvas">
      <ReactFlow
        nodes={nodes}
        nodeTypes={nodeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        elementsSelectable={false}
        deleteKeyCode={null}
        zoomOnDoubleClick={false}
        fitView
        fitViewOptions={{ padding: 0.06, maxZoom: 1.28 }}
        minZoom={0.15}
        maxZoom={2.5}
      >
        <ViewportPortal>
          <svg className="tieLayer" width="1" height="1">
            <defs>
              {Object.entries(colors).map(([k, color]) => (
                <marker
                  key={k}
                  id={"tie-" + k}
                  viewBox="0 0 10 10"
                  refX="9"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 0 L 10 5 L 0 10 z" fill={color} />
                </marker>
              ))}
            </defs>
            {drawing}
          </svg>
        </ViewportPortal>
        <Controls
          layout={JSON.stringify([
            graph.narrow,
            grouped,
            visible.map((rows) => rows[0].person.id),
          ])}
        />
      </ReactFlow>
    </div>
  );
}
