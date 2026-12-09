"use client";

/**
 * New screening (Astryx `form-wizard`): consent and person, then symptoms and risk groups (spoken or tapped),
 * then five recorded coughs, then the decision with its next action. Frame: a pinned header with the title and a
 * horizontal stepper | one step at a time | a pinned footer with Back and the step's action, in reach of a thumb.
 * Mobile first: one column at 390 px, large buttons, and every row a 44 px touch target.
 */
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { CheckboxList, CheckboxListItem } from "@astryxdesign/core/CheckboxList";
import { Divider } from "@astryxdesign/core/Divider";
import { FormLayout } from "@astryxdesign/core/FormLayout";
import { Grid } from "@astryxdesign/core/Grid";
import { Icon } from "@astryxdesign/core/Icon";
import { HStack, Layout, LayoutContent, LayoutFooter, LayoutHeader, StackItem, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { RadioList, RadioListItem } from "@astryxdesign/core/RadioList";
import { Step, Stepper } from "@astryxdesign/core/Stepper";
import { Heading, Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { Minus, Plus } from "lucide-react";
import { LevelMeter, type Recording, useRecorder } from "@/components/recorder";
import { CoughSummary } from "@/components/screening";
import { api, type Interview, type Screening, type ScreeningIn } from "@/lib/api";
import { useMe } from "@/lib/me";

const SYMPTOMS: [string, string][] = [
  ["cough", "Cough"], ["fever", "Fever"], ["night_sweats", "Night sweats"], ["weight_loss", "Weight loss"],
  ["haemoptysis", "Coughing blood"],
];
const RISKS: [string, string][] = [
  ["contact", "Lives with someone who has TB"], ["prior_tb", "Treated for TB before"], ["hiv", "Living with HIV"],
  ["diabetes", "Diabetes"], ["undernourished", "Undernourished"], ["smoker", "Smokes"], ["silica", "Mining or silica dust"],
];
const SEXES: [string, string][] = [["female", "Female"], ["male", "Male"], ["other", "Other"]];
const STEPS = ["Person", "Symptoms", "Coughs", "Result"];
const XRAY_FILES = ".dcm,.dicom,image/png,image/jpeg,application/dicom";
const COUGH_SECONDS = 10;

type Problem = { title: string; detail: string };

/** The keys a checkbox list change turned on or off. Untouched answers keep their state (an answer never given
 *  stays absent rather than becoming "no"). */
function changed(keys: [string, string][], before: Record<string, unknown>, after: string[]): Record<string, boolean> {
  const patch: Record<string, boolean> = {};
  for (const [k] of keys) {
    const on = after.includes(k);
    if (on !== !!before[k]) patch[k] = on;
  }
  return patch;
}

const checked = (keys: [string, string][], values: Record<string, unknown>) => keys.filter(([k]) => !!values[k]).map(([k]) => k);

export default function ScreenPage() {
  const router = useRouter();
  const isNarrow = useMediaQuery("(max-width: 640px)", true);
  const [step, setStep] = useState(0);
  const [tried, setTried] = useState(false); // pressed Continue on the person step: its errors may show
  const [form, setForm] = useState<ScreeningIn>({
    site: "", person_ref: "", collected_by: "", age: null, sex: "", consent: false, symptoms: {}, risks: {},
  });
  const [sc, setSc] = useState<Screening | null>(null);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState<Problem | null>(null);
  const [heard, setHeard] = useState<Interview | null>(null);
  const voice = useRecorder(60, onVoice);
  const cough = useRecorder(COUGH_SECONDS, onCough);
  const xray = useRef<HTMLInputElement>(null);
  const ageRef = useRef<HTMLInputElement>(null);
  const consentRef = useRef<HTMLInputElement>(null);
  const body = useRef<HTMLDivElement>(null);

  // each step starts at its top, not where the last one was scrolled to
  useEffect(() => {
    body.current?.scrollTo({ top: 0 });
  }, [step]);

  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem("careplix.screen.worker") || "{}");
      // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time restore from browser storage
      setForm((f) => ({ ...f, site: saved.site || "", collected_by: saved.collected_by || "" }));
    } catch {}
  }, []);

  const me = useMe();
  useEffect(() => {
    // the signed-in CarePlix account is the default health worker for this screening
    // eslint-disable-next-line react-hooks/set-state-in-effect -- sync once from the sign-in
    if (me.email) setForm((f) => (f.collected_by ? f : { ...f, collected_by: me.email! }));
  }, [me.email]);

  const set = (patch: Partial<ScreeningIn>) => setForm((f) => ({ ...f, ...patch }));
  const sym = (patch: Record<string, boolean | number | null>) => setForm((f) => ({ ...f, symptoms: { ...f.symptoms, ...patch } }));
  const risk = (patch: Record<string, boolean>) => setForm((f) => ({ ...f, risks: { ...f.risks, ...patch } }));

  async function run<T>(label: string, failure: string, fn: () => Promise<T>): Promise<T | undefined> {
    setBusy(label);
    setErr(null);
    try {
      return await fn();
    } catch (e) {
      setErr({ title: failure, detail: (e as Error).message });
    } finally {
      setBusy("");
    }
  }

  // Spoken answers -> form (the health worker confirms every field).
  async function onVoice(r: Recording) {
    const h = await run("Listening to the answers…", "Could not read the spoken answers. Record again or tap the answers.",
      () => api.interview(r.blob, r.name));
    voice.reset();
    if (!h) return;
    setHeard(h);
    setForm((f) => {
      const s = { ...f.symptoms };
      for (const k of ["cough", "fever", "night_sweats", "weight_loss", "haemoptysis"] as const) if (h[k] !== null) s[k] = h[k];
      if (h.cough_weeks !== null) s.cough_weeks = h.cough_weeks;
      const rk = { ...f.risks };
      if (h.contact !== null) rk.contact = h.contact;
      if (h.prior_tb !== null) rk.prior_tb = h.prior_tb;
      return { ...f, symptoms: s, risks: rk };
    });
  }

  // Coughs -> HeAR -> updated suggestion.
  async function onCough(r: Recording) {
    if (!sc) return;
    const s = await run("Analysing the coughs…", "Could not analyse the coughs. Record them again.",
      () => api.cough(sc.id, r.blob, r.name));
    if (s) setSc(s);
  }

  async function saveIntake() {
    try {
      localStorage.setItem("careplix.screen.worker", JSON.stringify({ site: form.site, collected_by: form.collected_by }));
    } catch {}
    const s = await run("Saving…", "Could not save the answers. Check the connection and try again.",
      () => (sc ? api.updateScreening(sc.id, form) : api.createScreening(form)));
    if (s) {
      setSc(s);
      setStep(2);
    }
  }

  async function addXray(files: FileList | null) {
    if (!files?.length || !sc) return;
    const s = await run("Uploading the X-ray…", "Could not upload the X-ray. Try the file again.",
      () => api.screeningXray(sc.id, files[0]));
    if (s?.study_id) router.push(`/studies/${s.study_id}`);
  }

  function next() {
    setSc(null);
    setHeard(null);
    setErr(null);
    setTried(false);
    cough.reset();
    setForm((f) => ({ ...f, person_ref: "", age: null, sex: "", consent: false, symptoms: {}, risks: {} }));
    setStep(0);
  }

  // The person step's rules, read by Continue, the stepper tint and each field.
  const problems: Partial<Record<"age" | "sex" | "consent", string>> = {};
  if (form.age === null) problems.age = "Enter the age in years.";
  if (!form.sex) problems.sex = "Choose female, male or other.";
  if (!form.consent) problems.consent = "Ask for consent before you continue.";
  const shown = tried ? problems : {};
  const status = (m?: string) => (m ? { type: "error" as const, message: m } : undefined);

  function continuePerson() {
    setTried(true);
    if (problems.age) ageRef.current?.focus();
    else if (problems.consent && !problems.sex) consentRef.current?.focus();
    if (!Object.keys(problems).length) setStep(1);
  }

  const recording = voice.state === "recording" || cough.state === "recording";
  const res = sc?.result;
  const q = sc?.cough?.quality;
  const weeks = Number(form.symptoms.cough_weeks || 0);
  const askAgain = (label: string) => !!heard?.ask_again.some((a) => a.toLowerCase().includes(label.toLowerCase().split(" ")[0]));
  const back = () => setStep((s) => Math.max(0, s - 1));
  const wide = isNarrow ? "100%" : undefined;

  return (
    <Layout
      height="fill"
      contentWidth={640}
      padding={isNarrow ? 4 : 5}
      defaultHasDividers
      header={
        <LayoutHeader hasDivider={false}>
          <VStack gap={isNarrow ? 3 : 4}>
            <VStack gap={1}>
              <Text type="supporting" color="accent" weight="semibold">Step 1 · Screen</Text>
              <Heading level={1}>Who needs an X-ray?</Heading>
              {!isNarrow && <Text color="secondary">About a minute per person. The app suggests; you decide.</Text>}
            </VStack>
            <Stepper activeStep={step} orientation="horizontal" label="Screening progress" density="balanced"
              indicatorPosition="on-track" horizontalOptions={{ minimumStepWidth: 80, collapsedVariant: "withLabel" }}
              onStepClick={(i) => { if (i < step && !busy && !recording) setStep(i); }}>
              {STEPS.map((label, i) => (
                <Step key={label} step={i} label={label} isDisabled={i > step}
                  status={i === 0 && Object.keys(shown).length > 0 ? "error" : undefined} />
              ))}
            </Stepper>
          </VStack>
        </LayoutHeader>
      }
      content={
        <LayoutContent role="main" ref={body}>
          <VStack gap={5}>
            {err && <Banner status="error" title={err.title} description={err.detail} />}

            {step === 0 && (
              <VStack gap={5}>
                <VStack gap={1}>
                  <Heading level={2}>Consent and person</Heading>
                  <Text color="secondary">Sandbox: use demonstration data only, not real patients.</Text>
                </VStack>
                <FormLayout defaultOptionality="optional">
                  <TextInput label="Person reference" description="No names. An NTEP or camp number works."
                    placeholder="e.g. NTEP or camp number" value={form.person_ref} size="lg"
                    onChange={(v) => set({ person_ref: v })} />
                  <TextInput ref={ageRef} label="Age" isRequired inputMode="numeric" size="lg" width={isNarrow ? "100%" : 160}
                    value={form.age === null ? "" : String(form.age)} status={status(shown.age)}
                    onChange={(v) => set({ age: v === "" ? null : Math.max(0, Math.min(120, Number(v) || 0)) })} />
                  <RadioList label="Sex" isRequired orientation="horizontal" value={form.sex} status={status(shown.sex)}
                    onChange={(v) => set({ sex: v })}>
                    {SEXES.map(([v, label]) => <RadioListItem key={v} value={v} label={label} />)}
                  </RadioList>
                  <Grid columns={{ minWidth: 200, max: 2 }} gap={4}>
                    <TextInput label="Site" value={form.site} size="lg" onChange={(v) => set({ site: v })} />
                    <TextInput label="Health worker" value={form.collected_by} size="lg"
                      onChange={(v) => set({ collected_by: v })} />
                  </Grid>
                  <Divider />
                  <CheckboxInput ref={consentRef} label="The person agreed to screening and to recording their coughs"
                    value={form.consent} status={status(shown.consent)} onChange={(v) => set({ consent: v })} />
                </FormLayout>
              </VStack>
            )}

            {step === 1 && (
              <VStack gap={5}>
                <Card padding={4}>
                  <VStack gap={3}>
                    <VStack gap={1}>
                      <Heading level={2}>Answer by voice</Heading>
                      <Text color="secondary">
                        Ask about cough, fever, night sweats, weight loss, blood in sputum and TB at home. The person
                        answers in their own language; you confirm.
                      </Text>
                    </VStack>
                    {voice.state === "recording" ? (
                      <VStack gap={2}>
                        <LevelMeter level={voice.level} active />
                        <Button label={`Stop · ${Math.floor(voice.elapsed)}s`} variant="primary" size="lg" width="100%"
                          icon={<Icon icon="stop" />} onClick={voice.stop} />
                      </VStack>
                    ) : (
                      <Button label={busy.startsWith("Listening") ? busy : "Record the answers"} variant="secondary" size="lg"
                        width="100%" icon={<Icon icon="microphone" />} isLoading={busy.startsWith("Listening")}
                        isDisabled={!!busy && !busy.startsWith("Listening")} onClick={voice.start} />
                    )}
                    {voice.error && <Banner status="error" title={voice.error} description="Allow the microphone, or tap the answers below." />}
                    {heard && (
                      <VStack gap={2}>
                        <HStack gap={2} vAlign="center" wrap="wrap">
                          <Token size="sm" label={heard.language} />
                          <Text type="supporting" color="secondary">What the person said</Text>
                        </HStack>
                        <Text>{heard.english_summary}</Text>
                        {heard.ask_again.length > 0 && (
                          <Banner status="warning" title={`Ask again: ${heard.ask_again.join(", ")}`} />
                        )}
                      </VStack>
                    )}
                  </VStack>
                </Card>

                <VStack gap={2}>
                  <CheckboxList label="Symptoms now" density="spacious" hasDividers
                    value={checked(SYMPTOMS, form.symptoms)} onChange={(v) => sym(changed(SYMPTOMS, form.symptoms, v))}>
                    {SYMPTOMS.map(([k, label]) => (
                      <CheckboxListItem key={k} value={k} label={label}
                        endContent={askAgain(label) ? <Token size="sm" color="orange" label="Ask again" /> : undefined} />
                    ))}
                  </CheckboxList>
                  {!!form.symptoms.cough && (
                    <HStack gap={3} vAlign="center" paddingInline={3}>
                        <StackItem size="fill"><Text>Weeks of cough</Text></StackItem>
                        <Button label="One week less" isIconOnly variant="secondary" size="lg" icon={<Icon icon={Minus} />}
                          isDisabled={weeks <= 0} onClick={() => sym({ cough_weeks: Math.max(0, weeks - 1) })} />
                        <Text type="large" weight="semibold" hasTabularNumbers aria-live="polite">{weeks}</Text>
                        <Button label="One week more" isIconOnly variant="secondary" size="lg" icon={<Icon icon={Plus} />}
                          onClick={() => sym({ cough_weeks: weeks + 1 })} />
                    </HStack>
                  )}
                </VStack>

                <CheckboxList label="Risk groups" density="spacious" hasDividers
                  value={checked(RISKS, form.risks)} onChange={(v) => risk(changed(RISKS, form.risks, v))}>
                  {RISKS.map(([k, label]) => <CheckboxListItem key={k} value={k} label={label} />)}
                </CheckboxList>
              </VStack>
            )}

            {step === 2 && (
              <VStack gap={5}>
                <VStack gap={1}>
                  <Heading level={2}>Record five coughs</Heading>
                  <Text color="secondary">
                    Somewhere quiet. Hold the phone about 30 cm from the mouth and ask for five strong coughs, one
                    breath apart.
                  </Text>
                </VStack>
                <Card padding={5}>
                  <VStack gap={4}>
                    <LevelMeter level={cough.level} active={cough.state === "recording"} />
                    {cough.state === "recording" ? (
                      <Button label={`Stop · ${Math.max(0, COUGH_SECONDS - Math.floor(cough.elapsed))}s left`} variant="primary"
                        size="lg" width="100%" icon={<Icon icon="stop" />} onClick={cough.stop} />
                    ) : (
                      <Button label={busy || (q ? "Record again" : "Start recording")} variant="primary" size="lg" width="100%"
                        icon={<Icon icon="microphone" />} isLoading={!!busy} onClick={cough.start} />
                    )}
                  </VStack>
                </Card>
                {cough.error && <Banner status="error" title={cough.error} description="Allow the microphone and record again." />}
                {q && !busy && (
                  <Banner status={q.ok ? "success" : "warning"} title={q.ok ? `${q.coughs} coughs heard` : "Please record again"}
                    description={q.reasons.length ? (
                      <VStack gap={0.5}>{q.reasons.map((r) => <Text key={r} type="supporting">{r}</Text>)}</VStack>
                    ) : undefined} />
                )}
              </VStack>
            )}

            {step === 3 && res && sc && (
              <VStack gap={4}>
                <Card variant={res.decision === "xray" ? "blue" : "green"} padding={5}>
                  <VStack gap={3}>
                    <Heading level={2}>{res.headline}</Heading>
                    {res.reasons.length > 0 && (
                      <List density="compact" listStyle="disc">
                        {res.reasons.map((r) => <ListItem key={r} label={<Text>{r}</Text>} />)}
                      </List>
                    )}
                    <Text>{res.advice}</Text>
                    {res.decision === "xray" && (
                      <Button label={busy.startsWith("Uploading") ? busy : "Add the chest X-ray"} variant="primary" size="lg"
                        width={wide} icon={<Icon icon="upload" />} isLoading={busy.startsWith("Uploading")}
                        isDisabled={!!busy && !busy.startsWith("Uploading")} onClick={() => xray.current?.click()} />
                    )}
                  </VStack>
                </Card>
                {/* the native file picker: a hidden input the button above opens */}
                <input ref={xray} type="file" hidden accept={XRAY_FILES} onChange={(e) => addXray(e.target.files)} />
                <CoughSummary s={sc} />
                {res.notes.length > 0 && (
                  <VStack gap={1}>{res.notes.map((n) => <Text key={n} type="supporting" color="secondary">{n}</Text>)}</VStack>
                )}
                <Text type="supporting" color="secondary">
                  A suggestion from published WHO rules and the CarePlix Engine. The health worker decides.
                </Text>
              </VStack>
            )}
          </VStack>
        </LayoutContent>
      }
      footer={
        <LayoutFooter>
          {step < 3 ? (
            <HStack gap={3} vAlign="center">
              {!isNarrow && <Text type="supporting" color="secondary">{step + 1} of {STEPS.length}</Text>}
              {!isNarrow && <StackItem size="fill" />}
              {step > 0 && (
                <StackItem size={isNarrow ? "fill" : "static"}>
                  <Button label="Back" variant="secondary" size="lg" width={wide} onClick={back} isDisabled={!!busy || recording} />
                </StackItem>
              )}
              <StackItem size={isNarrow ? "fill" : "static"}>
                {step === 0 && <Button label="Continue" variant="primary" size="lg" width={wide} onClick={continuePerson} />}
                {step === 1 && (
                  <Button label="Continue" variant="primary" size="lg" width={wide} onClick={saveIntake}
                    isLoading={busy === "Saving…"} isDisabled={!!busy && busy !== "Saving…"} />
                )}
                {step === 2 && (
                  <Button label={q ? "See result" : "Skip coughs"} variant={q ? "primary" : "secondary"} size="lg" width={wide}
                    onClick={() => setStep(3)} isDisabled={!!busy || cough.state === "recording"} />
                )}
              </StackItem>
            </HStack>
          ) : (
            <HStack gap={3} vAlign="center" hAlign="end" wrap="wrap">
              <StackItem size={isNarrow ? "fill" : "static"}>
                <Button label="Open the record" variant="secondary" size="lg" width={wide} href={sc ? `/screenings/${sc.id}` : undefined} />
              </StackItem>
              <StackItem size={isNarrow ? "fill" : "static"}>
                <Button label="Screen the next person" variant={res?.decision === "xray" ? "secondary" : "primary"} size="lg"
                  width={wide} onClick={next} isDisabled={!!busy} />
              </StackItem>
            </HStack>
          )}
        </LayoutFooter>
      }
    />
  );
}
