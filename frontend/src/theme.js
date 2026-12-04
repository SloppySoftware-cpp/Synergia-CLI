// Theme preference: "light" (default) | "dark" | "system", persisted locally.
import { useEffect, useState } from "react";

const KEY = "synergia.theme";
const media = () => window.matchMedia?.("(prefers-color-scheme: dark)");

export function storedTheme() {
  const v = localStorage.getItem(KEY);
  return v === "dark" || v === "system" ? v : "light";
}

export function resolve(pref) {
  return pref === "system" ? (media()?.matches ? "dark" : "light") : pref;
}

export function applyStoredTheme(pref = storedTheme()) {
  document.documentElement.classList.toggle("dark", resolve(pref) === "dark");
}

export function useTheme() {
  const [pref, setPref] = useState(storedTheme);
  useEffect(() => {
    localStorage.setItem(KEY, pref);
    applyStoredTheme(pref);
    if (pref !== "system") return undefined;
    const m = media();
    const on = () => applyStoredTheme("system");
    m?.addEventListener?.("change", on);
    return () => m?.removeEventListener?.("change", on);
  }, [pref]);
  return [pref, setPref, resolve(pref)];
}
