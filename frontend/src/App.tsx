import { useCallback, useEffect, useState } from "react";
import {
  ShieldCheck,
  LayoutDashboard,
  FilePlus2,
  BookOpen,
  PanelLeft,
  ChevronRight,
} from "lucide-react";
import { Dashboard } from "./features/Dashboard";
import { NewClaim } from "./features/NewClaim";
import { Claim } from "./features/Claim";
import { api, type Case } from "./api";
import { Notice } from "./ui";
export default function App() {
  const [cases, setCases] = useState<Case[]>([]),
    [route, setRoute] = useState(location.hash),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(true);
  const refresh = useCallback(() => {
    api
      .list()
      .then((x) => {
        setCases(x);
        setError("");
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);
  useEffect(() => {
    refresh();
    const update = () => setRoute(location.hash);
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, [refresh]);
  const newClaim = route === "#/new",
    id = route.startsWith("#/claim/") ? route.slice(8) : null,
    item = cases.find((c) => c.id === id);
  return (
    <div className="shell">
      <aside>
        <a className="brand" href="#/">
          <ShieldCheck size={31} />
          <span>VeriClaim</span>
        </a>
        <div className="navlabel">WORKSPACE</div>
        <a className={!newClaim ? "nav active" : "nav"} href="#/">
          <LayoutDashboard size={17} />
          Claim register
        </a>
        <a className={newClaim ? "nav active" : "nav"} href="#/new">
          <FilePlus2 size={17} />
          New claim
        </a>
        <div className="asfooter">
          <ShieldCheck size={16} />
          Automobile claims
        </div>
      </aside>
      <div className="content">
        <header>
          <div>
            <PanelLeft size={16} />
            <i />
            Claims workspace
          </div>
          <span>
            <BookOpen size={15} /> Review desk
          </span>
        </header>
        <main>
          {error && (
            <Notice>
              {error} <button onClick={refresh}>Retry</button>
            </Notice>
          )}
          {newClaim ? (
            <NewClaim
              onCreated={(c) => {
                setCases((old) => [c, ...old]);
                location.hash = "/claim/" + c.id;
              }}
            />
          ) : loading ? (
            <p role="status">Loading claims…</p>
          ) : id ? (
            item ? (
              <Claim key={id} item={item} refresh={refresh} />
            ) : (
              <p>
                Claim unavailable. <a href="#/">Return to register</a>
              </p>
            )
          ) : (
            <Dashboard cases={cases} />
          )}
        </main>
        <footer>
          VeriClaim <ChevronRight size={12} /> Evidence-based claim review
        </footer>
      </div>
    </div>
  );
}
