import { useSyncExternalStore } from "react";
import { salesArabic } from "./salesLocale";

const key = "niletech.sales.language";
function initial() {
  try {
    const language = window.localStorage.getItem(key) ?? navigator.language;
    return language.startsWith("ar");
  } catch {
    return false;
  }
}
let arabic = initial();
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
function toggle() {
  arabic = !arabic;
  try {
    window.localStorage.setItem(key, arabic ? "ar" : "en");
  } catch { /* Session only when storage is disabled. */ }
  listeners.forEach(listener => listener());
}
const english = (text: string) => text;
export function useSalesLocale() {
  const ar = useSyncExternalStore(subscribe, () => arabic);
  return { ar, t: ar ? salesArabic : english, toggle, language: ar ? {lang: "ar", dir: "rtl"} : {lang: "en"} };
}
