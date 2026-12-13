import { t } from "./i18n";
import React, { useEffect, useRef } from "react";

import { Layers3, LoaderCircle, X } from "lucide-react";
import { version as appVersion } from "../package.json";
import { api } from "./api";


export function Brand() {
  return (
    <a className="brand" href="/" aria-label={t("Raypage – Startseite")} title="Raypage. Out of mind, within reach."
      onClick={event => {
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        window.dispatchEvent(new Event("raypage-home"));
      }}>
      <div className="brand-icon">
        <Layers3 size={23} />
      </div>
      <div className="brand-copy">
        <span className="brand-name">Raypage</span>
        <span className="brand-tagline">Out of mind, within reach.</span>
      </div>
    </a>
  );
}
export function Spinner() {
  return <LoaderCircle size={18} className="spin" />;
}
export function ReleaseLinks({ showVersion = true }: { showVersion?: boolean }) {
  return <span className="release-links">
    {showVersion && <span>v{appVersion}</span>}
    <a href="/api/license" target="_blank" rel="noreferrer">AGPL-3.0</a>
    <a href="https://github.com/raydraft/raypage" target="_blank" rel="noopener noreferrer">{t("Quellcode")}</a>
  </span>;
}
export function Modal({
  title,
  subtitle,
  onClose,
  children,
  wide = false,
}: {
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: React.ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      className={"modal " + (wide ? "wide" : "")}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-header">
        <div>
          <h2>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        <button
          className="icon-button"
          onClick={onClose}
          aria-label={t("Schließen")}
        >
          <X size={20} />
        </button>
      </div>
      {children}
    </dialog>
  );
}

