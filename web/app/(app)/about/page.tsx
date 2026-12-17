"use client";

/**
 * About the AI: what each CarePlix product does, how well it did on studies it had never seen, and its limits, in
 * clinical words. This is the page a customer gets in place of the internal Accuracy and Model registry pages; it
 * names no model, dataset or vendor. Content comes from the registry's product cards (GET /api/about).
 */
import { useEffect, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Card } from "@astryxdesign/core/Card";
import { HStack, Layout, LayoutContent, LayoutHeader, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { api, type About } from "@/lib/api";

export default function AboutPage() {
  const [about, setAbout] = useState<About | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api.about().then(setAbout).catch((e) => setErr(e.message)); }, []);
  const detection = about?.products.filter((p) => p.kind === "detection") || [];
  const support = about?.products.filter((p) => p.kind !== "detection") || [];
  return (
    <Layout height="fill"
      header={
        <LayoutHeader hasDivider>
          <VStack gap={0}>
            <Heading level={1}>About the AI</Heading>
            <Text type="supporting" color="secondary">What each part of CarePlix RadAI does, how it performed on studies it had never seen, and its limits.</Text>
          </VStack>
        </LayoutHeader>
      }
      content={
        <LayoutContent role="main">
          <VStack gap={6} style={{ maxWidth: 920 }}>
            {err && <Banner status="error" title="Could not load this page" description={`${err}. Reload the page to try again.`} />}
            {about && <Banner status="info" collapsible={false} title="How to use it" description={about.use} />}
            {!about && !err && <Skeleton height={320} />}
            {detection.length > 0 && <Heading level={2}>Detection</Heading>}
            {detection.map((p) => <ProductCard key={p.id} p={p} />)}
            {support.length > 0 && <Heading level={2}>Support functions</Heading>}
            {support.map((p) => <ProductCard key={p.id} p={p} />)}
          </VStack>
        </LayoutContent>
      } />
  );
}

function ProductCard({ p }: { p: About["products"][number] }) {
  return (
    <Card padding={5}>
      <VStack gap={4}>
        <VStack gap={1}>
          <Heading level={3}>{p.name}</Heading>
          <HStack><Token size="sm" label={p.exam} /></HStack>
        </VStack>
        <Text type="body">{p.intended_use}</Text>
        <MetadataList columns="single" label={{ position: "start", width: 150 }}>
          {p.output && <MetadataListItem label="What it gives you"><Text type="body">{p.output}</Text></MetadataListItem>}
        </MetadataList>
        {(p.performance?.length || 0) > 0 && (
          <VStack gap={1}>
            <Text type="label">On studies it had never seen</Text>
            <List density="compact">{p.performance!.map((x) => <ListItem key={x} label={<Text type="body">{x}</Text>} />)}</List>
          </VStack>
        )}
        {(p.limitations?.length || 0) > 0 && (
          <VStack gap={1}>
            <Text type="label">Limits</Text>
            <List density="compact">{p.limitations!.map((x) => <ListItem key={x} label={<Text type="body" color="secondary">{x}</Text>} />)}</List>
          </VStack>
        )}
      </VStack>
    </Card>
  );
}
