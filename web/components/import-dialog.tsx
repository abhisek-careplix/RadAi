"use client";

import { useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { FileInput } from "@astryxdesign/core/FileInput";
import { HStack, Layout, LayoutContent, LayoutFooter, VStack } from "@astryxdesign/core/Layout";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { api, type Study } from "@/lib/api";
import { needsParts, uploadParts } from "@/lib/upload";

const TYPES = [
  { value: "", label: "Detect from DICOM" },
  { value: "chest_xray", label: "Chest X-ray" },
  { value: "msk_xray", label: "Bone X-ray" },
  { value: "head_ct", label: "Head CT" },
  { value: "chest_ct", label: "Chest CT" },
];

/** Import: drop or pick DICOM (any name), a CT series (zip or its files) or images; large series go up in parts. */
export function ImportDialog({ isOpen, onOpenChange, onDone, initialFiles }: {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  onDone: (study: Study) => void;
  /** Files dropped on the page; remount the dialog (key) to load a new drop. */
  initialFiles?: File[];
}) {
  const [files, setFiles] = useState<File[]>(initialFiles ?? []);
  const [module, setModule] = useState("");
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [err, setErr] = useState("");
  const busy = progress !== null;

  function close(open: boolean) {
    if (busy) return; // an upload in flight finishes before the dialog closes
    onOpenChange(open);
    if (!open) { setFiles([]); setErr(""); }
  }

  async function start() {
    setErr("");
    setProgress({ done: 0, total: 1 });
    try {
      let study: Study;
      if (needsParts(files)) {
        study = await uploadParts(files, module, (done, total) => setProgress({ done, total }));
      } else {
        let last: Study | null = null;
        for (let i = 0; i < files.length; i++) {
          setProgress({ done: i, total: files.length });
          last = await api.upload(files[i], module);
        }
        study = last!;
      }
      setProgress(null);
      setFiles([]);
      onOpenChange(false);
      onDone(study);
    } catch (e) {
      setProgress(null);
      setErr((e as Error).message);
    }
  }

  const total = files.reduce((a, f) => a + f.size, 0);
  return (
    <Dialog isOpen={isOpen} onOpenChange={close} purpose="form">
      <Layout
        height="auto"
        header={<DialogHeader title="Import a study" onOpenChange={close} />}
        content={
          <LayoutContent>
            <VStack gap={4}>
              <FileInput
                label="Study files"
                description="DICOM files with or without .dcm, a CT series as a zip or all of its files, or PNG, JPEG, TIFF, BMP or WebP X-rays."
                mode="dropzone"
                isMultiple
                value={files}
                onChange={(f) => setFiles(f ? (Array.isArray(f) ? f : [f]) : [])}
                isDisabled={busy}
              />
              <Selector label="Study type" options={TYPES} value={module} onChange={(v) => setModule(v ?? "")}
                isDisabled={busy} />
              <Text type="supporting" color="secondary">
                The study type is read from the DICOM header; choose one for plain images. Use de-identified data only.
              </Text>
              {busy && (
                <ProgressBar
                  label={progress.total > 1 ? `Uploading part ${Math.min(progress.done + 1, progress.total)} of ${progress.total}` : "Uploading"}
                  value={progress.total > 1 ? progress.done : 0}
                  max={progress.total}
                  isIndeterminate={progress.total <= 1}
                />
              )}
              {err && <Banner status="error" title="Upload failed" description={err} />}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider>
            <HStack gap={2} hAlign="end" vAlign="center">
              {files.length > 0 && !busy && (
                <Text type="supporting" color="secondary">
                  {files.length} file{files.length > 1 ? "s" : ""} · {total < 1048576 ? `${Math.max(1, Math.round(total / 1024))} KB` : `${(total / 1048576).toFixed(1)} MB`}
                </Text>
              )}
              <Button label="Cancel" variant="secondary" onClick={() => close(false)} isDisabled={busy} />
              <Button label={busy ? "Uploading…" : "Upload and analyse"} variant="primary" onClick={start} isLoading={busy}
                isDisabled={busy || files.length === 0} />
            </HStack>
          </LayoutFooter>
        }
      />
    </Dialog>
  );
}
