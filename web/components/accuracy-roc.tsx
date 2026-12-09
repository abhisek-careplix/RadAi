"use client";

/**
 * ROC curves for the TB engines, drawn as inline SVG: Astryx ships no chart component and the template's chart
 * library (recharts) is not a dependency here. Colours come from the theme's categorical data tokens; each engine's
 * operating point is a dot on its curve, and the engine rule (a yes/no rule, so a point, not a curve) is a square.
 * Picking an engine in the legend brings its curve forward.
 */
import { type CSSProperties } from "react";
import { Icon } from "@astryxdesign/core/Icon";
import { VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { Circle, Square } from "lucide-react";

export const ROC_COLORS = ["blue", "red", "green", "orange", "purple", "teal", "pink", "indigo", "brown", "cyan"]
  .map((c) => `var(--color-data-categorical-${c})`);

export type Curve = {
  key: string;
  label: string;
  color: string;
  roc: [number, number][];
  /** the operating point: [1 - specificity, sensitivity] */
  point?: [number, number];
};

const S = 300; // plot size in SVG units; the SVG scales to its container
const GRID = [0.25, 0.5, 0.75];
const INK = "var(--color-text-secondary)";
const LINE = "var(--color-border)";
const TARGET = "var(--color-success)";

const styles: Record<string, CSSProperties> = {
  svg: { width: "100%", maxWidth: 380, display: "block", overflow: "visible" },
  label: { fontSize: 11, fill: INK },
  targetLabel: { fontSize: 11, fill: TARGET },
};

const swatch = (color: string): CSSProperties => ({ color, fill: color });

export function Swatch({ color, isPoint = false }: { color: string; isPoint?: boolean }) {
  return <Icon icon={isPoint ? Square : Circle} size="xsm" style={swatch(color)} />;
}

export function RocChart({ curves, rule, target, selected, onSelect }: {
  curves: Curve[];
  /** the engine rule's single operating point */
  rule?: { label: string; point: [number, number] };
  /** WHO minimal target: sensitivity and specificity */
  target: { sensitivity: number; specificity: number };
  selected: string | null;
  onSelect: (key: string | null) => void;
}) {
  const x = (fpr: number) => fpr * S;
  const y = (tpr: number) => S - tpr * S;
  const fade = (key: string) => (selected && selected !== key ? 0.2 : 1);
  const ordered = selected ? [...curves.filter((c) => c.key !== selected), ...curves.filter((c) => c.key === selected)] : curves;
  const tw = (1 - target.specificity) * S;
  const th = (1 - target.sensitivity) * S;
  const summary = curves.map((c) => c.label).join(", ");

  return (
    <VStack gap={3}>
      <svg viewBox={`-34 -10 ${S + 50} ${S + 46}`} style={styles.svg} role="img"
        aria-label={`ROC curves, sensitivity against 1 minus specificity, for ${summary}. The figures are in the engines table.`}>
        <rect x={0} y={0} width={S} height={S} fill="none" stroke={LINE} />
        {GRID.map((g) => (
          <g key={g}>
            <line x1={x(g)} y1={0} x2={x(g)} y2={S} stroke={LINE} />
            <line x1={0} y1={y(g)} x2={S} y2={y(g)} stroke={LINE} />
          </g>
        ))}
        <line x1={0} y1={S} x2={S} y2={0} stroke={INK} strokeDasharray="4 4" />
        {/* WHO minimal target: sensitivity at or above the line, false-positive rate at or below it */}
        <rect x={0} y={0} width={tw} height={th} fill={TARGET} fillOpacity={0.16} stroke={TARGET} strokeDasharray="3 3" />
        {ordered.map((c) => (
          <g key={c.key} opacity={fade(c.key)}>
            <polyline fill="none" stroke={c.color} strokeWidth={selected === c.key ? 3.2 : 2.2}
              points={c.roc.map(([fx, ty]) => `${x(fx)},${y(ty)}`).join(" ")} />
            {c.point && <circle cx={x(c.point[0])} cy={y(c.point[1])} r={4} fill={c.color} stroke="var(--color-background-card)" />}
          </g>
        ))}
        {rule && (
          <rect x={x(rule.point[0]) - 4.5} y={y(rule.point[1]) - 4.5} width={9} height={9} fill={INK}
            stroke="var(--color-background-card)" opacity={selected && selected !== "rule" ? 0.2 : 1} />
        )}
        <text x={S / 2} y={S + 30} textAnchor="middle" style={styles.label}>1 − specificity</text>
        <text x={-24} y={S / 2} textAnchor="middle" style={styles.label} transform={`rotate(-90 -24 ${S / 2})`}>Sensitivity</text>
        <text x={4} y={12} style={styles.targetLabel}>WHO minimal</text>
        {[0, 0.5, 1].map((v) => (
          <g key={v}>
            <text x={x(v)} y={S + 14} textAnchor="middle" style={styles.label}>{v}</text>
            <text x={-6} y={y(v) + 4} textAnchor="end" style={styles.label}>{v}</text>
          </g>
        ))}
      </svg>

      <List density="compact" header={<Text type="label" color="secondary">Select an engine to bring its curve forward</Text>}>
        {curves.map((c) => (
          <ListItem key={c.key} label={c.label} startContent={<Swatch color={c.color} />} isSelected={selected === c.key}
            onClick={() => onSelect(selected === c.key ? null : c.key)} />
        ))}
        {rule && (
          <ListItem label={rule.label} description="A yes/no rule, so one operating point and no curve"
            startContent={<Swatch color={INK} isPoint />} isSelected={selected === "rule"}
            onClick={() => onSelect(selected === "rule" ? null : "rule")} />
        )}
      </List>
    </VStack>
  );
}
