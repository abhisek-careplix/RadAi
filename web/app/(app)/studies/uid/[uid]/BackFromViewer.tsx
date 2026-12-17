"use client";

/**
 * Where OHIF's "Back to RadAI" link lands: /studies/uid/<StudyInstanceUID>. OHIF knows only the DICOM study UID,
 * so this finds the RadAI study and opens it; a study that is not on the worklist says so instead of failing.
 */
import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Layout, LayoutContent } from "@astryxdesign/core/Layout";
import { Skeleton } from "@astryxdesign/core/Skeleton";

export default function BackFromViewer() {
  const { uid } = useParams<{ uid: string }>();
  const router = useRouter();
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    let live = true;
    fetch(`/api/studies/by-uid/${encodeURIComponent(decodeURIComponent(uid))}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((s: { id: string }) => live && router.replace(`/studies/${s.id}`))
      .catch(() => live && setMissing(true));
    return () => { live = false; };
  }, [uid, router]);

  return (
    <Layout height="fill"
      content={
        <LayoutContent role="main">
          {missing ? (
            <EmptyState title="This study is not on the worklist"
              description="It may have been removed from the worklist, or it was opened in the viewer from somewhere else."
              actions={<Button label="Go to the worklist" variant="primary" href="/" />} />
          ) : (
            <Skeleton height={240} />
          )}
        </LayoutContent>
      } />
  );
}
