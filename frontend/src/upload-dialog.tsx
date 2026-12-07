import React, { useRef, useState } from "react";

import { File, History, LockKeyhole, Printer, Upload, ExternalLink } from "lucide-react";

import { api } from "./api";

import { UploadOptions } from "./upload-jobs";

import { Version, Doc } from "./models";
import { Modal } from "./ui";

export function UploadDialog({
  docs,
  initialDocument,
  onClose,
  onStart,
}: {
  docs: Doc[];
  initialDocument?: string;
  onClose: () => void;
  onStart: (files: File[], options: UploadOptions) => void;
}) {
  const [files, setFiles] = useState<File[]>([]),
    [title, setTitle] = useState(""),
    [documentId, setDocumentId] = useState(initialDocument || ""),
    [note, setNote] = useState(""),
    [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const choose = (list: FileList | null) => {
    if (list) {
      setFiles(documentId ? Array.from(list).slice(0, 1) : Array.from(list));
      setError("");
    }
  };
  const upload = (e: React.FormEvent) => {
    e.preventDefault();
    if (!files.length) return;
    if (files.some(file => !file.size || file.size > 25 * 1024 * 1024)) {
      setError("Bitte wähle Dateien mit Inhalt und maximal 25 MB je Datei.");
      return;
    }
    onStart(files, { title, documentId, note });
  };
  return (
    <Modal
      title="Dokumente hinzufügen"
      subtitle="Ein neuer Platz für deine Unterlagen."
      onClose={onClose}
    >
      <form onSubmit={upload}>
        <div className="scan-preparation">
          <a href="/api/scan/separator" target="_blank" rel="noopener noreferrer">
            <Printer size={18} />
            Trennblatt öffnen & drucken
            <ExternalLink size={14} />
          </a>
          <p>
            A4-PDF im neuen Tab öffnen und einseitig drucken. Für gemischte
            Unterlagen beide Seiten scannen; leere Rückseiten bleiben vorerst erhalten.
          </p>
          <small>
            Erkannte Trennblätter führen direkt zur vorgeschlagenen Aufteilung.
            Einzelne Dokumente gehen direkt zur KI-Klassifizierung. Über „Eingang“ kannst du später fortsetzen.
          </small>
        </div>
        <div
          className="dropzone"
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") input.current?.click();
          }}
          onClick={() => input.current?.click()}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            choose(e.dataTransfer.files);
          }}
        >
          <div className="upload-symbol">
            <Upload size={27} />
          </div>
          <strong>
            {files.length
              ? `${files.length} Datei${files.length === 1 ? "" : "en"} ausgewählt`
              : "Dateien hier ablegen"}
          </strong>
          <span>oder vom Rechner auswählen</span>
          <small>
            PDF, JPG oder PNG · max. 25 MB je Datei · max. 100 Seiten
          </small>
          <input
            ref={input}
            hidden
            type="file"
            accept=".pdf,.png,.jpg,.jpeg"
            multiple={!documentId}
            onChange={(e) => choose(e.target.files)}
          />
        </div>
        {files.length > 0 && (
          <div className="selected-files">
            {files.map((f, i) => (
              <div key={i}>
                <File size={15} />
                <span>{f.name}</span>
                <small>{(f.size / 1024 / 1024).toFixed(1)} MB</small>
              </div>
            ))}
          </div>
        )}
        <label>
          Ablage
          <select
            value={documentId}
            onChange={(e) => {
              setDocumentId(e.target.value);
              if (e.target.value) setFiles(files.slice(0, 1));
            }}
          >
            <option value="">Als neue Dokumente speichern</option>
            {docs.map((d) => (
              <option key={d.id} value={d.id}>
                Neue Version: {d.title}
              </option>
            ))}
          </select>
        </label>
        {!documentId && files.length === 1 && (
          <label>
            Dokumenttitel <span className="optional">optional</span>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Zum Beispiel: Stromabrechnung 2025"
              />
          </label>
        )}
        {documentId && (
          <>
            <div className="info-box">
              <History size={17} />
              <span>
                Das bisherige Original bleibt erhalten. Diese Datei wird als
                nächste Version gespeichert.
              </span>
            </div>
            <label>
              Was hat sich geändert? <span className="optional">optional</span>
              <input
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Zum Beispiel: Korrigierter Zählerstand"
                  />
            </label>
          </>
        )}
        {error && (
          <div className="error-box" role="alert">
            {error}
          </div>
        )}
        <div className="modal-actions">
          <button
            type="button"
            className="secondary"
            onClick={onClose}
          >
            Abbrechen
          </button>
            <button className="primary" disabled={!files.length}>
              <Upload size={17} />Hochladen
            </button>
        </div>
        <p className="privacy-hint">
          <LockKeyhole size={13} /> Originale bleiben lokal. Dokumenttexte
          werden für den Suchindex an den eingerichteten Embedding-Dienst gesendet.
        </p>
      </form>
    </Modal>
  );
}

