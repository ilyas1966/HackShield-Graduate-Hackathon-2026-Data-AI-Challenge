import {
  AlertCircle,
  CheckCircle2,
  Clock3,
  UsersRound,
  ShieldAlert,
} from "lucide-react";
import type { Route } from "./api";
export const routeNames: Record<Route, string> = {
  automatic: "Automatic",
  human_review: "Human review",
  fraud_review: "Specialist review",
};
export function Badge({ route }: { route: Route | null }) {
  const Icon =
    route === "automatic"
      ? CheckCircle2
      : route === "human_review"
        ? UsersRound
        : route === "fraud_review"
          ? ShieldAlert
          : Clock3;
  return (
    <span className={"badge " + (route || "ready")}>
      <Icon size={13} />
      {route ? routeNames[route] : "Ready to analyze"}
    </span>
  );
}
export function Notice({ children }: { children: React.ReactNode }) {
  return (
    <div role="alert" className="notice">
      <AlertCircle size={18} />
      {children}
    </div>
  );
}
export const money = (n: number) =>
  new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR" }).format(
    n,
  );
