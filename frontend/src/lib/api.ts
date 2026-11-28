import type {
  BookItem,
  Catalog,
  CefrLevel,
  CorrectionItem,
  DictionaryEntry,
  Health,
  MaterialItem,
  MemoryItem,
  Profile,
  ReviewRating,
  Scenario,
  SessionRecord,
  SmartIngestResult,
  VocabItem,
} from "../types";

async function parseError(res: Response): Promise<string> {
  const raw = await res.text().catch(() => res.statusText);
  try {
    const parsed = JSON.parse(raw) as { detail?: unknown };
    if (typeof parsed.detail === "string" && parsed.detail.trim()) {
      return parsed.detail.trim();
    }
  } catch {
    // plain text error
  }
  return raw || res.statusText || `HTTP ${res.status}`;
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    throw new Error(await parseError(res));
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => req<Health>("/api/health"),
  catalog: () => req<Catalog>("/api/catalog"),

  getProfile: () => req<Profile>("/api/profile"),
  patchProfile: (patch: Partial<Profile>) =>
    req<Profile>("/api/profile", { method: "PATCH", body: JSON.stringify(patch) }),

  listScenarios: () => req<Scenario[]>("/api/scenarios"),
  createScenario: (body: {
    title: string;
    subtitle?: string;
    role: string;
    setting: string;
    goal?: string;
    level_hint?: string;
  }) => req<Scenario>("/api/scenarios", { method: "POST", body: JSON.stringify(body) }),
  deleteScenario: (id: string) => req<{ deleted: boolean }>(`/api/scenarios/${id}`, { method: "DELETE" }),

  listVocab: (language?: string, dueOnly = false) => {
    const params = new URLSearchParams();
    if (language) params.set("language", language);
    if (dueOnly) params.set("due_only", "true");
    const q = params.toString();
    return req<VocabItem[]>(`/api/vocab${q ? `?${q}` : ""}`);
  },
  addVocab: (body: {
    language?: string;
    term: string;
    reading?: string;
    translation: string;
    definition?: string;
    lemma?: string;
    part_of_speech?: string;
    example?: string;
    context_translation?: string;
    tags?: string[];
  }) => req<VocabItem>("/api/vocab", { method: "POST", body: JSON.stringify(body) }),
  reviewVocab: (id: string, rating: ReviewRating) =>
    req<VocabItem>(`/api/vocab/${id}/review`, { method: "POST", body: JSON.stringify({ rating }) }),
  deleteVocab: (id: string) => req<{ deleted: boolean }>(`/api/vocab/${id}`, { method: "DELETE" }),

  listCorrections: (language?: string) =>
    req<CorrectionItem[]>(`/api/corrections${language ? `?language=${encodeURIComponent(language)}` : ""}`),
  deleteCorrection: (id: string) =>
    req<{ deleted: boolean }>(`/api/corrections/${id}`, { method: "DELETE" }),

  listMemories: () => req<MemoryItem[]>("/api/memories"),
  addMemory: (fact: string, category = "preference") =>
    req<MemoryItem>("/api/memories", { method: "POST", body: JSON.stringify({ fact, category }) }),
  deleteMemory: (id: string) => req<{ deleted: boolean }>(`/api/memories/${id}`, { method: "DELETE" }),

  listSessions: () => req<SessionRecord[]>("/api/sessions"),

  listMaterials: (language?: string) =>
    req<MaterialItem[]>(`/api/materials${language ? `?language=${encodeURIComponent(language)}` : ""}`),
  addMaterialText: (body: {
    title: string;
    content: string;
    language?: string;
    cefr_level?: CefrLevel;
    filter_target_only?: boolean;
  }) => req<MaterialItem>("/api/materials/text", { method: "POST", body: JSON.stringify(body) }),
  addMaterialUrl: (body: {
    url: string;
    title?: string;
    language?: string;
    cefr_level?: CefrLevel;
    filter_target_only?: boolean;
  }) => req<MaterialItem>("/api/materials/url", { method: "POST", body: JSON.stringify(body) }),
  uploadMaterialFile: (
    file: File,
    opts?: {
      title?: string;
      language?: string;
      cefr_level?: string;
      page_range?: string;
      filter_target_only?: boolean;
      onProgress?: (pct: number) => void;
    },
  ): Promise<MaterialItem> => {
    const fd = new FormData();
    fd.append("file", file);
    if (opts?.title) fd.append("title", opts.title);
    if (opts?.language) fd.append("language", opts.language);
    if (opts?.cefr_level) fd.append("cefr_level", opts.cefr_level);
    if (opts?.page_range) fd.append("page_range", opts.page_range);
    if (opts?.filter_target_only !== undefined) {
      fd.append("filter_target_only", String(opts.filter_target_only));
    }
    return new Promise<MaterialItem>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/materials/upload");
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && opts?.onProgress) {
          opts.onProgress(Math.min(100, Math.round((ev.loaded / ev.total) * 100)));
        }
      };
      xhr.onload = () => {
        const raw = xhr.responseText || xhr.statusText;
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(raw) as MaterialItem);
          } catch {
            reject(new Error("Invalid response from server."));
          }
          return;
        }
        try {
          const parsed = JSON.parse(raw) as { detail?: unknown };
          if (typeof parsed.detail === "string" && parsed.detail.trim()) {
            reject(new Error(parsed.detail.trim()));
            return;
          }
        } catch {
          /* plain text */
        }
        reject(new Error(raw || `HTTP ${xhr.status}`));
      };
      xhr.onerror = () => reject(new Error("Network error while uploading file."));
      xhr.send(fd);
    });
  },
  deleteMaterial: (id: string) => req<{ deleted: boolean }>(`/api/materials/${id}`, { method: "DELETE" }),

  listBooks: (language?: string) =>
    req<BookItem[]>(`/api/books${language ? `?language=${encodeURIComponent(language)}` : ""}`),
  uploadBook: (
    file: File,
    opts?: {
      title?: string;
      language?: string;
      onProgress?: (pct: number) => void;
    },
  ): Promise<BookItem> => {
    const fd = new FormData();
    fd.append("file", file);
    if (opts?.title) fd.append("title", opts.title);
    if (opts?.language) fd.append("language", opts.language);
    return new Promise<BookItem>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/books/upload");
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && opts?.onProgress) {
          opts.onProgress(Math.min(100, Math.round((ev.loaded / ev.total) * 100)));
        }
      };
      xhr.onload = () => {
        const raw = xhr.responseText || xhr.statusText;
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(raw) as BookItem);
          } catch {
            reject(new Error("Invalid response from server."));
          }
          return;
        }
        try {
          const parsed = JSON.parse(raw) as { detail?: unknown };
          if (typeof parsed.detail === "string" && parsed.detail.trim()) {
            reject(new Error(parsed.detail.trim()));
            return;
          }
        } catch {
          /* plain text */
        }
        reject(new Error(raw || `HTTP ${xhr.status}`));
      };
      xhr.onerror = () => reject(new Error("Network error while uploading book."));
      xhr.send(fd);
    });
  },
  activateBookChapter: (bookId: string, chapterIndex: number, refresh?: boolean) =>
    req<{ book: BookItem; material: MaterialItem; cached: boolean }>(
      `/api/books/${bookId}/chapters/${chapterIndex}/activate${refresh ? "?refresh=1" : ""}`,
      { method: "POST" },
    ),
  addBookYoutube: (body: { url: string; title?: string; language?: string }) =>
    req<BookItem>("/api/books/youtube", { method: "POST", body: JSON.stringify(body) }),
  deleteBook: (id: string) => req<{ deleted: boolean }>(`/api/books/${id}`, { method: "DELETE" }),

  smartIngestFile: (
    file: File,
    opts?: {
      title?: string;
      language?: string;
      cefr_level?: string;
      page_range?: string;
      filter_target_only?: boolean;
      onProgress?: (pct: number) => void;
    },
  ): Promise<SmartIngestResult> => {
    const fd = new FormData();
    fd.append("file", file);
    if (opts?.title) fd.append("title", opts.title);
    if (opts?.language) fd.append("language", opts.language);
    if (opts?.cefr_level) fd.append("cefr_level", opts.cefr_level);
    if (opts?.page_range) fd.append("page_range", opts.page_range);
    if (opts?.filter_target_only !== undefined) {
      fd.append("filter_target_only", String(opts.filter_target_only));
    }
    return new Promise<SmartIngestResult>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/ingest/file");
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && opts?.onProgress) {
          opts.onProgress(Math.min(100, Math.round((ev.loaded / ev.total) * 100)));
        }
      };
      xhr.onload = () => {
        const raw = xhr.responseText || xhr.statusText;
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(raw) as SmartIngestResult);
          } catch {
            reject(new Error("Invalid response from server."));
          }
          return;
        }
        try {
          const parsed = JSON.parse(raw) as { detail?: unknown };
          if (typeof parsed.detail === "string" && parsed.detail.trim()) {
            reject(new Error(parsed.detail.trim()));
            return;
          }
        } catch {
          /* plain text */
        }
        reject(new Error(raw || `HTTP ${xhr.status}`));
      };
      xhr.onerror = () => reject(new Error("Network error while uploading file."));
      xhr.send(fd);
    });
  },
  smartIngestUrl: (body: {
    url: string;
    title?: string;
    language?: string;
    cefr_level?: CefrLevel;
    filter_target_only?: boolean;
  }) => req<SmartIngestResult>("/api/ingest/url", { method: "POST", body: JSON.stringify(body) }),

  translate: (text: string, targetLanguage = "English") =>
    req<{ translation: string }>("/api/translate", {
      method: "POST",
      body: JSON.stringify({ text, target_language: targetLanguage }),
    }),

  dictionaryLookup: (body: {
    word: string;
    context: string;
    target_language: string;
    base_language: string;
  }) =>
    req<DictionaryEntry>("/api/dictionary", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};
