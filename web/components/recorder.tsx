"use client";

import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { HStack, StackItem } from "@astryxdesign/core/Layout";

export type Recording = { blob: Blob; name: string; seconds: number };

function pickType() {
  for (const t of ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"]) {
    if (typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported(t)) return t;
  }
  return "";
}

/** Microphone recorder with a live level meter. Browser noise suppression and auto gain are switched off:
 *  they are tuned for speech and would flatten the cough bursts the cough model listens to. */
export function useRecorder(maxSeconds: number, onDone?: (r: Recording) => void) {
  const [state, setState] = useState<"idle" | "recording" | "done">("idle");
  const [level, setLevel] = useState(0);
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState("");
  const [rec, setRec] = useState<Recording | null>(null);
  const mr = useRef<MediaRecorder | null>(null);
  const stopAll = useRef<() => void>(() => {});
  const done = useRef(onDone);
  useEffect(() => {
    done.current = onDone;
  });

  const stop = useCallback(() => {
    if (mr.current && mr.current.state !== "inactive") mr.current.stop();
  }, []);

  const start = useCallback(async () => {
    setError("");
    setRec(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 },
      });
      const type = pickType();
      const m = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
      const chunks: BlobPart[] = [];
      const ctx = new AudioContext();
      const an = ctx.createAnalyser();
      an.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(an);
      const buf = new Float32Array(an.fftSize);
      const t0 = performance.now();
      let raf = 0;
      const tick = () => {
        an.getFloatTimeDomainData(buf);
        let peak = 0;
        for (const v of buf) peak = Math.max(peak, Math.abs(v));
        setLevel(peak);
        const s = (performance.now() - t0) / 1000;
        setElapsed(s);
        if (s >= maxSeconds) m.stop();
        else raf = requestAnimationFrame(tick);
      };
      stopAll.current = () => {
        cancelAnimationFrame(raf);
        stream.getTracks().forEach((t) => t.stop());
        ctx.close();
      };
      m.ondataavailable = (e) => e.data.size && chunks.push(e.data);
      m.onstop = () => {
        stopAll.current();
        const mime = m.mimeType || type || "audio/webm";
        const ext = mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
        const r = { blob: new Blob(chunks, { type: mime }), name: `recording.${ext}`, seconds: (performance.now() - t0) / 1000 };
        setRec(r);
        setState("done");
        done.current?.(r);
        setLevel(0);
      };
      mr.current = m;
      m.start();
      setState("recording");
      raf = requestAnimationFrame(tick);
    } catch (e) {
      setError((e as Error).name === "NotAllowedError" ? "Microphone permission was refused" : (e as Error).message);
      setState("idle");
    }
  }, [maxSeconds]);

  useEffect(() => () => stopAll.current(), []);

  const reset = useCallback(() => { setRec(null); setState("idle"); setElapsed(0); }, []);
  return { state, level, elapsed, error, rec, start, stop, reset };
}

/** One bar of the meter. Its height follows the live microphone level, so it is the one value set inline. */
const bar: CSSProperties = {
  width: "var(--spacing-1)",
  borderRadius: "var(--radius-full)",
  backgroundColor: "var(--color-accent)",
  transition: "height 75ms linear",
};

/** Live microphone level as a row of bars. Decorative: the record button says whether it is recording. */
export function LevelMeter({ level, active }: { level: number; active: boolean }) {
  const bars = 24;
  return (
    <HStack gap={0.5} hAlign="center" vAlign="end" height={40} aria-hidden>
      {Array.from({ length: bars }, (_, i) => {
        const h = active ? Math.max(0.08, Math.min(1, level * 2.2 * (0.55 + 0.45 * Math.sin((i / bars) * Math.PI)))) : 0.08;
        return <StackItem key={i} style={{ ...bar, height: `${h * 100}%` }} />;
      })}
    </HStack>
  );
}
