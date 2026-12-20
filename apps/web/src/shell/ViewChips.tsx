/** The dashboard view the next questions are limited to, above the composer. Every part is
 * shown; the comparison, the region and the whole view can be removed. */
import type { DashboardView } from "../dashboard";
import { Icon } from "./ui";

export function ViewChips({ view, onChange }: { view: DashboardView; onChange: (v: DashboardView | null) => void }) {
  return (
    <div className="view-chips" role="group" aria-label="Dashboard view used for this question">
      <span className="k">
        <Icon k="grid" size={14} /> Dashboard view
      </span>
      <span className="chip">{view.period.label}</span>
      {view.comparison ? (
        <span className="chip">
          vs {view.comparison.label}
          <button type="button" aria-label="Remove the comparison" title="Remove the comparison" onClick={() => onChange({ ...view, comparison: null })}>
            <Icon k="x" size={12} />
          </button>
        </span>
      ) : null}
      <span className="chip">
        {view.region?.label ?? "All regions"}
        {view.region ? (
          <button type="button" aria-label={`Remove ${view.region.label}: ask about all regions`} title="Ask about all regions" onClick={() => onChange({ ...view, region: null })}>
            <Icon k="x" size={12} />
          </button>
        ) : null}
      </span>
      <span className="chip">{view.currency}</span>
      <span className="chip" title={view.source}>
        Company sales data
      </span>
      <button type="button" className="linklike small" onClick={() => onChange(null)}>
        Remove view
      </button>
    </div>
  );
}
