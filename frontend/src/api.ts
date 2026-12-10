export type Route = "automatic" | "human_review" | "fraud_review";
export interface Case {
  id: string;
  claim_id: string;
  description: string;
  source: string;
  status: "analyzed" | "ready" | "invalid";
  route: Route | null;
}
export interface Decision {
  claim_id: string;
  decision: string;
  route: Route;
  explanation: string;
  eligible_amount_eur?: number;
  fraud_score: number;
  citations: string[];
  fraud_signals: string[];
  confidence: number;
}
export interface Evidence {
  evidence_id: string;
  source_ref: string;
  source_type: string;
  claim: string;
  confidence: number;
  attributes: Record<string, unknown>;
}
export interface Finding {
  stage: string;
  status: string;
  summary: string;
  mode: string;
  citations: string[];
  details: Record<string, unknown>;
}
interface Question {
  question: string;
  citations: { evidence_id: string; excerpt: string }[];
}
export interface Store {
  claim_id: string;
  evidences: Evidence[];
  fraud: Record<string, unknown>;
  consistency: { issues: string[]; status: string };
  contract_finding: { citations: string[]; issues: string[] };
  specialist_findings?: Finding[];
  context_review?: { model_version: string; findings: Question[] };
}
export interface Analysis {
  decision: Decision;
  store: Store;
}
export interface Letter {
  subject: string;
  body: string;
}
const base = (import.meta.env.VITE_API_BASE || "/api").replace(/\/$/, "");
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(base + url, init);
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    throw new Error(
      typeof problem?.detail === "string"
        ? problem.detail
        : `Request failed (${response.status}).`,
    );
  }
  return response.json() as Promise<T>;
}
const path = (id: string) => "/claims/" + encodeURIComponent(id);
export const api = {
  list: () => request<Case[]>("/claims"),
  submit: (body: FormData) =>
    request<Case>("/claims", { method: "POST", body }),
  analyze: (id: string) =>
    request<Analysis>(path(id) + "/analysis", { method: "POST" }),
  async result(id: string): Promise<Analysis> {
    const [decision, store] = await Promise.all([
      request<Decision>(path(id) + "/decision"),
      request<Store>(path(id) + "/evidence"),
    ]);
    return { decision, store };
  },
  letter: (id: string) => request<Letter>(path(id) + "/letter"),
  download: (id: string) => base + path(id) + "/letter/download",
};
