// An audit is a calendar day, not an instant. The API sends it as midnight
// ("2026-12-24T00:00:00", sometimes with "Z"); new Date() on that shifts it to
// the previous evening west of UTC. Read the date part as a local day instead.

/** Local midnight of the audit day. */
export function auditDay(auditDate: string): Date {
  const [y, m, d] = auditDate.slice(0, 10).split('-').map(Number);
  return new Date(y, m - 1, d);
}

/** Whole days from the viewer's today to the audit day; negative once it has passed. */
export function daysUntilAudit(auditDate: string, now: Date = new Date()): number {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  // Math.round absorbs the 23/25-hour days around daylight-saving changes.
  return Math.round((auditDay(auditDate).getTime() - today.getTime()) / 86_400_000);
}

const icsDate = (d: Date) =>
  `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`;

/** RFC 5545 all-day event with a reminder, importable by Google, Outlook and Apple calendars. */
export function buildAuditIcs(
  entry: { id: string; framework: string; audit_date: string; audit_type: string; reminder_days_before?: number },
  now: Date = new Date(),
): string {
  const day = auditDay(entry.audit_date);
  const next = new Date(day.getFullYear(), day.getMonth(), day.getDate() + 1);
  const reminder = entry.reminder_days_before || 90;
  const stamp = now.toISOString().replace(/[-:]/g, '').split('.')[0] + 'Z';
  // Commas, semicolons and backslashes must be escaped in TEXT values.
  const text = (s: string) => s.replace(/[\\;,]/g, (c) => `\\${c}`).replace(/\r?\n/g, '\\n');
  return [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//ResilAI//Audit Calendar//EN',
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    'BEGIN:VEVENT',
    `UID:${entry.id}@resilai.org`,
    `DTSTAMP:${stamp}`,
    `DTSTART;VALUE=DATE:${icsDate(day)}`,
    `DTEND;VALUE=DATE:${icsDate(next)}`,
    `SUMMARY:${text(`${entry.framework} audit (${entry.audit_type})`)}`,
    `DESCRIPTION:${text(`Scheduled ${entry.audit_type} audit for ${entry.framework}. Tracked in ResilAI.`)}`,
    'BEGIN:VALARM',
    `TRIGGER:-P${reminder}D`,
    'ACTION:DISPLAY',
    `DESCRIPTION:${text(`${entry.framework} audit in ${reminder} days`)}`,
    'END:VALARM',
    'END:VEVENT',
    'END:VCALENDAR',
  ].join('\r\n');
}
