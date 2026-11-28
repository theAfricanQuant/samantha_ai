import {
  ArrowRight,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  FileText,
  Globe,
  Hourglass,
  Loader2,
  Play,
  Plus,
  RotateCw,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type {
  BookItem,
  CefrLevel,
  DrillMode,
  DrillModeItem,
  LanguageItem,
  MaterialItem,
  SmartIngestResult,
} from "../types";

const MAX_UPLOAD_MB = 100;
const MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024;

interface Props {
  targetLanguage: LanguageItem;
  materials: MaterialItem[];
  books: BookItem[];
  jevAvailable?: boolean;
  jevProvider?: string;
  drillModes: DrillModeItem[];
  activeMaterialId: string;
  activeDrillMode: DrillMode;
  cefrLevel: CefrLevel;
  onSelectLevel: (level: CefrLevel) => Promise<void>;
  onSelectDrillMode: (mode: DrillMode) => Promise<void>;
  onSelectMaterial: (materialId: string) => Promise<void>;
  onAddText: (title: string, content: string, cefr?: CefrLevel, filterTargetOnly?: boolean) => Promise<MaterialItem>;
  onSmartIngestFile: (
    file: File,
    title?: string,
    cefr?: CefrLevel,
    filterTargetOnly?: boolean,
    pageRange?: string,
    onProgress?: (pct: number) => void,
  ) => Promise<SmartIngestResult>;
  onSmartIngestUrl: (
    url: string,
    title?: string,
    cefr?: CefrLevel,
    filterTargetOnly?: boolean,
  ) => Promise<SmartIngestResult>;
  onDeleteMaterial: (id: string) => Promise<void>;
  onActivateBookChapter: (
    bookId: string,
    chapterIndex: number,
    refresh?: boolean,
  ) => Promise<{ book: BookItem; material: MaterialItem; cached: boolean }>;
  onDeleteBook: (id: string) => Promise<void>;
  onStartDrill: () => void;
  onClose: () => void;
}

const LEVELS: CefrLevel[] = ["A1", "A2", "B1", "B2", "C1", "C2"];
type MainTab = "library" | "books" | "add";
type AddSubMode = "file" | "url" | "paste";

export function MaterialsDrawer({
  targetLanguage,
  materials,
  books,
  jevAvailable,
  jevProvider,
  drillModes,
  activeMaterialId,
  activeDrillMode,
  cefrLevel,
  onSelectLevel,
  onSelectDrillMode,
  onSelectMaterial,
  onAddText,
  onSmartIngestFile,
  onSmartIngestUrl,
  onDeleteMaterial,
  onActivateBookChapter,
  onDeleteBook,
  onStartDrill,
  onClose,
}: Props) {
  const [tab, setTab] = useState<MainTab>("library");
  const [addMode, setAddMode] = useState<AddSubMode>("file");
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [url, setUrl] = useState("");
  const [levelOverride, setLevelOverride] = useState<"" | CefrLevel>("");
  const [pageRange, setPageRange] = useState("");
  const [filterTargetOnly, setFilterTargetOnly] = useState(true);
  const [busy, setBusy] = useState(false);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [uploadingName, setUploadingName] = useState("");
  const [elapsedSec, setElapsedSec] = useState(0);
  const [activatingKey, setActivatingKey] = useState<string | null>(null);
  const [expandedBookId, setExpandedBookId] = useState<string>(() => books[0]?.id ?? "");
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!expandedBookId && books.length > 0) {
      setExpandedBookId(books[0].id);
    }
  }, [books, expandedBookId]);

  const anyBusy = busy || activatingKey !== null;

  useEffect(() => {
    if (!anyBusy) {
      setElapsedSec(0);
      return;
    }
    const started = Date.now();
    const id = window.setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - started) / 1000));
    }, 500);
    return () => window.clearInterval(id);
  }, [anyBusy]);

  const handlePasteSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || content.trim().length < 10) return;
    setBusy(true);
    setErr(null);
    setNotice(null);
    try {
      const item = await onAddText(title.trim(), content.trim(), levelOverride || undefined, filterTargetOnly);
      setTitle("");
      setContent("");
      setLevelOverride("");
      setNotice(item.filter_note || null);
      setTab("library");
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Could not save material.");
    } finally {
      setBusy(false);
    }
  };

  const handleUrlSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!url.trim()) return;
    setBusy(true);
    setErr(null);
    setNotice(null);
    try {
      const res = await onSmartIngestUrl(url.trim(), title.trim() || undefined, levelOverride || undefined, filterTargetOnly);
      setUrl("");
      setTitle("");
      setLevelOverride("");
      setNotice(res.note || null);
      if (res.kind === "book") {
        setExpandedBookId(res.book.id);
        setTab("books");
      } else {
        setTab("library");
      }
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Could not fetch URL.");
    } finally {
      setBusy(false);
    }
  };

  const handleFileChange = async (file: File | null) => {
    if (!file) return;
    if (file.size > MAX_UPLOAD_BYTES) {
      setErr(`File is ${(file.size / (1024 * 1024)).toFixed(1)} MB — maximum supported size is ${MAX_UPLOAD_MB} MB.`);
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    setBusy(true);
    setUploadPct(0);
    setUploadingName(`${file.name} (${(file.size / (1024 * 1024)).toFixed(1)} MB)`);
    setErr(null);
    setNotice(null);
    try {
      const res = await onSmartIngestFile(
        file,
        title.trim() || undefined,
        levelOverride || undefined,
        filterTargetOnly,
        pageRange.trim() || undefined,
        (pct) => setUploadPct(pct),
      );
      setTitle("");
      setLevelOverride("");
      setPageRange("");
      setNotice(res.note || null);
      if (res.kind === "book") {
        setExpandedBookId(res.book.id);
        setTab("books");
      } else {
        setTab("library");
      }
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Could not process uploaded file.");
    } finally {
      setBusy(false);
      setUploadPct(null);
      setUploadingName("");
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleStudyChapter = async (bookId: string, chapterIndex: number, refresh = false) => {
    const key = `${bookId}:${chapterIndex}`;
    setActivatingKey(key);
    setErr(null);
    setNotice(null);
    try {
      await onActivateBookChapter(bookId, chapterIndex, refresh);
      onClose();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Could not load chapter.");
    } finally {
      setActivatingKey(null);
    }
  };

  const handleSplitLongVideo = async (videoUrl: string) => {
    setBusy(true);
    setErr(null);
    setNotice(null);
    try {
      const res = await onSmartIngestUrl(videoUrl, undefined, undefined, true);
      setNotice(res.note || "Split video into clickable chapters!");
      if (res.kind === "book") {
        setExpandedBookId(res.book.id);
        setTab("books");
      }
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Could not split video into chapters.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="overlay-backdrop" onClick={onClose}>
      <div className="drawer" style={{ width: "min(600px, 100vw)" }} onClick={(e) => e.stopPropagation()}>
        <div className="drawer-head">
          <h2>Study Library &amp; {targetLanguage.name} Material</h2>
          <button className="close-x" onClick={onClose} aria-label="Close materials">
            <X size={18} />
          </button>
        </div>

        <div className="drawer-body">
          {/* Clean 3-Tab Navigation: Lessons · Books & Series · + Add */}
          <div className="tab-row" style={{ marginTop: 0, flexWrap: "wrap" }}>
            <button className={`tab-btn ${tab === "library" ? "active" : ""}`} onClick={() => setTab("library")}>
              Lessons ({materials.length})
            </button>
            <button className={`tab-btn ${tab === "books" ? "active" : ""}`} onClick={() => setTab("books")}>
              <BookOpen size={13} style={{ verticalAlign: -2, marginRight: 4 }} />
              Books &amp; Series ({books.length})
            </button>
            <button className={`tab-btn ${tab === "add" ? "active" : ""}`} onClick={() => setTab("add")}>
              <Plus size={13} style={{ verticalAlign: -2, marginRight: 3 }} />
              Add Material
            </button>
          </div>

          {err && (
            <div className="ledger-card" style={{ borderColor: "var(--crimson)", color: "var(--crimson)", fontSize: 13 }}>
              {err}
            </div>
          )}

          {notice && (
            <div
              className="ledger-card"
              style={{
                borderColor: "rgba(47, 111, 78, 0.35)",
                background: "rgba(47, 111, 78, 0.07)",
                color: "var(--sage)",
                fontSize: 13,
              }}
            >
              {notice}
            </div>
          )}

          {/* TAB 1: READY-TO-STUDY LESSONS */}
          {tab === "library" && (
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 12, flexWrap: "wrap" }}>
                <button
                  className={`paper-btn ${activeMaterialId === "" ? "primary" : ""}`}
                  onClick={() => void onSelectMaterial("")}
                >
                  No material (scenario only)
                </button>
                <div style={{ display: "flex", gap: 6 }}>
                  <button className="paper-btn" onClick={() => setTab("add")}>
                    <Plus size={13} /> Add new
                  </button>
                  <button
                    className="paper-btn primary"
                    onClick={() => {
                      onClose();
                      onStartDrill();
                    }}
                  >
                    <Play size={13} /> Start session
                  </button>
                </div>
              </div>

              {materials.map((m) => {
                const active = m.id === activeMaterialId;
                return (
                  <div
                    key={m.id}
                    className={`scenario-item ${active ? "selected" : ""}`}
                    onClick={() => void onSelectMaterial(m.id)}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                      <strong style={{ fontSize: 15, fontWeight: 500 }}>{m.title}</strong>
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span className="focus-badge">{m.cefr_level}</span>
                        <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-dim)" }}>
                          {m.sentences.length} cues · {m.source_type}
                        </span>
                        {/^https?:\/\//i.test(m.source_ref || "") && (
                          <a
                            href={m.source_ref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="close-x"
                            title="Open original source link"
                            onClick={(e) => e.stopPropagation()}
                            style={{ display: "inline-flex", alignItems: "center", justifyContent: "center" }}
                          >
                            <ExternalLink size={13} />
                          </a>
                        )}
                        <button
                          className="close-x"
                          title="Delete material"
                          onClick={(e) => {
                            e.stopPropagation();
                            void onDeleteMaterial(m.id);
                          }}
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </div>

                    {m.key_terms.length > 0 && (
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 5, marginTop: 8 }}>
                        {m.key_terms.slice(0, 6).map((t) => (
                          <span key={t} className="word-chip">
                            {t}
                          </span>
                        ))}
                      </div>
                    )}

                    <details style={{ marginTop: 8 }} onClick={(e) => e.stopPropagation()}>
                      <summary style={{ fontSize: 12.5, color: "var(--ink-dim)", cursor: "pointer" }}>
                        Preview extracted text ({m.word_count} words)
                      </summary>
                      <p style={{ margin: "8px 0 0", fontSize: 13, lineHeight: 1.5, color: "var(--ink)" }}>
                        {m.content.slice(0, 650)}
                        {m.content.length > 650 ? "…" : ""}
                      </p>
                    </details>
                  </div>
                );
              })}

              {/* Collapsible Level & Mode Setup (tucked cleanly below lessons) */}
              <details className="ledger-card" style={{ marginTop: 14 }}>
                <summary style={{ fontSize: 13, fontWeight: 500, cursor: "pointer", color: "var(--ink)" }}>
                  Session Setup (CEFR {cefrLevel} · Mode Override)
                </summary>
                <div style={{ marginTop: 12 }}>
                  <div className="field-group">
                    <label>CEFR level (auto-syncs from active lesson)</label>
                    <div className="chip-grid">
                      {LEVELS.map((lvl) => (
                        <button
                          key={lvl}
                          type="button"
                          className={`option-chip ${cefrLevel === lvl ? "selected" : ""}`}
                          onClick={() => void onSelectLevel(lvl)}
                        >
                          {lvl}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="field-group" style={{ marginBottom: 0 }}>
                    <label>Speaking mode</label>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                      {drillModes.map((dm) => {
                        const selected = dm.id === activeDrillMode;
                        return (
                          <button
                            key={dm.id}
                            type="button"
                            className={`scenario-item ${selected ? "selected" : ""}`}
                            style={{ marginBottom: 0, padding: "10px 12px" }}
                            onClick={() => void onSelectDrillMode(dm.id)}
                          >
                            <strong style={{ fontSize: 13, fontWeight: 500 }}>{dm.title}</strong>
                            <div style={{ fontSize: 11.5, color: "var(--coral)", marginTop: 1 }}>{dm.german_title}</div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </details>
            </div>
          )}

          {/* TAB 2: WHOLE-BOOK & YOUTUBE SERIES SHELF */}
          {tab === "books" && (
            <div className="books-shelf">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span style={{ fontSize: 12.5, color: "var(--ink-dim)" }}>
                  Pick any chapter to curate &amp; open in <strong>Teach</strong> (reopens instantly once curated).
                </span>
                <button
                  type="button"
                  className="paper-btn primary"
                  style={{ flexShrink: 0, fontSize: 12, padding: "6px 12px" }}
                  onClick={() => {
                    setAddMode("file");
                    setTab("add");
                  }}
                >
                  <Plus size={13} /> Add Book / Video
                </button>
              </div>

              {books.length === 0 ? (
                <div className="empty-state">
                  <BookOpen size={26} style={{ opacity: 0.45, marginBottom: 8 }} />
                  <div>
                    No multi-chapter books or YouTube series indexed yet.
                    <br />
                    Upload any textbook PDF (&gt;15 pages) or long YouTube link in <strong>+ Add Material</strong> and
                    Samantha AI will automatically index all chapters here!
                  </div>
                </div>
              ) : (
                books.map((bk) => {
                  const isOpen = expandedBookId === bk.id;
                  const isYoutubeSeries =
                    bk.filename.includes("youtu") || bk.chapters.some((c) => Boolean(c.video_url));
                  const nextChapter =
                    bk.chapters.find((c) => !c.material_id && !c.is_compilation) ??
                    bk.chapters.find((c) => !c.material_id) ??
                    bk.chapters[0];
                  const pctDone = bk.chapters.length > 0 ? Math.round((bk.studied_count / bk.chapters.length) * 100) : 0;
                  const unitPlural = isYoutubeSeries ? "episodes" : "chapters";
                  return (
                    <div key={bk.id} className="book-card">
                      <div
                        className="book-card-head"
                        onClick={() => setExpandedBookId(isOpen ? "" : bk.id)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setExpandedBookId(isOpen ? "" : bk.id);
                          }
                        }}
                      >
                        <div className="book-head-left">
                          {isOpen ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                          <BookOpen size={17} style={{ color: "var(--coral)", flexShrink: 0 }} />
                          <div style={{ minWidth: 0 }}>
                            <strong className="book-title">{bk.title}</strong>
                            <div className="book-meta">
                              {isYoutubeSeries
                                ? `${bk.chapters.length} ${unitPlural} · ${bk.studied_count} curated`
                                : `${bk.total_pages} pages · ${bk.studied_count} / ${bk.chapters.length} ${unitPlural} curated`}
                            </div>
                          </div>
                        </div>
                        <div className="book-head-right" onClick={(e) => e.stopPropagation()}>
                          {nextChapter && (
                            <button
                              type="button"
                              className="paper-btn primary"
                              style={{ padding: "5px 11px", fontSize: 12 }}
                              disabled={anyBusy}
                              onClick={() => void handleStudyChapter(bk.id, nextChapter.index)}
                              title={`Load ${nextChapter.title}`}
                            >
                              {activatingKey === `${bk.id}:${nextChapter.index}` ? (
                                <>
                                  <Loader2 size={12} className="spin" /> {elapsedSec}s
                                </>
                              ) : (
                                <>
                                  {bk.studied_count === 0
                                    ? isYoutubeSeries
                                      ? "Start Ep."
                                      : "Start Ch. 1"
                                    : "Next"}{" "}
                                  <ArrowRight size={12} />
                                </>
                              )}
                            </button>
                          )}
                          <button
                            type="button"
                            className="close-x"
                            title="Remove from shelf"
                            onClick={() => void onDeleteBook(bk.id)}
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </div>

                      <div className="book-progress-bar">
                        <div className="book-progress-fill" style={{ width: `${pctDone}%` }} />
                      </div>

                      {isOpen && (
                        <div className="book-chapters-list">
                          {bk.chapters.map((ch) => {
                            const rowKey = `${bk.id}:${ch.index}`;
                            const isActivating = activatingKey === rowKey;
                            const isActive = Boolean(ch.material_id && ch.material_id === activeMaterialId);
                            const isCurated = Boolean(ch.material_id);
                            const durMins = ch.duration_s ? Math.max(1, Math.round(ch.duration_s / 60)) : 0;
                            const pillLabel = ch.is_compilation
                              ? `${Math.round((ch.duration_s ?? 0) / 3600)}h compilation`
                              : isYoutubeSeries
                                ? durMins > 0
                                  ? `${durMins}m`
                                  : `Pt ${ch.index + 1}`
                                : `p. ${ch.start_page}–${ch.end_page}`;
                            return (
                              <div
                                key={ch.index}
                                className={`book-chapter-row ${isActive ? "is-active" : ""} ${isActivating ? "is-loading" : ""}`}
                              >
                                <div className="book-chapter-main">
                                  <div className="book-chapter-info">
                                    <div className="book-chapter-title-line">
                                      <strong>{ch.title}</strong>
                                      <span className="book-page-pill">{pillLabel}</span>
                                    </div>
                                    {ch.summary && <p className="book-chapter-summary">{ch.summary}</p>}
                                  </div>
                                  <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                                    {ch.video_url && (
                                      <a
                                        href={ch.video_url}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="close-x"
                                        title="Watch original episode on YouTube"
                                        onClick={(e) => e.stopPropagation()}
                                        style={{ display: "inline-flex", alignItems: "center", justifyContent: "center" }}
                                      >
                                        <ExternalLink size={13} />
                                      </a>
                                    )}
                                    {(ch.is_compilation || (ch.duration_s ?? 0) >= 3600) && ch.video_url && (
                                      <button
                                        type="button"
                                        className="book-ch-btn"
                                        disabled={anyBusy}
                                        title="Split this multi-hour video into all its individual YouTube chapters"
                                        onClick={() => void handleSplitLongVideo(ch.video_url!)}
                                      >
                                        {busy ? `Splitting… ${elapsedSec}s` : "Split chapters"}
                                      </button>
                                    )}
                                    {isCurated && !isActivating && (
                                      <button
                                        type="button"
                                        className="close-x"
                                        disabled={anyBusy}
                                        title="Re-curate this chapter deeper from the original source"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          void handleStudyChapter(bk.id, ch.index, true);
                                        }}
                                        style={{ display: "inline-flex", alignItems: "center", justifyContent: "center" }}
                                      >
                                        <RotateCw size={12} />
                                      </button>
                                    )}
                                    <button
                                      type="button"
                                      className={`book-ch-btn ${isActive ? "active" : isCurated ? "ready" : ""}`}
                                      disabled={anyBusy}
                                      onClick={() => void handleStudyChapter(bk.id, ch.index)}
                                    >
                                      {isActivating ? (
                                        <>
                                          <Hourglass size={12} className="hourglass-pulse" />
                                          <span>{isYoutubeSeries ? `Fetching… ${elapsedSec}s` : `Curating… ${elapsedSec}s`}</span>
                                        </>
                                      ) : isActive ? (
                                        <>
                                          <Check size={12} /> Active
                                        </>
                                      ) : isCurated ? (
                                        <>
                                          <Check size={12} /> Open
                                        </>
                                      ) : (
                                        <>
                                          Study <ArrowRight size={12} />
                                        </>
                                      )}
                                    </button>
                                  </div>
                                </div>
                                {isActivating && (
                                  <div className="upload-progress-track" style={{ marginTop: 8 }}>
                                    <div className="upload-progress-fill indeterminate" />
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          )}

          {/* TAB 3: UNIFIED SMART "+ ADD MATERIAL" (AUTO-ROUTES SINGLE LESSON VS MULTI-CHAPTER BOOK) */}
          {tab === "add" && (
            <div>
              {/* Source Mode Selector */}
              <div style={{ display: "flex", gap: 6, marginBottom: 12, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className={`paper-btn ${addMode === "file" ? "primary" : ""}`}
                  onClick={() => setAddMode("file")}
                  disabled={anyBusy}
                >
                  <Upload size={13} /> File or Book (PDF / DOCX / SRT)
                </button>
                <button
                  type="button"
                  className={`paper-btn ${addMode === "url" ? "primary" : ""}`}
                  onClick={() => setAddMode("url")}
                  disabled={anyBusy}
                >
                  <Globe size={13} /> Web or YouTube Link
                </button>
                <button
                  type="button"
                  className={`paper-btn ${addMode === "paste" ? "primary" : ""}`}
                  onClick={() => setAddMode("paste")}
                  disabled={anyBusy}
                >
                  <FileText size={13} /> Paste Text
                </button>
              </div>

              {/* AI Curator + Jev System-1 Banner */}
              <label
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                  padding: "9px 12px",
                  marginBottom: 12,
                  borderRadius: 12,
                  background: "rgba(47, 111, 78, 0.07)",
                  border: "1px solid rgba(47, 111, 78, 0.22)",
                  fontSize: 12.5,
                  color: "var(--ink)",
                  cursor: "pointer",
                }}
              >
                <input
                  type="checkbox"
                  checked={filterTargetOnly}
                  onChange={(e) => setFilterTargetOnly(e.target.checked)}
                  style={{ accentColor: "var(--coral)", width: 15, height: 15 }}
                />
                <Sparkles size={14} style={{ color: "var(--sage)", flexShrink: 0 }} />
                <span>
                  <strong>
                    {jevAvailable
                      ? `Smart Auto-Router · Jev System-1 (${jevProvider === "openrouter" ? "OpenRouter" : "TypeSafe"}) + Gemini:`
                      : "Smart Auto-Router · Gemini Curator:"}
                  </strong>{" "}
                  short files &amp; articles open straight in <em>Teach</em>; full textbooks (&gt;15 pages) &amp; long
                  YouTube videos auto-index into <em>Books &amp; Series</em> chapters.
                </span>
              </label>

              {addMode === "file" && (
                <div className="ledger-card">
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".pdf,.docx,.txt,.md,.srt,.vtt"
                    style={{ display: "none" }}
                    onChange={(e) => void handleFileChange(e.target.files?.[0] ?? null)}
                  />
                  <button
                    type="button"
                    className={`upload-dropzone ${busy ? "is-busy" : ""}`}
                    disabled={anyBusy}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    {busy ? (
                      <>
                        <div className="upload-busy-icon">
                          <Hourglass size={20} className="hourglass-pulse" />
                          <Loader2 size={20} className="spin" />
                        </div>
                        <strong>
                          {uploadPct !== null && uploadPct < 100
                            ? `Uploading file… ${uploadPct}%`
                            : `Analyzing & preparing your ${targetLanguage.name} material… (${elapsedSec}s)`}
                        </strong>
                        {uploadingName && <span className="upload-filename">{uploadingName}</span>}
                        <div className="upload-progress-track">
                          <div
                            className={`upload-progress-fill ${uploadPct === null || uploadPct >= 100 ? "indeterminate" : ""}`}
                            style={uploadPct !== null && uploadPct < 100 ? { width: `${uploadPct}%` } : undefined}
                          />
                        </div>
                        <span>
                          {uploadPct !== null && uploadPct < 100
                            ? "Sending file to local server…"
                            : "Auto-detecting chapters (for textbooks) or curating concepts & speak lines…"}
                        </span>
                      </>
                    ) : (
                      <>
                        <Upload size={22} style={{ color: "var(--coral)" }} />
                        <strong>{`Drop or choose ANY PDF, Book, DOCX, SRT, or TXT (up to ${MAX_UPLOAD_MB} MB)`}</strong>
                        <span>
                          Full textbooks auto-index every chapter into Books &amp; Series · Short PDFs, scanned pages
                          &amp; subtitles open immediately in Teach
                        </span>
                      </>
                    )}
                  </button>

                  <details style={{ marginTop: 12 }}>
                    <summary style={{ fontSize: 12.5, color: "var(--ink-dim)", cursor: "pointer" }}>
                      Optional overrides (custom title, CEFR level, or specific PDF page range)
                    </summary>
                    <div style={{ marginTop: 10 }}>
                      <div className="field-group">
                        <label>Custom title (optional)</label>
                        <input
                          className="field-input"
                          value={title}
                          onChange={(e) => setTitle(e.target.value)}
                          placeholder="Auto-detected from cover / TOC if blank"
                        />
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                        <div className="field-group" style={{ marginBottom: 0 }}>
                          <label>CEFR level (optional)</label>
                          <select
                            className="field-select"
                            value={levelOverride}
                            onChange={(e) => setLevelOverride(e.target.value as "" | CefrLevel)}
                          >
                            <option value="">Auto-detect</option>
                            {LEVELS.map((l) => (
                              <option key={l} value={l}>
                                {l}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="field-group" style={{ marginBottom: 0 }}>
                          <label>PDF page range (single lesson)</label>
                          <input
                            className="field-input"
                            value={pageRange}
                            onChange={(e) => setPageRange(e.target.value)}
                            placeholder="e.g., 1-5 or 20-35"
                          />
                        </div>
                      </div>
                    </div>
                  </details>
                </div>
              )}

              {addMode === "url" && (
                <form onSubmit={handleUrlSubmit} className="ledger-card">
                  <div className="field-group">
                    <label>{targetLanguage.name} YouTube video, YouTube playlist, or webpage URL</label>
                    <input
                      className="field-input"
                      type="url"
                      value={url}
                      onChange={(e) => setUrl(e.target.value)}
                      placeholder="https://youtube.com/playlist?list=... · watch?v=... · or any article URL"
                      required
                    />
                  </div>
                  <div className="field-group">
                    <label>Custom title (optional)</label>
                    <input
                      className="field-input"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      placeholder="Auto-filled from video or page title"
                    />
                  </div>
                  <button type="submit" className="paper-btn primary" disabled={anyBusy}>
                    {busy ? (
                      <>
                        <Loader2 size={14} className="spin" /> Fetching &amp; analyzing… ({elapsedSec}s)
                      </>
                    ) : (
                      "Fetch & prepare material"
                    )}
                  </button>
                  {busy && (
                    <div className="upload-progress-track" style={{ marginTop: 10 }}>
                      <div className="upload-progress-fill indeterminate" />
                    </div>
                  )}
                </form>
              )}

              {addMode === "paste" && (
                <form onSubmit={handlePasteSubmit} className="ledger-card">
                  <div className="field-group">
                    <label>Title</label>
                    <input
                      className="field-input"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      placeholder="e.g., Goethe B2 Kapitel 3 — Wohnen in der Stadt"
                      required
                    />
                  </div>
                  <div className="field-group">
                    <label>CEFR level (optional)</label>
                    <select
                      className="field-select"
                      value={levelOverride}
                      onChange={(e) => setLevelOverride(e.target.value as "" | CefrLevel)}
                    >
                      <option value="">Auto-detect from {targetLanguage.name} text</option>
                      {LEVELS.map((l) => (
                        <option key={l} value={l}>
                          {l}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field-group">
                    <label>{targetLanguage.name} text (dialogue, article, transcript, or notes)</label>
                    <textarea
                      className="field-textarea"
                      style={{ minHeight: 160 }}
                      value={content}
                      onChange={(e) => setContent(e.target.value)}
                      placeholder={`Paste any ${targetLanguage.name} text here…`}
                      required
                    />
                  </div>
                  <button type="submit" className="paper-btn primary" disabled={anyBusy}>
                    {busy ? (
                      <>
                        <Loader2 size={14} className="spin" /> Curating your {targetLanguage.name} lesson… ({elapsedSec}s)
                      </>
                    ) : (
                      "Curate & open in Teach"
                    )}
                  </button>
                  {busy && (
                    <div className="upload-progress-track" style={{ marginTop: 10 }}>
                      <div className="upload-progress-fill indeterminate" />
                    </div>
                  )}
                </form>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
