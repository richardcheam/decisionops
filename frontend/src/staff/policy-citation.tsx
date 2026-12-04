import { useId, useState } from "react";

export type PolicyCitation = {
  document: string;
  section: string;
  title: string;
  text: string;
  href: string;
};

export function PolicyCitationLink({ citation }: { citation: PolicyCitation }) {
  const [open, setOpen] = useState(false);
  const clauseId = useId();
  const label = `Policy §${citation.section} · ${citation.title}`;
  return <>
    <a href={citation.href} aria-expanded={open} aria-controls={clauseId} onClick={event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      setOpen(value => !value);
    }}>{label}</a>
    <span id={clauseId} hidden={!open}><br />{citation.text}</span>
  </>;
}
