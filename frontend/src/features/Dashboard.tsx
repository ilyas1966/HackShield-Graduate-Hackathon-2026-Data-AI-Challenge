import { useState } from "react";
import {
  ArrowUpRight,
  Files,
  Search,
  Plus,
  FolderOpen,
  ListFilter,
} from "lucide-react";
import { Badge, routeNames } from "../ui";
import type { Case, Route } from "../api";
export function Dashboard({ cases }: { cases: Case[] }) {
  const [search, setSearch] = useState(""),
    [filter, setFilter] = useState("all");
  const routes: Route[] = ["automatic", "human_review", "fraud_review"];
  const counts = routes.map((r) => cases.filter((c) => c.route === r).length);
  const analyzed = counts.reduce((a, b) => a + b, 0),
    pending = cases.filter((c) => c.status === "ready").length;
  const filtered = cases.filter(
    (c) =>
      (filter === "all" || (c.route ?? c.status) === filter) &&
      [c.claim_id, c.description, c.source]
        .join(" ")
        .toLowerCase()
        .includes(search.toLowerCase()),
  );
  return (
    <>
      <div className="pagehead">
        <div>
          <div className="crumb">Workspace / Overview</div>
          <h1>Claims overview</h1>
          <p>
            Review automobile claims and trace each decision to its evidence.
          </p>
        </div>
        <a className="primary" href="#/new">
          <Plus size={17} />
          New claim
        </a>
      </div>
      <section className="summary" aria-label="Portfolio summary">
        <div className="total">
          <div className="statlabel">
            <Files size={17} /> Claim files
          </div>
          <strong>{String(cases.length).padStart(2, "0")}</strong>
          <small>{pending} ready to analyze</small>
        </div>
        <div className="distribution">
          <div className="statlabel">
            Decision routing <span>{analyzed} analyzed</span>
          </div>
          <div className="bar">
            {counts.map((n, i) => (
              <span
                className={routes[i]}
                key={i}
                style={{ flex: n, display: n ? "block" : "none" }}
              />
            ))}
          </div>
          <div className="legend">
            {routes.map((r, i) => (
              <div key={r}>
                <i className={r} />
                <b>{counts[i]}</b>
                {routeNames[r]}
              </div>
            ))}
          </div>
        </div>
      </section>
      <section className="panel">
        <div className="tablehead">
          <div>
            <h2>Claim register</h2>
            <p>Uploaded dossiers and reproducible demonstration cases.</p>
          </div>
          <span className="recordcount">{cases.length} files</span>
        </div>
        <div className="filters">
          <label className="search">
            <Search size={16} />
            <input
              aria-label="Search claims"
              placeholder="Search claims…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          <label className="filter">
            <ListFilter size={15} />
            <select
              aria-label="Filter route"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="all">All routes</option>
              <option value="ready">Ready to analyze</option>
              {routes.map((r) => (
                <option value={r} key={r}>
                  {routeNames[r]}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Claim reference</th>
                <th>Incident statement</th>
                <th>Source</th>
                <th>Disposition</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {filtered.map((c) => (
                <tr key={c.id}>
                  <td>
                    <a className="ref" href={"#/claim/" + c.id}>
                      <FolderOpen size={16} />
                      {c.claim_id}
                    </a>
                  </td>
                  <td className="desc">{c.description}</td>
                  <td>{c.source}</td>
                  <td>
                    {c.status === "invalid" ? (
                      "Invalid evidence"
                    ) : (
                      <Badge route={c.route} />
                    )}
                  </td>
                  <td>
                    <a
                      aria-label={"Open " + c.claim_id}
                      className="open"
                      href={"#/claim/" + c.id}
                    >
                      <ArrowUpRight size={17} />
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!filtered.length && (
          <div className="empty">No claims match this view.</div>
        )}
      </section>
    </>
  );
}
