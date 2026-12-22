import { render, type RenderOptions, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { resolveAcpPermissionRequest } from '../acp/permissionRequests';
import { IntlTestWrapper } from '../i18n/test-utils';
import ToolApprovalButtons, { type ToolApprovalData } from './ToolApprovalButtons';

vi.mock('../acp/permissionRequests', () => ({
  resolveAcpPermissionRequest: vi.fn(),
}));

const renderWithIntl = (ui: React.ReactElement, options?: RenderOptions) =>
  render(ui, { wrapper: IntlTestWrapper, ...options });

const resolveAcpPermissionRequestMock = vi.mocked(resolveAcpPermissionRequest);

describe('ToolApprovalButtons', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('marks the approval accepted when the ACP request resolves', async () => {
    resolveAcpPermissionRequestMock.mockReturnValueOnce(true);

    renderWithIntl(
      <ToolApprovalButtons
        data={{
          id: 'tool-call-approved',
          generation: 'permission-generation-1',
          toolName: 'developer__shell',
          sessionId: 'session-1',
        }}
      />
    );

    await userEvent.click(screen.getByRole('button', { name: 'Allow Once' }));

    expect(resolveAcpPermissionRequestMock).toHaveBeenCalledWith(
      'session-1',
      'tool-call-approved',
      'permission-generation-1',
      'allow_once'
    );
    expect(screen.getByText('developer__shell - Allowed once')).toBeInTheDocument();
  });

  it('shows a stale request error when ACP has no pending request', async () => {
    resolveAcpPermissionRequestMock.mockReturnValueOnce(false);

    renderWithIntl(
      <ToolApprovalButtons
        data={{
          id: 'tool-call-rerun',
          toolName: 'developer__shell',
          sessionId: 'session-1',
        }}
      />
    );

    await userEvent.click(screen.getByRole('button', { name: 'Allow Once' }));

    expect(resolveAcpPermissionRequestMock).toHaveBeenCalledWith(
      'session-1',
      'tool-call-rerun',
      undefined,
      'allow_once'
    );
    expect(screen.getByText('This approval request is no longer active.')).toBeInTheDocument();
    expect(screen.queryByText('developer__shell - Allowed once')).not.toBeInTheDocument();
  });

  it('resets the displayed decision for a new permission generation', async () => {    resolveAcpPermissionRequestMock.mockReturnValue(true);
    const { rerender } = renderWithIntl(
      <ToolApprovalButtons
        data={{
          id: 'tool-call-reused',
          generation: 'permission-generation-a',
          toolName: 'developer__shell',
          sessionId: 'session-1',
        }}
      />
    );

    await userEvent.click(screen.getByRole('button', { name: 'Allow Once' }));
    expect(screen.getByText('developer__shell - Allowed once')).toBeInTheDocument();

    rerender(
      <ToolApprovalButtons
        data={{
          id: 'tool-call-reused',
          generation: 'permission-generation-b',
          toolName: 'developer__shell',
          sessionId: 'session-1',
        }}
      />
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Allow Once' }));

    expect(resolveAcpPermissionRequestMock).toHaveBeenLastCalledWith(
      'session-1',
      'tool-call-reused',
      'permission-generation-b',
      'allow_once'
    );
  });

  it('keeps the receipt when a re-render loses the generation (the box proved the click worked and the card denied it)',
    async () => {
      // Measured on the web surface: after a real Allow click the card stayed mounted with decisions_found=0
      // and no 'Allowed once' text anywhere, because the record was written under `generation` only and the
      // re-rendered content no longer carried it. The person decided; the screen forgot.
      resolveAcpPermissionRequestMock.mockReturnValue(true);
      const { rerender } = renderWithIntl(
        <ToolApprovalButtons
          data={{
            id: 'tool-call-lost-generation',
            generation: 'permission-generation-keep',
            toolName: 'developer__shell',
            sessionId: 'session-1',
          }}
        />
      );
      await userEvent.click(screen.getByRole('button', { name: 'Allow Once' }));
      expect(screen.getByText('developer__shell - Allowed once')).toBeInTheDocument();

      // the adapter rebuilds the content and the generation is gone - the same call, the same decision
      rerender(
        <ToolApprovalButtons
          data={{
            id: 'tool-call-lost-generation',
            toolName: 'developer__shell',
            sessionId: 'session-1',
          }}
        />
      );
      expect(screen.getByText('developer__shell - Allowed once')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Allow Once' })).not.toBeInTheDocument();
    });

  it('does NOT hand a fresh generation the previous answer just because they share the call id', async () => {
    // The complement to the arm above, and the reason the lookup is 'generation first, else id' rather than
    // 'any key that matches': a second question about the same tool call is a different question, and showing
    // it as already answered would let a tool through that nobody approved.
    resolveAcpPermissionRequestMock.mockReturnValue(true);
    const { rerender } = renderWithIntl(
      <ToolApprovalButtons
        data={{
          id: 'tool-call-two-questions',
          generation: 'permission-generation-first',
          toolName: 'developer__shell',
          sessionId: 'session-1',
        }}
      />
    );
    await userEvent.click(screen.getByRole('button', { name: 'Allow Once' }));
    expect(screen.getByText('developer__shell - Allowed once')).toBeInTheDocument();

    rerender(
      <ToolApprovalButtons
        data={{
          id: 'tool-call-two-questions',
          generation: 'permission-generation-second',
          toolName: 'developer__shell',
          sessionId: 'session-1',
        }}
      />
    );
    expect(screen.queryByText('developer__shell - Allowed once')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Allow Once' })).toBeInTheDocument();
  });

  // The three buttons a browser control has to press on a REAL model. Asserted by data-testid rather than
  // by role+name because this card is on Desktop (Windows/Linux) and the web bundle, the labels are
  // translated, and 'which of the two allow buttons was honoured' is the whole claim (a card that says
  // 'Allowed once' after clicking Always Allow is a permissions bug that reads like a typo).
  describe('the three decisions, by testid', () => {
    // Every arm gets its OWN generation key. The component remembers a resolved decision in a
    // module-level map keyed by generation (so a re-mounted card does not offer a button again), and
    // that cache survives between it() blocks - reuse one key and the second arm is handed the first
    // arm's 'allow_once' with the buttons already gone (same failure mode as the preload acp-info
    // cache in src/web/__tests__/preloadShimAcpInfo.test.ts). A test that inherits state is a test
    // that passes without asking the component anything.
    let seq = 0;
    const freshData = (extra: Partial<ToolApprovalData> = {}): ToolApprovalData => {
      seq += 1;
      return {
        id: `tool-call-decision-${seq}`,
        generation: `permission-generation-decision-${seq}`,
        toolName: 'developer__shell',
        sessionId: 'session-1',
        ...extra,
      };
    };

    it('exposes Allow Once, Always Allow and Deny as separate testids', () => {
      renderWithIntl(<ToolApprovalButtons data={freshData()} />);
      expect(screen.getByTestId('tool-approval-buttons')).toBeInTheDocument();
      expect(screen.getByTestId('tool-approval-allow-once')).toBeInTheDocument();
      expect(screen.getByTestId('tool-approval-always-allow')).toBeInTheDocument();
      expect(screen.getByTestId('tool-approval-deny')).toBeInTheDocument();
    });

    it('Allow Once records allow_once, not always_allow', async () => {
      resolveAcpPermissionRequestMock.mockReturnValue(true);
      const data = freshData();
      renderWithIntl(<ToolApprovalButtons data={data} />);
      await userEvent.click(screen.getByTestId('tool-approval-allow-once'));
      expect(resolveAcpPermissionRequestMock).toHaveBeenCalledWith(
        'session-1', data.id, data.generation, 'allow_once'
      );
      const card = screen.getByTestId('tool-approval-decision');
      expect(card.getAttribute('data-decision')).toBe('allow_once');
    });

    it('Always Allow records always_allow', async () => {
      resolveAcpPermissionRequestMock.mockReturnValue(true);
      const data = freshData();
      renderWithIntl(<ToolApprovalButtons data={data} />);
      await userEvent.click(screen.getByTestId('tool-approval-always-allow'));
      expect(resolveAcpPermissionRequestMock).toHaveBeenCalledWith(
        'session-1', data.id, data.generation, 'always_allow'
      );
      const card = screen.getByTestId('tool-approval-decision');
      expect(card.getAttribute('data-decision')).toBe('always_allow');
      expect(card.textContent).toContain('Always allowed');
    });

    it('Deny records deny_once and the tool did not run', async () => {
      resolveAcpPermissionRequestMock.mockReturnValue(true);
      const data = freshData();
      renderWithIntl(<ToolApprovalButtons data={data} />);
      await userEvent.click(screen.getByTestId('tool-approval-deny'));
      expect(resolveAcpPermissionRequestMock).toHaveBeenCalledWith(
        'session-1', data.id, data.generation, 'deny_once'
      );
      expect(screen.getByTestId('tool-approval-decision').getAttribute('data-decision'))
        .toBe('deny_once');
    });

    it('a prompt-driven approval offers no Always Allow (you cannot whitelist a question)', () => {
      renderWithIntl(
        <ToolApprovalButtons data={freshData({ prompt: 'Run this command?' })} />
      );
      expect(screen.getByTestId('tool-approval-allow-once')).toBeInTheDocument();
      expect(screen.queryByTestId('tool-approval-always-allow')).toBeNull();
      expect(screen.getByTestId('tool-approval-deny')).toBeInTheDocument();
    });

    it('a resolved card never offers the buttons again (the map is the point)', async () => {
      resolveAcpPermissionRequestMock.mockReturnValue(true);
      const data = freshData();
      const { rerender } = renderWithIntl(<ToolApprovalButtons data={data} />);
      await userEvent.click(screen.getByTestId('tool-approval-deny'));
      rerender(<ToolApprovalButtons data={data} />);
      expect(screen.queryByTestId('tool-approval-buttons')).toBeNull();
      const decided = screen.getByTestId('tool-approval-decision');
      expect(decided.getAttribute('data-decision')).toBe('deny_once');
      // The control binds a card to the permission module's own log by this id; without it, 'the agent asked
      // twice and we answered once' and 'the second ask never got a card' are the same sentence on the box.
      expect(decided.getAttribute('data-tool-call-id')).toBe(data.id);
    });

    it('binds an UNANSWERED card to the permission log by its call id', () => {
      // The seam keys its rows on the tool call id; the card must carry the same one or the control cannot
      // say which ask this card is, and the two failure stories collapse into one.
      const data = freshData();
      renderWithIntl(<ToolApprovalButtons data={data} />);
      expect(screen.getByTestId('tool-approval-buttons').getAttribute('data-tool-call-id'))
        .toBe(data.id);
    });

    it('a press that blew up says so instead of leaving a dead card', async () => {
      // The box measured exactly this: the seam recorded 'answered', the card never changed, the tool never
      // ran, and the only trace was a console.error. A person pressing Allow once and seeing nothing happens
      // concludes the button is broken; the screen has to disagree with them in one line.
      resolveAcpPermissionRequestMock.mockImplementationOnce(() => {
        throw new Error('store exploded');
      });
      renderWithIntl(<ToolApprovalButtons data={freshData()} />);
      await userEvent.click(screen.getByTestId('tool-approval-allow-once'));
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent('Your answer did not reach the agent');
      expect(alert).toHaveTextContent('store exploded');
      expect(screen.queryByTestId('tool-approval-decision')).toBeNull();
    });

    it('keeps the receipt when answering unmounts the card (the store is told first)', async () => {
      // resolveAcpPermissionRequest notifies the session store, and that notification can unmount this card in
      // the same tick - before the effect that used to write the record ever runs. Measured on the box: the
      // seam logged the decision going out, and no [data-testid=tool-approval-decision] existed anywhere in
      // the document. So the write happens in the click handler, not in an effect.
      const data = freshData();
      const card = renderWithIntl(<ToolApprovalButtons data={data} />);
      resolveAcpPermissionRequestMock.mockImplementationOnce(() => {
        card.unmount();                 // what the store notification does to this instance
        return true;
      });
      await userEvent.click(screen.getByTestId('tool-approval-allow-once'));
      renderWithIntl(<ToolApprovalButtons data={data} />);
      const receipt = screen.getByTestId('tool-approval-decision');
      expect(receipt.getAttribute('data-decision')).toBe('allow_once');
      expect(receipt).toHaveTextContent('developer__shell - Allowed once');
    });
  });
});
