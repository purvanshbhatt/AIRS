import { describe, expect, it } from 'vitest';
import { auditDay, buildAuditIcs, daysUntilAudit } from '../lib/auditCalendar';

// 23 Dec 2026, 21:30 local time: late evening, when the old UTC floor said "Today!" for tomorrow.
const lateEvening = new Date(2026, 11, 23, 21, 30);

describe('audit calendar dates', () => {
  it('counts calendar days, not elapsed hours', () => {
    expect(daysUntilAudit('2026-12-24T00:00:00', lateEvening)).toBe(1);
    expect(daysUntilAudit('2026-12-24T00:00:00Z', lateEvening)).toBe(1);
    expect(daysUntilAudit('2026-12-23', lateEvening)).toBe(0);
  });

  it('goes negative once the audit day has passed', () => {
    expect(daysUntilAudit('2026-12-20T00:00:00', lateEvening)).toBe(-3);
  });

  it('keeps the audit on its own day in any time zone', () => {
    const day = auditDay('2026-12-24T00:00:00Z');
    expect([day.getFullYear(), day.getMonth(), day.getDate()]).toEqual([2026, 11, 24]);
  });

  it('builds a valid all-day calendar event', () => {
    const ics = buildAuditIcs(
      { id: 'abc', framework: 'SOC 2, Type II', audit_date: '2026-12-31T00:00:00', audit_type: 'external', reminder_days_before: 30 },
      lateEvening,
    );
    const lines = ics.split('\r\n');
    expect(lines).toContain('UID:abc@resilai.org');
    expect(lines.some((l) => l.startsWith('DTSTAMP:'))).toBe(true);
    expect(lines).toContain('DTSTART;VALUE=DATE:20261231');
    expect(lines).toContain('DTEND;VALUE=DATE:20270101');
    expect(lines).toContain('SUMMARY:SOC 2\\, Type II audit (external)');
    expect(lines).toContain('TRIGGER:-P30D');
  });
});
