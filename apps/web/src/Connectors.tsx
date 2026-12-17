import { useEffect, useRef, useState, type ComponentProps } from "react";
import { GoogleCards } from "./GoogleCards";
import { IntegrationCards } from "./IntegrationCards";
import { admin, type AdminSource } from "./admin";
import { desktop } from "./desktop";
import { Icon } from "./shell/ui";

type Props = ComponentProps<typeof GoogleCards> & {
  enabled?: string[];
  canAdmin: boolean;
  navigate: (view: "connectors" | "activity" | "files") => void;
};

function ManagedSources({ token, enabled, canAdmin, navigate }: Props) {
  const [sources, setSources] = useState<AdminSource[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!canAdmin) return;
    let active = true;
    admin.sources(token).then(
      rows => { if (active) setSources(rows); },
      () => { if (active) setError("Could not load managed sources."); },
    );
    return () => { active = false; };
  }, [canAdmin, token]);

  async function toggle(source: AdminSource) {
    const pause = source.status === "active";
    if (!window.confirm(`${pause ? "Pause" : "Resume"} ${source.name} for everyone in this workspace?`)) return;
    setBusy(true);
    setError("");
    try {
      await admin.updateSource(token, source.source_id, { status: pause ? "paused" : "active" });
      setSources(await admin.sources(token));
    } catch {
      setError("Unable to update the source. Reopen Connectors to check its status.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="managed-sources">
    {(["github", "local_folder"] as const).map(kind => {
      const git = kind === "github";
      const name = git ? "GitHub" : "Local folders";
      const available = enabled?.includes(kind);
      const rows = sources.filter(s => s.kind === kind);
      const setup = git ? canAdmin : !!desktop();
      return <div key={kind}>
        <div className="connector-row">
          <Icon k={git ? "branch" : "files"} size={21} />
          <div className="grow"><strong>{name}</strong>
            <small>{!enabled ? "Checking…" : !available ? "Off for this workspace" :
              git ? (canAdmin ? "Activity → Sources" : "Managed by your organization") :
              setup ? "Manage folders in Files" : "Available in the desktop app"}</small>
          </div>
          {available && setup && <button type="button" className="btn sm" onClick={() => navigate(git ? "activity" : "files")}>
            {git ? "Activity" : "Files"}
          </button>}
        </div>
        {available && rows.map(source => <div key={source.source_id} className="connector-row source-switch">
          <div className="grow">{source.name}<small>Workspace sync · {source.status}</small></div>
          <button type="button" className="connector-toggle" role="switch" aria-label={source.name + " workspace sync"}
            aria-checked={source.status === "active"} disabled={busy || !!error} onClick={() => void toggle(source)} />
        </div>)}
      </div>;
    })}
    {error && <p role="alert">{error}</p>}
  </div>;
}

export function ConnectorPage(props: Props) {
  return <div className="page connector-page">
    <div className="page-h"><h1>Connectors</h1></div>
    <p className="lead">Connect your accounts and manage the sources your workspace syncs.</p>
    <GoogleCards {...props} layout="page" />
    <h2>Workspace sources</h2>
    <ManagedSources {...props} />
    <IntegrationCards token={props.token} />
  </div>;
}

export function ConnectorMenu(props: Props) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: Event) => {
      if (!wrap.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [open]);

  return <div ref={wrap} className="connector-pick" onKeyDown={event => {
    if (open && event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      trigger.current?.focus();
    }
  }}>
    <button ref={trigger} type="button" className="ib" aria-label="Connectors" title="Connectors"
      aria-expanded={open} onClick={() => setOpen(!open)}><Icon k="plus" size={21} /></button>
    {open && <div className="connector-menu" role="group" aria-label="Quick connections">
      <GoogleCards {...props} layout="menu" />
      <ManagedSources {...props} />
      <button className="btn sm" type="button" onClick={() => props.navigate("connectors")}>Manage connectors</button>
    </div>}
  </div>;
}
