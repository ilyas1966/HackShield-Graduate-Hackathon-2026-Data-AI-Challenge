import { useState } from "react";
import { FileUp, ArrowRight } from "lucide-react";
import { api, type Case } from "../api";
import { Notice } from "../ui";
export function NewClaim({ onCreated }: { onCreated: (item: Case) => void }) {
  const [files, setFiles] = useState<File[]>([]),
    [policy, setPolicy] = useState<File | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    const form = new FormData(event.currentTarget);
    const body = new FormData();
    const terms = {
      policy_id: form.get("policy_id"),
      effective_from: form.get("start") || undefined,
      effective_to: form.get("end") || undefined,
      coverage: String(form.get("coverage") || "")
        .split(",")
        .map((v) => v.trim())
        .filter(Boolean),
      deductible_eur: form.get("deductible")
        ? Number(form.get("deductible"))
        : undefined,
      contract_ref: policy?.name,
    };
    if (policy && !terms.policy_id) {
      setError("Enter the policy reference for the wording you selected.");
      setBusy(false);
      return;
    }
    body.set(
      "dossier",
      JSON.stringify({
        claim_id: form.get("claim_id"),
        incident: {
          date: form.get("date"),
          description: form.get("description"),
          type: form.get("type"),
          estimated_amount_eur: Number(form.get("amount")),
        },
        policy: terms.policy_id ? terms : undefined,
      }),
    );
    for (const f of [...files, ...(policy ? [policy] : [])])
      body.append("files", f);
    try {
      onCreated(await api.submit(body));
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
      setBusy(false);
    }
  }
  return (
    <>
      <div className="crumb">
        <a href="#/">Workspace</a> / Intake
      </div>
      <h1>New claim</h1>
      <p className="subtitle">
        Submit the loss statement and supporting files for analysis.
      </p>
      <form onSubmit={submit} className="panel form">
        <h2>Incident details</h2>
        <div className="formgrid">
          <label>
            Claim reference
            <input
              name="claim_id"
              required
              maxLength={128}
              placeholder="e.g. AUTO-001"
            />
          </label>
          <label>
            Loss date
            <input name="date" type="date" required />
          </label>
          <label>
            Incident type
            <select name="type">
              <option value="collision">Collision</option>
              <option value="mechanical_failure">Mechanical failure</option>
              <option value="unspecified">Unspecified</option>
            </select>
          </label>
          <label>
            Declared amount (EUR)
            <input name="amount" required type="number" min="0" step=".01" />
          </label>
          <label className="wide">
            Claimant statement
            <textarea name="description" rows={3} maxLength={8000} required />
          </label>
        </div>
        <h2>Policy details</h2>
        <div className="formgrid">
          <label>
            Policy reference
            <input name="policy_id" />
          </label>
          <label>
            Coverage codes
            <input name="coverage" placeholder="e.g. collision_damage" />
          </label>
          <label>
            Effective from
            <input name="start" type="date" />
          </label>
          <label>
            Effective through
            <input name="end" type="date" />
          </label>
          <label>
            Deductible (EUR)
            <input name="deductible" type="number" min="0" step=".01" />
          </label>
          <label>
            Policy wording
            <input
              aria-label="Policy wording"
              type="file"
              accept=".md,.txt,.pdf"
              onChange={(e) => setPolicy(e.target.files?.[0] ?? null)}
            />
          </label>
        </div>
        <h2>Supporting evidence</h2>
        <label className="drop">
          <FileUp size={24} />
          <span>Attach repair documents, images or audio</span>
          <small>TXT, PDF, PNG, JPEG, WebP or WAV · 16 MiB per file</small>
          <input
            aria-label="Supporting files"
            type="file"
            multiple
            accept=".txt,.pdf,.png,.jpg,.jpeg,.webp,.wav"
            onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
          />
        </label>
        {error && <Notice>{error}</Notice>}
        <div className="formfoot">
          <a href="#/">Cancel</a>
          <button disabled={busy} className="primary">
            {busy ? "Submitting…" : "Submit dossier"}
            <ArrowRight size={16} />
          </button>
        </div>
      </form>
    </>
  );
}
