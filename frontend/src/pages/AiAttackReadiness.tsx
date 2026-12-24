import { useEffect, useState } from 'react';
import { ExternalLink, ShieldAlert } from 'lucide-react';
import {
  getAiAttackReadiness,
  saveAiAttackAnswers,
  type AiAttackAnswer,
  type AiAttackControl,
  type AiAttackReadiness,
} from '../api';
import { useActiveOrgId } from '../hooks/useActiveOrgId';
import { cn } from '../lib/utils';

/**
 * AI attack readiness check: nine yes/no controls against the AI-enabled
 * attacks small businesses and clinics meet (cloned voices, deepfake payment
 * requests, AI-written phishing, hijacked AI assistants and agents). The
 * result comes from the backend's fixed rules; it is not part of the 0-100 score.
 */

const ANSWERS: { value: AiAttackAnswer; label: string }[] = [
  { value: 'yes', label: 'Yes' },
  { value: 'no', label: 'No' },
  { value: 'unsure', label: 'Not sure' },
  { value: 'na', label: "Doesn't apply" },
];

const SEVERITY_LABEL: Record<AiAttackControl['severity'], string> = {
  critical: 'Fix first',
  high: 'Important',
  medium: 'Worth doing',
};

const STATUS_STYLE: Record<AiAttackControl['status'], string> = {
  in_place: 'border-ready-emerald/40 bg-ready-emerald/10 text-ready-emerald',
  gap: 'border-critical-red/40 bg-critical-red/10 text-critical-red',
  not_answered: 'border-outline-variant bg-surface-container-high text-on-surface-variant',
  not_applicable: 'border-outline-variant bg-surface-container-high text-on-surface-variant',
};

const STATUS_LABEL: Record<AiAttackControl['status'], string> = {
  in_place: 'In place',
  gap: 'Gap',
  not_answered: 'Not answered',
  not_applicable: "Doesn't apply",
};

function ControlCard({
  control,
  readOnly,
  saving,
  onAnswer,
}: {
  control: AiAttackControl;
  readOnly: boolean;
  saving: boolean;
  onAnswer: (value: AiAttackAnswer) => void;
}) {
  const [open, setOpen] = useState(control.status === 'gap');
  // Answering "No" turns a control into a gap: show how to fix it straight away.
  useEffect(() => {
    if (control.status === 'gap') setOpen(true);
  }, [control.status]);
  const choices = ANSWERS.filter((a) => a.value !== 'na' || control.allows_na);
  const headingId = `ai-control-${control.id}`;

  return (
    <li
      className="rounded-xl border border-outline-variant bg-surface-container p-4"
      data-testid={`ai-control-${control.id}`}
      aria-labelledby={headingId}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 id={headingId} className="text-base font-bold text-on-surface">
            {control.title}
          </h2>
          <p className="mt-1 text-sm text-on-surface-variant">{control.question}</p>
        </div>
        <div className="flex shrink-0 gap-2 text-xs font-semibold">
          <span className="rounded-full border border-outline-variant px-2 py-0.5 text-on-surface-variant">
            {SEVERITY_LABEL[control.severity]}
          </span>
          <span className={cn('rounded-full border px-2 py-0.5', STATUS_STYLE[control.status])}>
            {STATUS_LABEL[control.status]}
          </span>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label={`Answer: ${control.title}`}>
        {choices.map((choice) => (
          <button
            key={choice.value}
            type="button"
            aria-pressed={control.answer === choice.value}
            disabled={readOnly || saving}
            onClick={() => onAnswer(choice.value)}
            className={cn(
              'rounded-lg border px-3 py-1.5 text-sm font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-60',
              control.answer === choice.value
                ? 'border-primary-600 bg-primary-600 text-white'
                : 'border-outline-variant bg-surface-container-high text-on-surface hover:border-primary-500',
            )}
          >
            {choice.label}
          </button>
        ))}
      </div>

      <button
        type="button"
        className="mt-3 text-sm font-semibold text-primary-600 underline-offset-2 hover:underline"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        {open ? 'Hide why and how to fix' : 'Why this matters and how to fix it'}
      </button>

      {open && (
        <div className="mt-2 space-y-2 text-sm text-on-surface-variant">
          <p>{control.why}</p>
          <ul className="list-disc space-y-1 pl-5">
            {control.fix.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ul>
          <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            <a
              href={control.source.url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 font-semibold text-primary-600 hover:underline"
            >
              Source: {control.source.label}
              <ExternalLink className="h-3 w-3" aria-hidden />
            </a>
            {control.frameworks.nist_csf.length > 0 && <span>NIST CSF 2.0: {control.frameworks.nist_csf.join(', ')}</span>}
            {control.frameworks.hipaa.length > 0 && <span>HIPAA: {control.frameworks.hipaa.join(', ')}</span>}
          </p>
        </div>
      )}
    </li>
  );
}

export function AiAttackReadinessPage() {
  const orgId = useActiveOrgId();
  const [data, setData] = useState<AiAttackReadiness | null>(null);
  const [loadError, setLoadError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [savingId, setSavingId] = useState('');

  useEffect(() => {
    if (!orgId) return;
    let cancelled = false;
    setLoadError('');
    getAiAttackReadiness(orgId)
      .then((result) => !cancelled && setData(result))
      .catch(() => !cancelled && setLoadError('The checklist could not be loaded. Refresh the page to try again.'));
    return () => {
      cancelled = true;
    };
  }, [orgId]);

  const answer = async (controlId: string, value: AiAttackAnswer) => {
    setSavingId(controlId);
    setSaveError('');
    try {
      setData(await saveAiAttackAnswers(orgId, { [controlId]: value }));
    } catch {
      setSaveError('That answer was not saved. Check your connection and try again.');
    } finally {
      setSavingId('');
    }
  };

  const readOnly = Boolean(data?.demo);
  const summary = data?.summary;

  return (
    <div className="space-y-5 text-left">
      <header className="flex items-start gap-3">
        <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-critical-red/30 bg-critical-red/10 text-critical-red">
          <ShieldAlert className="h-5 w-5" aria-hidden />
        </div>
        <div className="min-w-0">
          <h1 className="text-2xl font-extrabold tracking-tight text-on-surface">AI Scam Readiness</h1>
          <p className="mt-0.5 max-w-3xl text-sm text-on-surface-variant">
            Criminals now use AI to copy voices, fake video calls, write convincing emails and trick AI assistants.
            Answer these questions to see which simple habits and settings would stop them. Each one is based on a
            real attack or an official warning. This check does not change your readiness score.
          </p>
        </div>
      </header>

      {!orgId && <p className="text-sm text-on-surface-variant">Choose a workspace to see its checklist.</p>}
      {loadError && (
        <p role="alert" className="rounded-lg border border-critical-red/40 bg-critical-red/10 p-3 text-sm text-critical-red">
          {loadError}
        </p>
      )}
      {orgId && !data && !loadError && <p className="text-sm text-on-surface-variant">Loading the checklist…</p>}

      {data && summary && (
        <>
          <section
            aria-label="Summary"
            className="flex flex-wrap gap-3 rounded-xl border border-outline-variant bg-surface-container-low p-4 text-sm"
            data-testid="ai-attack-summary"
          >
            <span className="font-bold text-on-surface">
              {summary.in_place} of {summary.applicable} in place
            </span>
            <span className={summary.gaps ? 'font-semibold text-critical-red' : 'text-on-surface-variant'}>
              {summary.gaps} {summary.gaps === 1 ? 'gap' : 'gaps'}
              {summary.critical_gaps > 0 && ` (${summary.critical_gaps} to fix first)`}
            </span>
            <span className="text-on-surface-variant">{summary.not_answered} not answered yet</span>
          </section>

          {readOnly && (
            <p className="text-sm text-on-surface-variant" data-testid="ai-attack-demo-note">
              This is the demo workspace, so the answers are examples and cannot be changed.
            </p>
          )}
          {saveError && (
            <p role="alert" className="rounded-lg border border-critical-red/40 bg-critical-red/10 p-3 text-sm text-critical-red">
              {saveError}
            </p>
          )}

          <ol className="space-y-3">
            {data.controls.map((control) => (
              <ControlCard
                key={control.id}
                control={control}
                readOnly={readOnly}
                saving={savingId === control.id}
                onAnswer={(value) => answer(control.id, value)}
              />
            ))}
          </ol>
        </>
      )}
    </div>
  );
}

export default AiAttackReadinessPage;
