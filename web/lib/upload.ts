// Large study upload. Cloud Run caps a request at 32 MB (both the web proxy and the API), and a CT series is often
// 100-500 MB, so the browser unpacks the zip (or takes the selected DICOM files), sends them in parts of at most
// PART_BYTES, then asks the API to register the study once and analyse it.
import { unzipSync, zipSync } from "fflate";
import type { Study } from "@/lib/api";

const PART_BYTES = 24 * 1024 * 1024;
// Plain images go one request each; anything else (DICOM with or without .dcm, zips) can be a multi-file series
const IMAGE = /\.(png|jpe?g|tiff?|bmp|webp)$/i;

/** Files that should go through the part upload: DICOM files or zips, too many or too large for one request. */
export function needsParts(files: File[]): boolean {
  if (files.some((f) => IMAGE.test(f.name))) return false; // plain X-ray images: one request each
  const total = files.reduce((a, f) => a + f.size, 0);
  return files.length > 1 || total > PART_BYTES;
}

async function errorText(r: Response): Promise<string> {
  try {
    const b = await r.json();
    return typeof b.detail === "string" ? b.detail : JSON.stringify(b.detail);
  } catch {
    return `${r.status} ${r.statusText}`;
  }
}

export async function uploadParts(files: File[], module: string, onProgress: (done: number, total: number) => void): Promise<Study> {
  // 1. every DICOM file, unpacked from zips
  const entries: [string, Uint8Array][] = [];
  for (const f of files) {
    const bytes = new Uint8Array(await f.arrayBuffer());
    if (/\.zip$/i.test(f.name)) {
      for (const [name, data] of Object.entries(unzipSync(bytes))) {
        if (!name.endsWith("/") && data.length) entries.push([`${f.name}/${name}`, data]);
      }
    } else {
      entries.push([f.name, bytes]);
    }
  }
  if (!entries.length) throw new Error("No files to upload");

  // 2. parts of at most PART_BYTES (a single larger file goes alone)
  const parts: Record<string, Uint8Array>[] = [];
  let part: Record<string, Uint8Array> = {};
  let size = 0;
  entries.forEach(([name, data], i) => {
    if (size && size + data.length > PART_BYTES) {
      parts.push(part);
      part = {};
      size = 0;
    }
    part[`${i}_${name.replace(/[^\w.-]+/g, "_")}`] = data;
    size += data.length;
  });
  if (size) parts.push(part);

  // 3. send each part; the API stores its DICOM files in the PACS and reports which study they belong to
  const counts: Record<string, number> = {};
  for (let i = 0; i < parts.length; i++) {
    onProgress(i, parts.length);
    const fd = new FormData();
    const zipped = zipSync(parts[i], { level: 0 });
    fd.append("file", new Blob([zipped as BlobPart], { type: "application/zip" }), `part-${i + 1}.zip`);
    const r = await fetch("/api/studies/parts", { method: "POST", body: fd });
    if (!r.ok) throw new Error(`Part ${i + 1} of ${parts.length}: ${await errorText(r)}`);
    const body = (await r.json()) as { studies: Record<string, number> };
    for (const [sid, n] of Object.entries(body.studies)) counts[sid] = (counts[sid] || 0) + n;
  }
  onProgress(parts.length, parts.length);

  // 4. register the study (the one most files belong to) and queue its analysis once
  const sid = Object.entries(counts).sort((a, b) => b[1] - a[1])[0]?.[0];
  if (!sid) throw new Error("No DICOM files were found");
  const r = await fetch("/api/studies/from-parts", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ orthanc_study_id: sid, module }),
  });
  if (!r.ok) throw new Error(await errorText(r));
  return r.json();
}
