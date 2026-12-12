"use client";

/**
 * The study image on black: a fast thumbnail first, then the full image; the evidence map and regions drawn exactly
 * over it; zoom, drag to pan, contrast, brightness and invert. When a file has no image a browser can show, it says
 * why and offers OHIF instead of an empty box. Mount one per study (key it by the study id).
 *
 * CT studies are a stack: the wheel or the up and down arrows move through the slices (up is towards the head), a
 * window preset switches lung, soft tissue and bone (or brain and subdural), and each nodule the AI found is boxed
 * on its slices. Slice numbers are the ones every CT finding uses (feet to head).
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
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { ChevronDown, ChevronUp, Contrast, Flame, ImageOff, Minus, Plus, RotateCcw, SquareDashed } from "lucide-react";
import type { ModuleFinding, Study } from "@/lib/api";
import { thumb } from "@/lib/studies";

export type View = {
  heat: boolean; boxes: boolean; zoom: number; contrast: number; bright: number; invert: boolean;
  /** CT: the slice shown (null: the study's first slice) and the Hounsfield window ("": the first preset) */
  slice: number | null; window: string;
};
export const DEFAULT_VIEW: View = {
  heat: true, boxes: true, zoom: 1, contrast: 100, bright: 100, invert: false, slice: null, window: "",
};
export const ZOOM = { min: 1, max: 6, step: 0.25 };
/** The view reset: zoom, pan and image adjustments go back; overlays, slice and window stay. */
export const resetView = (v: View): View => ({ ...DEFAULT_VIEW, heat: v.heat, boxes: v.boxes, slice: v.slice, window: v.window });

/** A CT study as a stack of slices in reading order, and its window presets. */
export type Stack = { count: number; start: number; windows: string[] };
const WINDOW_LABEL: Record<string, string> = { lung: "Lung", soft: "Soft tissue", bone: "Bone", brain: "Brain", subdural: "Subdural" };

export function useStack(study: Study | null): Stack | null {
  const [stack, setStack] = useState<Stack | null>(null);
  const id = study?.id;
  const isCt = study?.modality === "CT" && (study?.module === "chest_ct" || study?.module === "head_ct");
  // open on the slice the AI ranked first (its top evidence) when it flagged something, else the study's own key
  // image (the middle of the series): on a normal scan the "top" slice is just noise, often the skull base
  const flagged = (study?.analysis?.result?.findings || []).some((f) => f.flag);
  const first = flagged ? study?.analysis?.result?.evidence?.[0]?.slice : undefined;
  useEffect(() => {
    if (!id || !isCt) return;
    let live = true;
    fetch(`/api/studies/${id}/slices`).then((r) => r.json()).then((s: Stack) => {
      if (live && s.count > 1) setStack({ ...s, start: typeof first === "number" && first >= 0 && first < s.count ? first : s.start });
    }).catch(() => {});
    return () => { live = false; };
  }, [id, isCt, first]);
  return isCt ? stack : null;
}

/** The slice shown, kept inside the stack. */
export const sliceOf = (stack: Stack, view: View) => Math.max(0, Math.min(stack.count - 1, view.slice ?? stack.start));
const windowOf = (stack: Stack, view: View) => (stack.windows.includes(view.window) ? view.window : stack.windows[0]);
const sliceUrl = (id: string, n: number, w: string) => `/api/studies/${id}/slices/${n}?window=${w}&size=1024`;

/** Nodule boxes on one slice, in voxels of the analysed volume (the slice image has the same rows and columns). */
function boxesOn(study: Study, n: number): { x: number; y: number; w: number; h: number; label: string }[] {
  const r = study.analysis?.result;
  const sp = r?.series?.spacing_mm;
  if (!r || !sp || sp.length < 3) return [];
  return (r.findings || []).filter((f: ModuleFinding) => f.flag && f.box_zyx_mm?.length === 6).flatMap((f) => {
    const [z0, y0, x0, z1, y1, x1] = f.box_zyx_mm!;
    if (n < Math.floor(z0 / sp[0]) - 1 || n > Math.ceil(z1 / sp[0]) + 1) return [];
    const pad = 6;
    return [{
      x: x0 / sp[2] - pad, y: y0 / sp[1] - pad, w: (x1 - x0) / sp[2] + pad * 2, h: (y1 - y0) / sp[1] + pad * 2,
      label: [f.name.replace("Lung nodule", "Nodule"), f.diameter_mm ? `${f.diameter_mm.toFixed(0)} mm` : ""].filter(Boolean).join(" · "),
    }];
  });
}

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

export function Viewer({ study, view, setView, height, stack }: {
  study: Study; view: View; setView: (v: View) => void; height: string; stack?: Stack | null;
}) {
  const a = study.analysis;
  const r = a?.result;
  const slice = stack ? sliceOf(stack, view) : null;
  const win = stack ? windowOf(stack, view) : "";
  const full = stack ? sliceUrl(study.id, slice!, win) : `/api/studies/${study.id}/image`;
  const ctBoxes = stack && view.boxes ? boxesOn(study, slice!) : [];
  const shape = r?.series?.shape;
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);
  const [hiRes, setHiRes] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const drag = useRef<{ x: number; y: number; px: number; py: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const { ref, size } = useSize<HTMLElement>();
  // the image on screen: the last one fully loaded, so scrolling a CT never flashes an empty frame
  const [shown, setShown] = useState<string | null>(null);

  // CT: fetch the neighbouring slices ahead of the wheel
  useEffect(() => {
    if (!stack || slice === null) return;
    for (const d of [1, -1, 2, -2, 3, -3]) {
      const n = slice + d;
      if (n >= 0 && n < stack.count) new Image().src = sliceUrl(study.id, n, win);
    }
  }, [stack, slice, win, study.id]);

  // CT: the wheel moves through the slices (up towards the head); zoomed in, it still scrolls slices
  useEffect(() => {
    const el = ref.current;
    if (!el || !stack) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const step = e.deltaY > 0 ? -1 : 1;
      setView({ ...view, slice: Math.max(0, Math.min(stack.count - 1, sliceOf(stack, view) + step)) });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [ref, stack, view, setView]);
  const running = a?.status === "queued" || a?.status === "running" || study.status === "queued" || study.status === "running";

  // load the full image off-screen; until then the cached thumbnail stands in
  useEffect(() => {
    let live = true;
    const img = new Image();
    img.onload = () => { if (live) { setNatural({ w: img.naturalWidth, h: img.naturalHeight }); setHiRes(true); setShown(full); } };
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
          <img src={hiRes ? (shown || full) : thumb(study.id, 640)} alt={stack ? `${label} ${slice! + 1} of ${stack.count}` : label} draggable={false}
            onLoad={(e) => !natural && setNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })}
            style={{ width: "100%", height: "100%", objectFit: "contain", userSelect: "none", filter }} />
          {view.heat && a?.has_heatmap && (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={`/api/analyses/${a.id}/heatmap`} alt="" style={{ ...styles.layer, mixBlendMode: "screen", objectFit: "fill" }} />
          )}
          {ctBoxes.length > 0 && shape?.length === 3 && (
            <svg viewBox={`0 0 ${shape[2]} ${shape[1]}`} style={styles.layer} aria-hidden>
              {ctBoxes.map((b, i) => (
                <g key={i}>
                  <rect x={b.x} y={b.y} width={b.w} height={b.h} fill="none" stroke="var(--color-icon-yellow)" strokeWidth={2}
                    strokeDasharray="6 4" vectorEffect="non-scaling-stroke" />
                  <text x={b.x} y={Math.max(shape[2] / 30, b.y - shape[2] / 120)} fontSize={shape[2] / 34}
                    fill="var(--color-icon-yellow)" stroke="black" strokeWidth={shape[2] / 300} paintOrder="stroke"
                    fontFamily="var(--font-family-body, sans-serif)">{b.label}</text>
                </g>
              ))}
            </svg>
          )}
          {!stack && view.boxes && natural && (r?.regions?.length || 0) > 0 && (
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
      <HStack gap={2} style={styles.corner}>
        <Token size="sm" color="gray" label="Research preview · not diagnostic" />
        {stack && <Token size="sm" color="gray" label={`Slice ${slice! + 1} / ${stack.count} · ${WINDOW_LABEL[win] || win}`} />}
      </HStack>
      {running && (
        <HStack gap={2} vAlign="center" style={styles.running}>
          <Spinner size="sm" shade="onMedia" />
          <Text type="label" color="inherit">AI engines are reading this study…</Text>
        </HStack>
      )}
    </HStack>
  );
}

export function ViewerToolbar({ study, view, setView, stack }: {
  study: Study; view: View; setView: (v: View) => void; stack?: Stack | null;
}) {
  const a = study.analysis;
  const r = a?.result;
  const set = (p: Partial<View>) => setView({ ...view, ...p });
  const zoomBy = (d: number) => set({ zoom: Math.min(ZOOM.max, Math.max(ZOOM.min, view.zoom + d)) });
  const hasBoxes = stack ? (r?.findings || []).some((f) => f.flag && f.box_zyx_mm?.length === 6) : !!r?.regions?.length;
  const slice = stack ? sliceOf(stack, view) : 0;
  return (
    <VStack gap={1} style={styles.toolbar}>
      {stack && (
        <HStack gap={2} vAlign="center" wrap="wrap">
          <SegmentedControl label="Window" size="sm" value={windowOf(stack, view)} onChange={(w) => set({ window: w })}>
            {stack.windows.map((w) => <SegmentedControlItem key={w} label={WINDOW_LABEL[w] || w} value={w} />)}
          </SegmentedControl>
          <IconButton size="sm" variant="ghost" label="Slice towards the feet" tooltip="Towards the feet (↓)"
            icon={<ChevronDown size={16} aria-hidden />} onClick={() => set({ slice: Math.max(0, slice - 1) })} isDisabled={slice <= 0} />
          <StackItem size="fill">
            <Slider label="Slice" value={slice + 1} min={1} max={stack.count} step={1} valueDisplay="text"
              formatValue={(v: number) => `${v} / ${stack.count}`} onChange={(v: number) => set({ slice: v - 1 })} />
          </StackItem>
          <IconButton size="sm" variant="ghost" label="Slice towards the head" tooltip="Towards the head (↑)"
            icon={<ChevronUp size={16} aria-hidden />} onClick={() => set({ slice: Math.min(stack.count - 1, slice + 1) })}
            isDisabled={slice >= stack.count - 1} />
        </HStack>
      )}
      <HStack gap={2} vAlign="center" wrap="wrap">
        {!stack && (
          <ToggleButton size="sm" label="Evidence map" icon={<Flame size={16} aria-hidden />} isPressed={view.heat && !!a?.has_heatmap}
            onPressedChange={(p) => set({ heat: p })} isDisabled={!a?.has_heatmap}
            tooltip={a?.has_heatmap ? "Evidence map (H)" : "No evidence map for this study"}>Evidence map</ToggleButton>
        )}
        {(!stack || study.module === "chest_ct") && (
          <ToggleButton size="sm" label={stack ? "Nodule boxes" : "Regions"} icon={<SquareDashed size={16} aria-hidden />}
            isPressed={view.boxes && hasBoxes} onPressedChange={(p) => set({ boxes: p })} isDisabled={!hasBoxes}
            tooltip={hasBoxes ? `${stack ? "Nodule boxes" : "Regions"} (R)` : `No ${stack ? "nodule boxes" : "regions"} for this study`}>
            {stack ? "Nodule boxes" : "Regions"}</ToggleButton>
        )}
        <ToggleButton size="sm" label="Invert" icon={<Contrast size={16} aria-hidden />} isPressed={view.invert}
          onPressedChange={(p) => set({ invert: p })} tooltip="Invert (I)">Invert</ToggleButton>
        <HStack gap={1} vAlign="center">
          <IconButton size="sm" variant="ghost" label="Zoom out" tooltip="Zoom out (−)" icon={<Minus size={16} aria-hidden />}
            onClick={() => zoomBy(-ZOOM.step)} isDisabled={view.zoom <= ZOOM.min} />
          <Text type="supporting" color="secondary" style={styles.zoomText}>{Math.round(view.zoom * 100)}%</Text>
          <IconButton size="sm" variant="ghost" label="Zoom in" tooltip="Zoom in (+)" icon={<Plus size={16} aria-hidden />}
            onClick={() => zoomBy(ZOOM.step)} isDisabled={view.zoom >= ZOOM.max} />
          <IconButton size="sm" variant="ghost" label="Reset view" tooltip="Reset view (0)" icon={<RotateCcw size={16} aria-hidden />}
            onClick={() => setView(resetView(view))} />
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
