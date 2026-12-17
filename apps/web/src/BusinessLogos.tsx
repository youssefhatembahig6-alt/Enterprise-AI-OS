/** Logos for the Business sources rows, drawn at the same size as the Google Workspace logos. */
import type { Provider } from "./integrations";

export function BusinessLogo({ provider }: { provider: Provider }) {
  switch (provider) {
    case "google_docs":
      return <svg className="glogo" viewBox="0 0 32 32" aria-hidden="true">
        <path fill="#4285f4" d="M7 2h13l7 7v19q0 2-2 2H7q-2 0-2-2V4q0-2 2-2Z" />
        <path fill="#a1c2fa" d="M20 2l7 7h-5q-2 0-2-2Z" />
        <path fill="none" stroke="#fff" strokeWidth="2" d="M10 15h12M10 19h12M10 23h8" />
      </svg>;
    case "odoo":
      return <svg className="glogo" viewBox="0 0 32 32" aria-hidden="true">
        <rect x="2" y="2" width="28" height="28" rx="6" fill="#714b67" />
        <circle cx="16" cy="16" r="7" fill="none" stroke="#fff" strokeWidth="3.4" />
      </svg>;
    case "jira":
      return <svg className="glogo" viewBox="0 0 32 32" aria-hidden="true">
        <path fill="#2684ff" d="M28.6 15 17 3.4 16 2.4 7.3 11.1 3.4 15a1.4 1.4 0 0 0 0 2L11.4 25 16 29.6l8.7-8.7.2-.2L28.6 17a1.4 1.4 0 0 0 0-2ZM16 19.8 12.2 16 16 12.2 19.8 16Z" />
        <path fill="#0052cc" d="M16 12.2a6.4 6.4 0 0 1 0-9L7.3 11.9l4.8 4.8Z" />
        <path fill="#1d7afc" d="M19.8 16 16 19.8a6.4 6.4 0 0 1 0 9l8.7-8.7Z" />
      </svg>;
    case "slack":
      return <svg className="glogo" viewBox="0 0 32 32" aria-hidden="true">
        <rect x="11" y="3" width="5" height="13" rx="2.5" fill="#36c5f0" />
        <rect x="3" y="11" width="13" height="5" rx="2.5" fill="#36c5f0" />
        <rect x="16" y="11" width="13" height="5" rx="2.5" fill="#2eb67d" />
        <rect x="16" y="3" width="5" height="13" rx="2.5" fill="#2eb67d" />
        <rect x="16" y="16" width="5" height="13" rx="2.5" fill="#ecb22e" />
        <rect x="16" y="16" width="13" height="5" rx="2.5" fill="#ecb22e" />
        <rect x="3" y="16" width="13" height="5" rx="2.5" fill="#e01e5a" />
        <rect x="11" y="16" width="5" height="13" rx="2.5" fill="#e01e5a" />
      </svg>;
    case "web_search":
      return <svg className="glogo" viewBox="0 0 32 32" aria-hidden="true">
        <circle cx="14" cy="14" r="10" fill="#e8f0fe" stroke="#1a73e8" strokeWidth="2" />
        <path fill="none" stroke="#1a73e8" strokeWidth="1.6" d="M4 14h20M14 4q-5 10 0 20M14 4q5 10 0 20" />
        <path stroke="#1a73e8" strokeWidth="3.4" strokeLinecap="round" d="M21.5 21.5 28 28" />
      </svg>;
  }
}
