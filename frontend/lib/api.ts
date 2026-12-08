/**
 * Typed client for the FastAPI backend. Every call goes to /api/... on this origin
 * (proxied to the backend), so the httpOnly session cookie is sent automatically.
 */

export type User = { id: string; email: string; name: string; guest: boolean };

export type Config = {
  providers: string[];
  default_provider: string | null;
  gemini_model: string;
  ollama_model: string;
  limits: { max_rows: number; query_timeout_s: number; max_steps: number; max_upload_mb: number };
  chats_page_size: number;
  questions_per_hour: number;
};

export type DatasetKind = "demo" | "upload" | "url";

export type Dataset = {
  id: string;
  label: string;
  kind: DatasetKind;
  created_at: number;
  chats: number;
  tables: number;
  rows: number;
  missing?: boolean;
};

export type TableInfo = { name: string; rows: number; columns: { name: string; type: string }[] };
export type DatasetDetail = Dataset & { table_list: TableInfo[]; suggestions: string[] };

export type Chat = {
  id: string;
  title: string;
  dataset_id: string;
  dataset_label: string;
  dataset_kind: DatasetKind;
  updated_at: number;
};

export type Step = {
  step: number;
  tool: string | null;
  ok: boolean;
  at: number;
  sql?: string;
  tables?: string[];
  row_count?: number | null;
  message?: string;
  reason?: string;
};

export type StopReason =
  | "answered" | "max_steps" | "too_many_errors" | "repeated_error" | "unsafe"
  | "token_budget" | "timeout" | "llm_error" | "empty_response" | "out_of_scope";

export type Result = {
  question: string;
  answer: string;
  stop_reason: StopReason;
  grounded: boolean;
  sql: string | null;
  steps: number;
  tokens: number;
  seconds: number;
  tables: string[];
  model: string | null;
  trace: Step[];
  self_corrected: number;
  result: { columns: string[]; rows: unknown[][]; truncated: boolean; estimated_scan_rows: number } | null;
  chart: { kind: "line" | "bar"; x: string; y: string[] } | null;
};

export type Message = { role: "user"; content: string } | { role: "assistant"; result: Result };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const json = init.body !== undefined && !(init.body instanceof FormData);
  const response = await fetch(`/api${path}`, {
    ...init,
    credentials: "same-origin",
    headers: { ...(json ? { "Content-Type": "application/json" } : {}), ...init.headers },
  });
  if (!response.ok) {
    let message = response.statusText;
    try {
      const detail = (await response.json()).detail;
      // FastAPI validation errors are a list of {msg}; everything else is a string.
      message = Array.isArray(detail) ? detail.map((d: { msg: string }) => d.msg).join("; ") : detail ?? message;
    } catch {
      /* not JSON */
    }
    throw new ApiError(response.status, message);
  }
  return response.json() as Promise<T>;
}

const body = (data: unknown) => JSON.stringify(data);

export const api = {
  me: () => request<User>("/auth/me"),
  login: (email: string, password: string) =>
    request<User & { moved_chats: number }>("/auth/login", { method: "POST", body: body({ email, password }) }),
  guest: () => request<User>("/auth/guest", { method: "POST" }),
  register: (email: string, password: string, name: string) =>
    request<User>("/auth/register", { method: "POST", body: body({ email, password, name }) }),
  logout: () => request<{ ok: boolean }>("/auth/logout", { method: "POST" }),
  config: () => request<Config>("/config"),

  datasets: () => request<Dataset[]>("/datasets"),
  dataset: (id: string) => request<DatasetDetail>(`/datasets/${id}`),
  preview: (id: string, table: string) =>
    request<{ columns: string[]; rows: unknown[][] }>(`/datasets/${id}/preview?table=${encodeURIComponent(table)}`),
  addDemo: () => request<Dataset>("/datasets/demo", { method: "POST" }),
  upload: (files: File[], name: string) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    form.append("name", name);
    return request<Dataset>("/datasets/upload", { method: "POST", body: form });
  },
  importUrl: (url: string, name: string) =>
    request<Dataset>("/datasets/url", { method: "POST", body: body({ url, name }) }),
  renameDataset: (id: string, name: string) =>
    request<Dataset>(`/datasets/${id}`, { method: "PATCH", body: body({ name }) }),
  deleteDataset: (id: string) => request<{ ok: boolean }>(`/datasets/${id}`, { method: "DELETE" }),

  chats: (offset = 0, limit = 20, search = "", datasetId?: string) => {
    const q = new URLSearchParams({ offset: String(offset), limit: String(limit), search });
    if (datasetId) q.set("dataset_id", datasetId);
    return request<{ items: Chat[]; has_more: boolean }>(`/chats?${q}`);
  },
  createChat: (datasetId: string) =>
    request<Chat>("/chats", { method: "POST", body: body({ dataset_id: datasetId }) }),
  chat: (id: string) => request<{ chat: Chat; messages: Message[] }>(`/chats/${id}`),
  renameChat: (id: string, title: string) =>
    request<{ ok: boolean }>(`/chats/${id}`, { method: "PATCH", body: body({ title }) }),
  deleteChat: (id: string) => request<{ ok: boolean }>(`/chats/${id}`, { method: "DELETE" }),
  reportUrl: (id: string) => `/api/chats/${id}/report`,
};

export type AskHandlers = {
  onRetrieval: (step: Step) => void;
  onStep: (step: Step) => void;
  onResult: (result: Result) => void;
  onError: (message: string) => void;
};

/** POST a question and read the Server-Sent Events stream: one event per agent-loop step. */
export async function ask(chatId: string, question: string, provider: string | null, on: AskHandlers) {
  let response: Response;
  try {
    response = await fetch(`/api/chats/${chatId}/ask`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: body({ question, provider }),
    });
  } catch {
    return on.onError("Network error: is the backend running?");
  }
  if (!response.ok || !response.body) {
    let message = `Request failed (${response.status})`;
    try {
      message = (await response.json()).detail ?? message;
    } catch {
      /* not JSON */
    }
    return on.onError(message);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end: number;
    while ((end = buffer.indexOf("\n\n")) >= 0) {   // one SSE event per blank-line-terminated block
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const event = /^event: (.*)$/m.exec(block)?.[1];
      const data = /^data: (.*)$/m.exec(block)?.[1];
      if (!event || data === undefined) continue;
      const payload = JSON.parse(data);
      if (event === "retrieval") on.onRetrieval(payload);
      else if (event === "step") on.onStep(payload);
      else if (event === "result") on.onResult(payload);
      else if (event === "error") on.onError(payload.message);
    }
  }
}

export function timeAgo(ts: number): string {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}
