import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import type { AiAttackControl, AiAttackReadiness } from '../api';

const api = vi.hoisted(() => ({
  getAiAttackReadiness: vi.fn(),
  saveAiAttackAnswers: vi.fn(),
}));
vi.mock('../api', () => api);
vi.mock('../hooks/useActiveOrgId', () => ({ useActiveOrgId: () => 'own-clinic' }));

import AiAttackReadinessPage from '../pages/AiAttackReadiness';

function control(over: Partial<AiAttackControl>): AiAttackControl {
  return {
    id: 'ai_payment_callback',
    title: 'Call back before money moves',
    question: 'Do they call back?',
    why: 'Deepfake video call cost US$25 million.',
    fix: ['Write a one-line rule.'],
    severity: 'critical',
    allows_na: false,
    source: { label: 'FBI alert', url: 'https://www.fbi.gov/' },
    frameworks: { nist_csf: ['PR.AA'], hipaa: [] },
    answer: null,
    status: 'not_answered',
    ...over,
  };
}

function result(controls: AiAttackControl[], demo = false): AiAttackReadiness {
  const gaps = controls.filter((c) => c.status === 'gap');
  return {
    catalog_version: 'test',
    handles_patient_data: true,
    demo,
    controls,
    summary: {
      applicable: controls.length,
      in_place: controls.filter((c) => c.status === 'in_place').length,
      gaps: gaps.length,
      critical_gaps: gaps.filter((c) => c.severity === 'critical').length,
      not_answered: controls.filter((c) => c.status === 'not_answered').length,
    },
    top_gaps: gaps.map((c) => c.id),
  };
}

const agent = control({ id: 'ai_agent_approval', title: 'A person approves what AI agents do', severity: 'high', allows_na: true });

beforeEach(() => {
  api.getAiAttackReadiness.mockReset();
  api.saveAiAttackAnswers.mockReset();
});

describe('AI Scam Readiness page', () => {
  it('saves an answer and shows the gap with its fix and source', async () => {
    api.getAiAttackReadiness.mockResolvedValue(result([control({}), agent]));
    api.saveAiAttackAnswers.mockResolvedValue(result([control({ answer: 'no', status: 'gap' }), agent]));
    render(<AiAttackReadinessPage />);

    const card = await screen.findByTestId('ai-control-ai_payment_callback');
    expect(screen.getByTestId('ai-attack-summary')).toHaveTextContent('0 of 2 in place');
    // "Doesn't apply" is only offered where a control allows it.
    expect(within(card).queryByRole('button', { name: "Doesn't apply" })).toBeNull();
    expect(within(screen.getByTestId('ai-control-ai_agent_approval')).getByRole('button', { name: "Doesn't apply" })).toBeInTheDocument();

    fireEvent.click(within(card).getByRole('button', { name: 'No' }));
    await waitFor(() => expect(api.saveAiAttackAnswers).toHaveBeenCalledWith('own-clinic', { ai_payment_callback: 'no' }));
    expect(await within(card).findByText('Gap')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'No' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('ai-attack-summary')).toHaveTextContent('1 gap (1 to fix first)');
    expect(within(card).getByRole('link', { name: /Source: FBI alert/ })).toHaveAttribute('href', 'https://www.fbi.gov/');
  });

  it('says so when an answer is not saved', async () => {
    api.getAiAttackReadiness.mockResolvedValue(result([control({})]));
    api.saveAiAttackAnswers.mockRejectedValue(new Error('offline'));
    render(<AiAttackReadinessPage />);

    fireEvent.click(await screen.findByRole('button', { name: 'Yes' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('That answer was not saved');
    expect(screen.getByRole('button', { name: 'Yes' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('shows a load error instead of an empty page', async () => {
    api.getAiAttackReadiness.mockRejectedValue(new Error('500'));
    render(<AiAttackReadinessPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded');
  });

  it('keeps the demo workspace read-only', async () => {
    api.getAiAttackReadiness.mockResolvedValue(result([control({ answer: 'no', status: 'gap' })], true));
    render(<AiAttackReadinessPage />);

    expect(await screen.findByTestId('ai-attack-demo-note')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Yes' })).toBeDisabled();
  });
});
