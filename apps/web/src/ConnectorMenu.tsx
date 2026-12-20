import { useSalesLocale } from "./useSalesLocale";
/**
 * The composer's + button: search the connectors and choose which sources the next
 * questions use. It shares its state with the Sources and Consultant menus. Accounts,
 * workspace syncs and permissions are managed on the Connectors page only.
 */
import { useEffect, useState } from "react";
import { BusinessLogo } from "./BusinessLogos";
import { DriveLogo, GmailLogo } from "./GoogleCards";
import { WorkspaceLogo } from "./WorkspacePanels";
import { searchRows, type PickerMode, type PickerRow, type RowKey } from "./sourcePicker";
import { moveRows } from "./shell/moveRows";
import { Popover } from "./shell/Popover";
import { Icon } from "./shell/ui";
import { WebApprovalField, type WebApprovalProps } from "./shell/WebApprovalField";

function Logo({ k }: { k: RowKey }) {
  switch (k) {
    case "drive":
      return <DriveLogo />;
    case "gmail":
      return <GmailLogo />;
    case "sheets":
    case "calendar":
      return <WorkspaceLogo service={k} />;
    case "google_docs":
    case "odoo":
    case "jira":
    case "slack":
    case "web_search":
      return <BusinessLogo provider={k} />;
    case "github":
      return (
        <svg className="glogo" viewBox="0 0 16 16" aria-hidden="true">
          <path
            fill="currentColor"
            d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z"
          />
        </svg>
      );
    case "documents":
      return <Icon k="files" />;
    case "policies":
      return <Icon k="book" />;
    case "sales_reports":
      return <Icon k="chart" />;
    case "local_folder":
      return <Icon k="folder" />;
    default:
      return <Icon k="db" />;
  }
}

const NOTES: Record<PickerMode, string | null> = {
  normal: "One source at a time. Turn on Consultant to combine sources.",
  consultant: null,
  view: "Questions about a dashboard view use the sales data only. Remove the view in Ask to use another source.",
};

export interface ConnectorMenuProps {
  mode: PickerMode;
  consultantOn: boolean;
  rows: PickerRow[];
  onPick: (key: RowKey) => void;
  /** The state of the list: rows that are known are shown while the others load. */
  loading: boolean;
  failed: boolean;
  onOpen: () => void;
  onManage: (to: "connectors" | "activity" | "files") => void;
  /** Consultant: nothing is selected, so questions cannot be sent. */
  warning: string | null;
  /** Consultant with Web search on: the query to approve, without which nothing is searched. */
  web: WebApprovalProps | null;
}

export function ConnectorMenu(props: ConnectorMenuProps) {
  const { t } = useSalesLocale();
  return (
    <Popover
      label={t("Connectors")}
      title={t("Connectors")}
      className="ib connector-plus"
      prefer="above"
      panelLabel={t("Connectors for this chat")}
      panelClass="connector-pop"
      trigger={<Icon k="plus" size={21} />}
    >
      {() => <Panel {...props} />}
    </Popover>
  );
}

function Panel({ mode, consultantOn, rows, onPick, loading, failed, onOpen, onManage, warning, web }: ConnectorMenuProps) {
  const { ar, language, t, toggle } = useSalesLocale();
  const [query, setQuery] = useState("");
  // The status is read again each time the menu opens.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => onOpen(), []);
  const found = searchRows(rows, query);
  const matches = ar && query.trim() ? rows.filter(row => found.includes(row) || t(row.name).includes(query.trim())) : found;
  const note = mode === "normal" && !consultantOn ? "One source at a time." : NOTES[mode];
  return (
    <div {...language} className="connector-in" onKeyDown={moveRows}>
      <input
        type="search"
        data-autofocus
        value={query}
        dir="auto"
        placeholder={t("Search connectors")}
        aria-label={t("Search connectors")}
        autoComplete="off"
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.preventDefault(); // searching never sends the question
        }}
      />
      <div className="connector-rows" role={mode === "consultant" ? "group" : "radiogroup"} aria-label={t("Sources for this chat")}>
        {matches.map((r) => (
          <Row key={r.key} row={r} onPick={onPick} onManage={onManage} />
        ))}
        {matches.length === 0 ? (
          <p className="connector-note" role="status">
            {query.trim() ? ar ? `لا يوجد موصل يطابق «${query.trim()}».` : `No connector matches “${query.trim()}”.` : t("No connectors are available.")}
          </p>
        ) : null}
        {loading ? (
          <p className="connector-note" role="status">
            <span className="spin" aria-hidden /> {t("Checking connections…")}
          </p>
        ) : null}
        {failed && !loading ? (
          <p className="connector-note" role="alert">
            {t("Some connections could not be checked.")}{" "}
            <button type="button" className="linklike" data-row onClick={onOpen}>
              {t("Try again")}
            </button>
          </p>
        ) : null}
      </div>
      {web ? <WebApprovalField {...web} /> : null}
      {warning ? (
        <p className="connector-note warn" role="alert">
          {t(warning)}
        </p>
      ) : note ? (
        <p className="connector-note">{t(note)}</p>
      ) : null}
      <div className="connector-foot">
        <button type="button" data-row lang={ar ? "en" : "ar"} onClick={toggle}>{ar ? "English" : "العربية"}</button>
        <button type="button" data-row onClick={() => onManage("connectors")}>
          {t("Manage connectors")}
        </button>
      </div>
    </div>
  );
}

function Row({ row, onPick, onManage }: { row: PickerRow; onPick: (key: RowKey) => void; onManage: ConnectorMenuProps["onManage"] }) {
  const { t } = useSalesLocale();
  const { action } = row;
  if (row.choice === "none")
    return (
      <div className="connector-item" title={row.hint ? t(row.hint) : undefined}>
        <Logo k={row.key} />
        <span className="nm">{t(row.name)}</span>
        {action ? (
          <button type="button" className="act" data-row aria-label={`${t(action.label)} ${t(row.name)}`} onClick={() => onManage(action.to)}>
            {t(action.label)}
          </button>
        ) : (
          <span className="st">{t(row.status ?? "")}</span>
        )}
      </div>
    );
  return (
    <button
      type="button"
      className="connector-item"
      data-row
      role={row.choice === "many" ? "switch" : "radio"}
      aria-checked={row.checked}
      aria-disabled={row.disabled || undefined}
      title={row.hint ? t(row.hint) : undefined}
      onClick={() => {
        if (!row.disabled) onPick(row.key);
      }}
    >
      <Logo k={row.key} />
      <span className="nm">{t(row.name)}</span>
      <span className="sw" aria-hidden />
    </button>
  );
}
