import { FindingCard } from "./FindingCard";
import { useEffect, useState } from "react";
import {
  Play,
  Download,
  Printer,
  FileSearch,
  ChevronRight,
} from "lucide-react";
import { api, type Analysis, type Case, type Letter } from "../api";
import { Badge, money, Notice } from "../ui";
export function Claim({ item, refresh }: { item: Case; refresh: () => void }) {
  const [result, setResult] = useState<Analysis | null>(null),
    [letter, setLetter] = useState<Letter | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [tab, setTab] = useState("Analysis");
  useEffect(() => {
    let active = true;
    if (item.status === "analyzed") {
      setBusy(true);
      api
        .result(item.id)
        .then((r) => {
          if (active) setResult(r);
        })
        .catch((e) => {
          if (active) setError(e.message);
        })
        .finally(() => {
          if (active) setBusy(false);
        });
    }
    return () => {
      active = false;
    };
  }, [item.id, item.status]);
  async function analyze() {
    setBusy(true);
    setError("");
    try {
      setResult(await api.analyze(item.id));
      refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function change(name: string) {
    setTab(name);
    if (name === "Decision letter") {
      try {
        setLetter(await api.letter(item.id));
      } catch (e) {
        setError((e as Error).message);
      }
    }
  }
  const d = result?.decision,
    s = result?.store;
  if (item.status === "invalid")
    return (
      <Notice>
        Saved evidence for {item.claim_id} failed validation. Inspect the
        original dossier.
      </Notice>
    );
  return (
    <>
      <div className="crumb">
        <a href="#/">Workspace</a> / Claim file
      </div>
      <div className="pagehead">
        <div>
          <h1>{item.claim_id}</h1>
          <p>{item.description}</p>
        </div>
        <Badge route={d?.route ?? item.route} />
      </div>
      {error && <Notice>{error}</Notice>}
      {busy && <p role="status">Reading and validating the dossier…</p>}
      {!result && !busy && (
        <section className="panel bodypanel">
          <FileSearch />
          <h2>Dossier ready</h2>
          <p>Analyze the submitted evidence to determine the next action.</p>
          <button className="primary" onClick={analyze}>
            <Play size={16} />
            Run analysis
          </button>
        </section>
      )}
      {d && s && (
        <>
          <nav className="tabs">
            {["Analysis", "Decision & evidence", "Decision letter"].map((t) => (
              <button
                key={t}
                aria-pressed={t === tab}
                onClick={() => change(t)}
              >
                {t}
              </button>
            ))}
          </nav>
          {tab === "Analysis" && (
            <section className="panel bodypanel">
              <h2>Specialist findings</h2>
              <p>
                {item.source === "Recorded replay"
                  ? "Recorded analysis · offline replay"
                  : "Completed analysis from the submitted dossier"}
              </p>
              <article>
                <h3>Contract reasoning</h3>
                <p>
                  {s.contract_finding.issues.join(" ") ||
                    "Policy terms resolved."}
                </p>
                <code>{s.contract_finding.citations.join(" · ")}</code>
              </article>
              <article>
                <h3>Consistency audit</h3>
                <p>{s.consistency.issues.join(" ") || s.consistency.status}</p>
              </article>
              {s.specialist_findings?.map((f) => (
                <FindingCard key={f.stage} finding={f} />
              ))}
              {s.context_review?.findings.map((f) => (
                <article key={f.question}>
                  <h3>Contextual review</h3>
                  <p>{f.question}</p>
                  {f.citations.map((c) => (
                    <blockquote key={c.evidence_id}>
                      {c.excerpt}
                      <code>{c.evidence_id}</code>
                    </blockquote>
                  ))}
                </article>
              ))}
              <button
                className="secondary"
                onClick={() => change("Decision & evidence")}
              >
                Inspect decision <ChevronRight size={16} />
              </button>
            </section>
          )}
          {tab === "Decision & evidence" && (
            <section className="panel bodypanel">
              <h2>Arbitration decision</h2>
              <div className="facts">
                <div>
                  Coverage<strong>{d.decision.replace("_", " ")}</strong>
                </div>
                <div>
                  Eligible amount
                  <strong>
                    {d.eligible_amount_eur != null
                      ? money(d.eligible_amount_eur)
                      : d.decision === "not_covered"
                        ? "Not applicable"
                        : "Undetermined"}
                  </strong>
                </div>
                <div>
                  Fraud score<strong>{d.fraud_score}</strong>
                </div>
              </div>
              <p>{d.explanation}</p>
              <h3>Cited evidence</h3>
              <div className="citations">
                {d.citations.map((id) => {
                  const e = s.evidences.find(
                    (r) =>
                      r.evidence_id === id || r.attributes.clause_id === id,
                  );
                  return (
                    <a
                      key={id}
                      href={"#e-" + (e?.evidence_id || id)}
                      onClick={(ev) => {
                        ev.preventDefault();
                        document
                          .getElementById("e-" + (e?.evidence_id || id))
                          ?.scrollIntoView({ block: "center" });
                      }}
                    >
                      {id}
                    </a>
                  );
                })}
              </div>
              {s.evidences.map((e) => (
                <article id={"e-" + e.evidence_id} key={e.evidence_id}>
                  <small>{e.source_type}</small>
                  <h3>{e.evidence_id}</h3>
                  <p>{e.claim}</p>
                  <code>{e.source_ref}</code>
                  <details>
                    <summary>Provenance</summary>
                    <pre>{JSON.stringify(e.attributes, null, 2)}</pre>
                  </details>
                </article>
              ))}
            </section>
          )}
          {tab === "Decision letter" && (
            <section className="panel bodypanel">
              <div className="tablehead">
                <h2>Decision letter</h2>
                <a className="secondary" href={api.download(item.id)} download>
                  <Download size={16} />
                  Download text
                </a>
              </div>
              {letter ? (
                <>
                  <div className="letter">{letter.body}</div>
                  <button
                    className="secondary printbutton"
                    onClick={() => window.print()}
                  >
                    <Printer size={16} />
                    Print or save PDF
                  </button>
                </>
              ) : (
                <p>Loading letter…</p>
              )}
            </section>
          )}
        </>
      )}
    </>
  );
}
