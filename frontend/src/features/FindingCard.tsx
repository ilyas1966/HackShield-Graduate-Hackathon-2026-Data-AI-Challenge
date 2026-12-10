import type { Finding } from "../api";

function records(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value)
    ? value.filter((r) => r && typeof r === "object")
    : [];
}

export function FindingCard({ finding }: { finding: Finding }) {
  const { stage, mode, status, summary, details } = finding;
  const comparisons = records(details.comparisons);
  const passages = records(details.passages);
  return (
    <article className="finding">
      <div className="findingtitle">
        <h3>
          {stage === "vision"
            ? "Image verification"
            : stage === "audio"
              ? "Audio statement"
              : "Policy retrieval"}
        </h3>
        <small>
          {mode.replaceAll("_", " ")} · {status}
        </small>
      </div>
      <p>{summary}</p>
      {comparisons.map((row, i) => (
        <blockquote key={i}>
          <b>{String(row.verdict ?? "").replaceAll("_", " ")}</b>
          <p>{String(row.statement ?? row.excerpt ?? "")}</p>
          {row.reason != null && <p>{String(row.reason)}</p>}
          <code>{String(row.statement_ref ?? row.source_ref ?? "")}</code>
        </blockquote>
      ))}
      {passages.length > 0 && (
        <details>
          <summary>{passages.length} retrieved passages</summary>
          {passages.map((p, i) => (
            <blockquote key={i}>
              <b>{String(p.clause_id)}</b>
              <p>{String(p.excerpt)}</p>
              <code>{String(p.source_ref)}</code>
            </blockquote>
          ))}
        </details>
      )}
      <details>
        <summary>Evidence record</summary>
        <pre>{JSON.stringify(details, null, 2)}</pre>
      </details>
    </article>
  );
}
