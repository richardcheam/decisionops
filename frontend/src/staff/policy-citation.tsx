import { useId, useState } from "react";
import { Dialog } from "./dialog";

export type PolicyCitation = {
  document: string;
  section: string;
  title: string;
  text: string;
  href: string;
};

export function PolicyCitationLink({ citation, showInDialog = false }: {
  citation: PolicyCitation; showInDialog?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const clauseId = useId();
  const label = `Policy §${citation.section} · ${citation.title}`;
  return <>
    <a href={citation.href} aria-expanded={showInDialog ? undefined : open}
      aria-controls={showInDialog ? undefined : clauseId} aria-haspopup={showInDialog ? "dialog" : undefined} onClick={event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      setOpen(value => !value);
    }}>{label}</a>
    {showInDialog ? open && <Dialog labelledBy={clauseId} onClose={() => setOpen(false)}>
      <h2 id={clauseId} tabIndex={-1} data-dialog-focus>Policy check result</h2>
      <p><strong>{label}</strong></p>
      <p>{citation.text}</p>
      <a href={citation.href}>Open policy source</a>
    </Dialog> : <span id={clauseId} hidden={!open}><br />{citation.text}</span>}
  </>;
}
