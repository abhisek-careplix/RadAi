"use client";

/**
 * The study image on black: a fast thumbnail first, then the full image; the evidence map and regions drawn exactly
 * over it; zoom, drag to pan, contrast, brightness and invert. When a file has no image a browser can show, it says
 * why and offers OHIF instead of an empty box. Mount one per study (key it by the study id).
 */
import { useEffect, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { IconButton } from "@astryxdesign/core/IconButton";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { Slider } from "@astryxdesign/core/Slider";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { Contrast, Flame, ImageOff, Minus, Plus, RotateCcw, SquareDashed } from "lucide-react";
import type { Study } from "@/lib/api";
import { thumb } from "@/lib/studies";

export type View = { heat: boolean; boxes: boolean; zoom: number; contrast: number; bright: number; invert: boolean };
export const DEFAULT_VIEW: View = { heat: true, boxes: true, zoom: 1, contrast: 100, bright: 100, invert: false };
export const ZOOM = { min: 1, max: 6, step: 0.25 };

const styles: Record<string, CSSProperties> = {
  stage: { position: "relative", backgroundColor: "var(--viewer)", overflow: "hidden", minHeight: 0, touchAction: "none" },
  figure: { position: "relative", margin: 0, flexShrink: 0, lineHeight: 0 },
  layer: { position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" },
  corner: { position: "absolute", insetInlineStart: "var(--spacing-3)", insetBlockStart: "var(--spacing-3)" },
  center: { position: "absolute", inset: 0 },
  running: {
    position: "absolute", insetInline: 0, insetBlockEnd: 0, padding: "var(--spacing-4)", color: "white",
    background: "linear-gradient(to top, rgb(0 0 0 / 0.8), transparent)",
  },
  toolbar: { padding: "var(--spacing-2) var(--spacing-3)" },
  slider: { width: 140 },
  zoomText: { minWidth: 44, textAlign: "center", fontVariantNumeric: "tabular-nums" },
};

function useSize<T extends HTMLElement>() {
  const ref = useRef<T | null>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setSize({ w: e.contentRect.width, h: e.contentRect.height }));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return { ref, size };
}

export function Viewer({ study, view, setView, height }: {
  study: Study; view: View; setView: (v: View) => void; height: string;
}) {
  const a = study.analysis;
  const r = a?.result;
  const full = `/api/studies/${study.id}/image`;
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);
  const [hiRes, setHiRes] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const drag = useRef<{ x: number; y: number; px: number; py: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const { ref, size } = useSize<HTMLElement>();
  const running = a?.status === "queued" || a?.status === "running" || study.status === "queued" || study.status === "running";

  // load the full image off-screen; until then the cached thumbnail stands in
  useEffect(() => {
    let live = true;
    const img = new Image();
    img.onload = () => { if (live) { setNatural({ w: img.naturalWidth, h: img.naturalHeight }); setHiRes(true); } };
    img.onerror = () => {
      fetch(full).then((res) => res.json()).then((b) => live && setFailed(typeof b.detail === "string" ? b.detail : "No image"))
        .catch(() => live && setFailed("The image could not be loaded."));
    };
    img.src = full;
    return () => { live = false; };
  }, [full]);

  // panning only applies while zoomed in; at 100% the image sits centred again
  const offset = view.zoom > 1 ? pan : { x: 0, y: 0 };

  // fit the image inside the stage, keeping its shape, so every overlay lines up with it
  const pad = 16;
  const fit = natural && size.w > 0
    ? (() => {
      const k = Math.min((size.w - pad * 2) / natural.w, (size.h - pad * 2) / natural.h);
      return { w: Math.max(1, natural.w * k), h: Math.max(1, natural.h * k) };
    })()
    : null;

  function onDown(e: PointerEvent<HTMLElement>) {
    if (view.zoom <= 1) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    drag.current = { x: e.clientX, y: e.clientY, px: offset.x, py: offset.y };
    setDragging(true);
  }
  function onMove(e: PointerEvent<HTMLElement>) {
    if (!drag.current) return;
    setPan({ x: drag.current.px + (e.clientX - drag.current.x) / view.zoom, y: drag.current.py + (e.clientY - drag.current.y) / view.zoom });
  }
  const onUp = () => { drag.current = null; setDragging(false); };

  const filter = `contrast(${view.contrast}%) brightness(${view.bright}%) invert(${view.invert ? 1 : 0})`;
  const label = { chest_xray: "Chest radiograph", msk_xray: "Bone radiograph", head_ct: "Head CT slice", chest_ct: "Chest CT slice" }[study.module || "chest_xray"] || "Study image";

  return (
    <HStack ref={ref} hAlign="center" vAlign="center" style={{ ...styles.stage, height, cursor: view.zoom > 1 ? (dragging ? "grabbing" : "grab") : "default" }}
      onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}
      onDoubleClick={() => setView({ ...view, zoom: view.zoom > 1 ? 1 : 2 })}
      aria-label={`${label} viewer`} role="img">
      {failed ? (
        <Card padding={6} maxWidth={420}>
          <EmptyState isCompact icon={<ImageOff aria-hidden />} title="No preview for this file"
            description={`${failed} The study is stored; open it in OHIF, or import the file again as a full series or a standard DICOM.`}
            actions={<Button label="Open in OHIF" variant="primary" href={study.ohif_url} target="_blank" />} />
        </Card>
      ) : (
        <figure style={{
          ...styles.figure,
          width: fit?.w ?? Math.min(size.w - pad * 2, size.h - pad * 2),
          height: fit?.h ?? Math.min(size.w - pad * 2, size.h - pad * 2),
          transform: `scale(${view.zoom}) translate(${offset.x}px, ${offset.y}px)`,
          transition: dragging ? "none" : "transform 150ms ease",
        }}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={hiRes ? full : thumb(study.id, 640)} alt={label} draggable={false}
            onLoad={(e) => !natural && setNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })}
            style={{ width: "100%", height: "100%", objectFit: "contain", userSelect: "none", filter }} />
          {view.heat && a?.has_heatmap && (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={`/api/analyses/${a.id}/heatmap`} alt="" style={{ ...styles.layer, mixBlendMode: "screen", objectFit: "fill" }} />
          )}
          {view.boxes && natural && (r?.regions?.length || 0) > 0 && (
            <svg viewBox={`0 0 ${natural.w} ${natural.h}`} style={styles.layer} aria-hidden>
              {r!.regions.map((g, i) => (
                <g key={i}>
                  <rect x={g.box[0] * natural.w} y={g.box[1] * natural.h} width={g.box[2] * natural.w} height={g.box[3] * natural.h}
                    fill="none" stroke="var(--color-icon-yellow)" strokeWidth={2} strokeDasharray="8 5"
                    vectorEffect="non-scaling-stroke" rx={natural.w / 200} />
                  <text x={g.box[0] * natural.w} y={Math.max(natural.w / 40, g.box[1] * natural.h - natural.w / 120)}
                    fontSize={natural.w / 45} fill="var(--color-icon-yellow)" stroke="black" strokeWidth={natural.w / 300}
                    paintOrder="stroke" fontFamily="var(--font-family-body, sans-serif)">{g.label}</text>
                </g>
              ))}
            </svg>
          )}
        </figure>
      )}
      {!failed && !fit && <HStack hAlign="center" vAlign="center" style={styles.center}><Spinner size="lg" shade="onMedia" aria-label="Loading image" /></HStack>}
      <HStack gap={2} style={styles.corner}><Token size="sm" color="gray" label="Research preview · not diagnostic" /></HStack>
      {running && (
        <HStack gap={2} vAlign="center" style={styles.running}>
          <Spinner size="sm" shade="onMedia" />
          <Text type="label" color="inherit">AI engines are reading this study…</Text>
        </HStack>
      )}
    </HStack>
  );
}

export function ViewerToolbar({ study, view, setView }: { study: Study; view: View; setView: (v: View) => void }) {
  const a = study.analysis;
  const r = a?.result;
  const set = (p: Partial<View>) => setView({ ...view, ...p });
  const zoomBy = (d: number) => set({ zoom: Math.min(ZOOM.max, Math.max(ZOOM.min, view.zoom + d)) });
  return (
    <VStack gap={1} style={styles.toolbar}>
      <HStack gap={2} vAlign="center" wrap="wrap">
        <ToggleButton size="sm" label="Evidence map" icon={<Flame size={16} aria-hidden />} isPressed={view.heat && !!a?.has_heatmap}
          onPressedChange={(p) => set({ heat: p })} isDisabled={!a?.has_heatmap}
          tooltip={a?.has_heatmap ? "Evidence map (H)" : "No evidence map for this study"}>Evidence map</ToggleButton>
        <ToggleButton size="sm" label="Regions" icon={<SquareDashed size={16} aria-hidden />} isPressed={view.boxes && !!r?.regions?.length}
          onPressedChange={(p) => set({ boxes: p })} isDisabled={!r?.regions?.length}
          tooltip={r?.regions?.length ? "Regions (R)" : "No regions for this study"}>Regions</ToggleButton>
        <ToggleButton size="sm" label="Invert" icon={<Contrast size={16} aria-hidden />} isPressed={view.invert}
          onPressedChange={(p) => set({ invert: p })} tooltip="Invert (I)">Invert</ToggleButton>
        <HStack gap={1} vAlign="center">
          <IconButton size="sm" variant="ghost" label="Zoom out" tooltip="Zoom out (−)" icon={<Minus size={16} aria-hidden />}
            onClick={() => zoomBy(-ZOOM.step)} isDisabled={view.zoom <= ZOOM.min} />
          <Text type="supporting" color="secondary" style={styles.zoomText}>{Math.round(view.zoom * 100)}%</Text>
          <IconButton size="sm" variant="ghost" label="Zoom in" tooltip="Zoom in (+)" icon={<Plus size={16} aria-hidden />}
            onClick={() => zoomBy(ZOOM.step)} isDisabled={view.zoom >= ZOOM.max} />
          <IconButton size="sm" variant="ghost" label="Reset view" tooltip="Reset view (0)" icon={<RotateCcw size={16} aria-hidden />}
            onClick={() => setView({ ...DEFAULT_VIEW, heat: view.heat, boxes: view.boxes })} />
        </HStack>
        <StackItem size="fill" />
        <HStack gap={4} vAlign="center" wrap="wrap">
          <StackItem style={styles.slider}>
            <Slider label="Contrast" value={view.contrast} min={50} max={200} step={5} valueDisplay="tooltip"
              onChange={(v: number) => set({ contrast: v })} />
          </StackItem>
          <StackItem style={styles.slider}>
            <Slider label="Brightness" value={view.bright} min={50} max={180} step={5} valueDisplay="tooltip"
              onChange={(v: number) => set({ bright: v })} />
          </StackItem>
        </HStack>
      </HStack>
      {r?.heatmap_source && view.heat && a?.has_heatmap && (
        <Text type="supporting" color="secondary">
          Evidence map: {r.heatmap_source}. It shows where the model found its evidence, not a confirmed lesion outline.
        </Text>
      )}
    </VStack>
  );
}
