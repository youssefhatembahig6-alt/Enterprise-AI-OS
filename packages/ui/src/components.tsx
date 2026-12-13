import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from "react";
import { cn } from "./cn";

// Shared building blocks in the NileTech Assistant look (prototype .btn, .card, .chip, input.f).
// Their colours, radius and font come from the skin tokens in styles.css.

type ButtonVariant = "primary" | "secondary";

export function Button({
  variant = "primary",
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant }) {
  return <button className={cn("btn", variant === "primary" && "p", className)} {...props} />;
}

export function Field({
  label,
  id,
  className,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { label: string; id: string }) {
  return (
    <div className="flex flex-col">
      <label htmlFor={id} className="l">
        {label}
      </label>
      <input id={id} className={cn("f", className)} {...props} />
    </div>
  );
}

export function Card({ title, children }: { title?: ReactNode; children: ReactNode }) {
  return (
    <section className="card w-full">
      {title ? <h3>{title}</h3> : null}
      {children}
    </section>
  );
}

export type StatusTone = "ok" | "warn" | "error" | "unknown";

export function StatusPill({ tone, children }: { tone: StatusTone; children: ReactNode }) {
  const tones: Record<StatusTone, string> = { ok: "ok", warn: "warn", error: "crit", unknown: "" };
  return (
    <span role="status" className={cn("chip", tones[tone])}>
      {children}
    </span>
  );
}

export function Alert({ children }: { children: ReactNode }) {
  return (
    <div role="alert" className="alert">
      {children}
    </div>
  );
}
