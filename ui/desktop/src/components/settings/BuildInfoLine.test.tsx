/**
 * The About/Settings line exists, and says the three things he asked for.
 *
 * The claim is 'I can tell which build I am running', so the arms are the parts that can be absent:
 *   - it renders (a component that returns null on a quiet error would leave the About box versionless);
 *   - the commit is in the DOM as data, not just inside a sentence I could accidentally drop;
 *   - the goose core version comes from the ACP handshake, and if the handshake rejects the line still
 *     shows 'unknown' instead of vanishing.
 */
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../acp/acpConnection', () => ({
  getAcpInitializeResponse: vi.fn(),
}));

import { getAcpInitializeResponse } from '../../acp/acpConnection';
import BuildInfoLine from './BuildInfoLine';

afterEach(() => vi.restoreAllMocks());

describe('BuildInfoLine', () => {
  it('renders the version, the commit and the build time', async () => {
    (getAcpInitializeResponse as ReturnType<typeof vi.fn>).mockResolvedValue({
      serverInfo: { name: 'goose', version: '1.64.0' },
    });
    render(<BuildInfoLine />);
    const el = await screen.findByTestId('build-version-info');
    expect(el.textContent).toMatch(/Goose \d+\.\d+\.\d+/);
    expect(el.textContent).toContain('built');
    await waitFor(() => expect(el.textContent).toContain('1.64.0'));
    expect(el.getAttribute('data-goose-core')).toBe('1.64.0');
    // jsdom has no vite define, so the commit here is legitimately 'unknown' - the hex assertion lives in
    // src/lib/buildInfo.test.ts, which calls the build-time helper for real. What THIS arm proves is that
    // the field is present and populated as data, not silently dropped from the DOM.
    expect(el.getAttribute('data-commit')).toBeTruthy();
    expect(el.getAttribute('data-built-at')).toBeTruthy();
  });

  it('still shows something when the handshake never answers', async () => {
    (getAcpInitializeResponse as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('no acp'));
    render(<BuildInfoLine />);
    const el = await screen.findByTestId('build-version-info');
    await waitFor(() => expect(el.textContent).toContain('goose core unknown'));
  });

  it('says so when the server reports no version, instead of blanking the field', async () => {
    (getAcpInitializeResponse as ReturnType<typeof vi.fn>).mockResolvedValue({ serverInfo: {} });
    render(<BuildInfoLine />);
    const el = await screen.findByTestId('build-version-info');
    await waitFor(() => expect(el.getAttribute('data-goose-core')).toBe('reported none'));
  });
});
