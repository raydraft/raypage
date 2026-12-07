import { useEffect, useSyncExternalStore } from "react";
import labels from "./locales/en.json";
import messages from "./locales/messages.en.json";

const english = { ...labels, ...messages };

export type Language = "de" | "en";
export type TranslationKey = keyof typeof english;
const storageKey = "raypage.language";
const listeners = new Set<() => void>();
const validLanguage = (value: string | null): Language => value === "en" ? "en" : "de";
function storedLanguage(): Language {
  try { return validLanguage(localStorage.getItem(storageKey)); }
  catch { return "de"; }
}
let language: Language = storedLanguage();
export const getLanguage = () => language;
export const locale = () => language === "en" ? "en-GB" : "de-DE";

export function setLanguage(next: Language) {
  language = validLanguage(next);
  try { localStorage.setItem(storageKey, language); } catch { /* Optional browser preference. */ }
  listeners.forEach(notify => notify());
}
function subscribe(notify: () => void) {
  listeners.add(notify);
  return () => { listeners.delete(notify); };
}
export function useLanguage() {
  const current = useSyncExternalStore(subscribe, getLanguage, () => "de" as Language);
  useEffect(() => { document.documentElement.lang = current; }, [current]);
  useEffect(() => {
    const changed = (event: StorageEvent) => {
      if (event.key !== storageKey && event.key !== null) return;
      language = storedLanguage();
      listeners.forEach(notify => notify());
    };
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }, []);
  return [current, setLanguage] as const;
}

/** Translate application-owned labels only; never document content or model output. */
export function t(key: TranslationKey, values: Record<string, string | number> = {}): string {
  const text = language === "en" ? english[key] : key;
  return text.replace(/\{(\w+)\}/g, (placeholder, name: string) =>
    Object.hasOwn(values, name) ? String(values[name]) : placeholder);
}

const messageKeys = (Object.keys(english) as TranslationKey[]).sort((a, b) => b.length - a.length);
/** Messages stay in their source language in state and are translated only for display. */
export function systemText(text: string | null | undefined): string {
  if (!text) return "";
  if (language === "de") return text;
  if (Object.hasOwn(english, text)) return t(text as TranslationKey);
  // This legacy summary contains arbitrary filenames. Translate only its fixed
  // envelope; individual error reasons are translated in the recent-import list.
  if (text.startsWith("Nicht übernommen: ")) {
    const suffix = " Weitere Dateien werden verarbeitet.";
    const hasSuffix = text.endsWith(suffix);
    const namesAndReasons = text.slice("Nicht übernommen: ".length, hasSuffix ? -suffix.length : undefined);
    return t("Nicht übernommen: {0}", { 0: namesAndReasons }) + (hasSuffix ? " " + t("Weitere Dateien werden verarbeitet.") : "");
  }
  const request = text.match(/^Die Anfrage ist fehlgeschlagen \((\d+)\)\.$/);
  if (request) return t("Die Anfrage ist fehlgeschlagen ({0}).", { 0: request[1] });
  const upload = text.match(/^Upload fehlgeschlagen \((\d+)\)\.$/);
  if (upload) return t("Upload fehlgeschlagen ({0}).", { 0: upload[1] });
  const ocr = text.match(/^(\d+) Seite\(n\) wurden per OCR erkannt; die Erkennung kann Fehler enthalten\.$/);
  if (ocr) return t("{0} Seite(n) wurden per OCR erkannt; die Erkennung kann Fehler enthalten.", { 0: ocr[1] });
  // Match whole known messages, longest first, so multi-sentence messages stay intact.
  // Never split unknown text: it can contain a filename or provider-specific detail.
  const prefix = messageKeys.find(key => text.startsWith(key) && /^\s/.test(text.slice(key.length)));
  if (prefix) {
    const tail = text.slice(prefix.length), whitespace = tail.match(/^\s+/)![0];
    return t(prefix) + whitespace + systemText(tail.slice(whitespace.length));
  }
  return text;
}
