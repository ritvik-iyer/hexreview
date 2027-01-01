import React, { useEffect, useRef } from "react";

interface ShortcutsDialogProps {
  onClose: () => void;
}

const SHORTCUTS: Array<[string[], string]> = [
  [["←", "→"], "Previous / next turn"],
  [["Shift", "←/→"], "Previous / next turn you played"],
  [["P", "N"], "Previous / next key moment"],
  [["Home", "End"], "First / final turn"],
  [["Space"], "Play / pause replay"],
  [["1", "2", "3", "4"], "Turn Review · Social · Coach · Luck"],
  [["C"], "Ask the coach (focus the composer)"],
  [["/"], "Search the match library"],
  [["I"], "Toggle board V# / E# / H# IDs"],
  [["Esc"], "Clear pins and previews, close dialogs"],
  [["?"], "Show this list"],
];

export const ShortcutsDialog: React.FC<ShortcutsDialogProps> = ({ onClose }) => {
  const closeRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    closeRef.current?.focus();
  }, []);

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="shortcuts-title"
      onClick={onClose}
    >
      <div className="modal-card shortcuts-card" onClick={(e) => e.stopPropagation()}>
        <div className="shortcuts-head">
          <h2 id="shortcuts-title" className="shortcuts-title">Keyboard shortcuts</h2>
          <button ref={closeRef} type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            Close
          </button>
        </div>
        <dl className="shortcuts-list">
          {SHORTCUTS.map(([keys, desc]) => (
            <div key={desc} className="shortcut-row">
              <dt>
                {keys.map((k) => (
                  <kbd key={k} className="kbd">{k}</kbd>
                ))}
              </dt>
              <dd>{desc}</dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  );
};
