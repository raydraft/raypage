import { t, locale } from "./i18n";
export type Version = {
  id: string;
  number: number;
  filename: string;
  page_count: number;
  created_at: string;
  note: string;
  index_status: string;
};
export type Doc = {
  id: string;
  title: string;
  created_at: string;
  version_count: number;
  latest_version: Version;
  deleted_at?: string | null;
  purge_pending?: boolean;
  sender?: string;
  designation?: string;
  document_date?: string;
  capture_pending?: boolean;
  capture_required?: boolean;
};
export type Citation = {
  id: number;
  document_id: string;
  version_id: string;
  title: string;
  version: number;
  page: number;
  quote: string;
  boxes: number[][];
  is_latest: boolean;
  source_status?: "active" | "trashed" | "deleted" | "processing";
};
export type DocumentAction = "trash" | "restore" | "permanent";
export const unavailable = (citation: Citation) => !!citation.source_status && citation.source_status !== "active";
export const sourceStatusLabel = (citation: Citation) => citation.source_status === "trashed"
  ? t("Dokument im Papierkorb") : citation.source_status === "processing" ? t("Dokument in Erfassung") : t("Dokument gelöscht");
/** Result of checking one answer paragraph against its sources. */
export type Check = { status: "confirmed" | "unconfirmed" | "incorrect"; reason: string };
/** One check per paragraph. Answers stored before this check have none. */
export const paragraphChecks = (message: { content: string; checks?: Check[] }) =>
  message.checks?.length === message.content.split("\n\n").length ? message.checks : [];
export type Message = {
  id: string;
  role: string;
  content: string;
  citations: Citation[];
  checks?: Check[];
  created_at?: string;
};
export type Conversation = { id: string; title: string; created_at: string };
export type Selection = {
  documentId: string;
  versionId: string;
  page: number;
  citation?: Citation;
};
export type Page = {
  page: number;
  width: number;
  height: number;
  image_url: string;
  blocks: { text: string; boxes: number[][] }[];
};
export type Health = { token_configured: boolean; configured: boolean; provider: string; chat_model: string; embedding_model: string };

export const dateLabel = (value: string) =>
  new Date(value).toLocaleDateString(locale(), {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });


export type ChatUsage = { input_tokens: number | null; output_tokens: number | null; total_tokens: number | null };
