export function age(iso: string, now = Date.now()): string {
  const minutes = Math.max(0, Math.round((now - Date.parse(iso)) / 60000));
  if (minutes < 60) return "<1 h";
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `${hours} h` : `${Math.floor(hours / 24)} d`;
}

export function openedAgo(iso: string, now = Date.now()): string {
  const minutes = Math.max(0, Math.round((now - Date.parse(iso)) / 60000));
  if (minutes < 60) return "Opened less than an hour ago";
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `Opened ${hours} hour${hours === 1 ? "" : "s"} ago`;
  return `Opened ${Math.floor(hours / 24)} days ago`;
}

export const clockTime = (when = new Date()) =>
  new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Paris" }).format(when);
