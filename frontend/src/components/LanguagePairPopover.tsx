import { ArrowLeftRight, Check, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { CefrLevel, LanguageItem } from "../types";

const LEVELS: CefrLevel[] = ["A1", "A2", "B1", "B2", "C1", "C2"];

interface Props {
  languages: LanguageItem[];
  baseCode: string;
  targetCode: string;
  cefrLevel: CefrLevel;
  connected: boolean;
  onApply: (baseCode: string, targetCode: string, cefrLevel: CefrLevel) => Promise<void>;
  onClose: () => void;
}

export function LanguagePairPopover({
  languages,
  baseCode,
  targetCode,
  cefrLevel,
  connected,
  onApply,
  onClose,
}: Props) {
  const [base, setBase] = useState(baseCode);
  const [target, setTarget] = useState(targetCode);
  const [level, setLevel] = useState<CefrLevel>(cefrLevel);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setBase(baseCode);
    setTarget(targetCode);
    setLevel(cefrLevel);
  }, [baseCode, targetCode, cefrLevel]);

  const sameLanguage = base === target;
  const changed = base !== baseCode || target !== targetCode || level !== cefrLevel;

  const handleSwap = () => {
    setBase(target);
    setTarget(base);
  };

  const handleSave = async () => {
    if (sameLanguage) return;
    setSaving(true);
    try {
      await onApply(base, target, level);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="lang-popover-backdrop" onClick={onClose}>
      <div className="lang-popover" role="dialog" aria-label="Choose language pair" onClick={(e) => e.stopPropagation()}>
        <div className="lang-popover-head">
          <span>Language Pair</span>
          <button type="button" className="close-x" onClick={onClose} aria-label="Close language switcher">
            <X size={15} />
          </button>
        </div>

        <div className="lang-pair-grid">
          <div className="field-group" style={{ marginBottom: 0 }}>
            <label>Base (I speak)</label>
            <select
              className="field-select"
              value={base}
              onChange={(e) => setBase(e.target.value)}
            >
              {languages.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.name} ({l.native})
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            className="swap-lang-btn"
            onClick={handleSwap}
            title="Swap Base and Target languages"
            aria-label="Swap Base and Target languages"
          >
            <ArrowLeftRight size={15} />
          </button>

          <div className="field-group" style={{ marginBottom: 0 }}>
            <label>Target (Learning)</label>
            <select
              className="field-select"
              value={target}
              onChange={(e) => setTarget(e.target.value)}
            >
              {languages.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.name} ({l.native})
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="field-group" style={{ marginTop: 14, marginBottom: 8 }}>
          <label>My speaking level (CEFR)</label>
          <div className="ws-level-pills" role="group" aria-label="CEFR level">
            {LEVELS.map((lvl) => (
              <button
                key={lvl}
                type="button"
                className={`ws-mini-pill ${level === lvl ? "active" : ""}`}
                onClick={() => setLevel(lvl)}
              >
                {lvl}
              </button>
            ))}
          </div>
        </div>

        <p className="lang-popover-hint">
          Translations &amp; explanations use your <strong>Base</strong> language (e.g., pick{" "}
          <strong>German → French</strong> to learn French through German).
        </p>

        {sameLanguage && (
          <p className="lang-popover-warn">Pick two different languages for Base and Target.</p>
        )}

        <div className="lang-popover-actions">
          <button type="button" className="paper-btn" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button
            type="button"
            className="paper-btn primary"
            disabled={sameLanguage || saving}
            onClick={() => void handleSave()}
          >
            <Check size={14} />
            {saving
              ? "Switching..."
              : changed && connected
                ? "Apply & Reconnect"
                : changed
                  ? "Apply Pair"
                  : "Done"}
          </button>
        </div>
      </div>
    </div>
  );
}
