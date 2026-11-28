import { Plus, Trash2, X } from "lucide-react";
import { useState } from "react";
import type { Scenario } from "../types";

interface Props {
  scenarios: Scenario[];
  activeScenarioId: string;
  onSelect: (scenarioId: string) => void;
  onCreate: (body: { title: string; subtitle: string; role: string; setting: string; goal: string }) => Promise<void>;
  onDelete: (scenarioId: string) => Promise<void>;
  onClose: () => void;
}

export function ScenariosDrawer({
  scenarios,
  activeScenarioId,
  onSelect,
  onCreate,
  onDelete,
  onClose,
}: Props) {
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState("");
  const [subtitle, setSubtitle] = useState("");
  const [role, setRole] = useState("");
  const [setting, setSetting] = useState("");
  const [goal, setGoal] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || !role.trim() || !setting.trim()) return;
    setSubmitting(true);
    try {
      await onCreate({ title: title.trim(), subtitle: subtitle.trim(), role: role.trim(), setting: setting.trim(), goal: goal.trim() });
      setTitle("");
      setSubtitle("");
      setRole("");
      setSetting("");
      setGoal("");
      setCreating(false);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="overlay-backdrop" onClick={onClose}>
      <div className="drawer" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-head">
          <h2>Scenarios</h2>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <button className="paper-btn" onClick={() => setCreating((v) => !v)}>
              <Plus size={14} /> {creating ? "Cancel" : "New scenario"}
            </button>
            <button className="close-x" onClick={onClose} aria-label="Close scenarios">
              <X size={18} />
            </button>
          </div>
        </div>

        <div className="drawer-body">
          {creating && (
            <form onSubmit={handleSubmit} className="ledger-card" style={{ marginBottom: 18 }}>
              <div className="field-group">
                <label>Title</label>
                <input
                  className="field-input"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="e.g., Calling my Berlin landlord"
                  required
                />
              </div>
              <div className="field-group">
                <label>Samantha AI&apos;s role</label>
                <input
                  className="field-input"
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                  placeholder="e.g., Polite but busy property manager"
                  required
                />
              </div>
              <div className="field-group">
                <label>Setting</label>
                <textarea
                  className="field-textarea"
                  value={setting}
                  onChange={(e) => setSetting(e.target.value)}
                  placeholder="e.g., A phone call to report a radiator issue and book a repair slot."
                  required
                />
              </div>
              <div className="field-group">
                <label>Practice goal (optional)</label>
                <input
                  className="field-input"
                  value={goal}
                  onChange={(e) => setGoal(e.target.value)}
                  placeholder="e.g., Polite phone openings, scheduling times"
                />
              </div>
              <div className="field-group">
                <label>Short subtitle (optional)</label>
                <input
                  className="field-input"
                  value={subtitle}
                  onChange={(e) => setSubtitle(e.target.value)}
                  placeholder="One-line summary"
                />
              </div>
              <button type="submit" className="paper-btn primary" disabled={submitting}>
                {submitting ? "Saving..." : "Create scenario"}
              </button>
            </form>
          )}

          {scenarios.map((sc) => {
            const selected = sc.id === activeScenarioId;
            return (
              <div
                key={sc.id}
                className={`scenario-item ${selected ? "selected" : ""}`}
                role="button"
                tabIndex={0}
                onClick={() => {
                  onSelect(sc.id);
                  onClose();
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    onSelect(sc.id);
                    onClose();
                  }
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                  <strong style={{ fontSize: 16, fontWeight: 500 }}>{sc.title}</strong>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <span
                      style={{
                        fontFamily: "var(--font-mono)",
                        fontSize: 11,
                        color: "var(--ink-dim)",
                        textTransform: "uppercase",
                      }}
                    >
                      {sc.level_hint}
                    </span>
                    {!sc.is_builtin && (
                      <button
                        className="close-x"
                        title="Delete custom scenario"
                        onClick={(e) => {
                          e.stopPropagation();
                          void onDelete(sc.id);
                        }}
                      >
                        <Trash2 size={14} />
                      </button>
                    )}
                  </div>
                </div>
                {sc.subtitle && (
                  <p style={{ margin: "6px 0 0", fontSize: 13.5, color: "var(--ink-dim)", lineHeight: 1.45 }}>
                    {sc.subtitle}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
