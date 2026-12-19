import { describe, expect, it } from 'vitest';
import { RequestError } from '@agentclientprotocol/sdk/unstable';
import { formatAcpError, isTransportFailure, parseAcpCreditsExhaustedError } from '../errors';

describe('formatAcpError', () => {
  it('explains how to recover from an authentication error', () => {
    expect(formatAcpError(RequestError.authRequired())).toBe(
      'Sign in to your provider, then try again.'
    );
  });

  // The web app used to toast 'Couldn't start chat  [object Event]' (Shane, 19 Dec). A browser fetch that
  // never reaches the server rejects with a ProgressEvent - no message - so it fell through to String(err).
  it('names a failed request instead of printing [object Event]', () => {
    const said = formatAcpError(new Event('error'));
    expect(said).not.toContain('[object Event]');
    expect(said.toLowerCase()).toContain('did not answer');
    // staff must be told what to do, not just that it broke
    expect(said.toLowerCase()).toContain('try again');
    expect(said.toLowerCase()).toContain('message is still here');
  });

  it('names a fetch TypeError the same way', () => {
    const said = formatAcpError(new TypeError('Failed to fetch'));
    expect(said.toLowerCase()).toContain('did not answer');
    expect(said).not.toBe('Failed to fetch');
  });

  it('says offline when the browser is offline', () => {
    const before = Object.getOwnPropertyDescriptor(navigator, 'onLine');
    Object.defineProperty(navigator, 'onLine', { value: false, configurable: true });
    try {
      const said = formatAcpError(new Event('error'));
      expect(said.toLowerCase()).toContain('offline');
    } finally {
      if (before) Object.defineProperty(navigator, 'onLine', before);
    }
  });

  it('still shows the server its own words when the server answered', () => {
    // The failure mode this guards against is the opposite one: swallowing a real diagnostic and telling
    // everyone the box is down because the classifier is too eager.
    const said = formatAcpError({ code: -32603, message: 'Provider refused the model name' });
    expect(said).toBe('Provider refused the model name');
    expect(said.toLowerCase()).not.toContain('did not answer');
  });

  it('can say NO: a server answer is not a transport failure, an Event is', () => {
    expect(isTransportFailure(new Event('error'))).toBe(true);
    expect(isTransportFailure(new TypeError('Failed to fetch'))).toBe(true);
    expect(isTransportFailure({ code: -32603, message: 'Provider refused' })).toBe(false);
    expect(isTransportFailure(new Error('boom'))).toBe(false);
    expect(isTransportFailure(undefined)).toBe(false);
    expect(isTransportFailure('nope')).toBe(false);
  });
});

describe('parseAcpCreditsExhaustedError', () => {
  it('parses structured ACP credits exhausted errors', () => {
    expect(
      parseAcpCreditsExhaustedError({
        code: -32603,
        message: 'Please add credits to your account, then resend your message to continue.',
        data: {
          reason: 'credits_exhausted',
          url: 'https://router.tetrate.ai/billing',
        },
      })
    ).toEqual({
      message: 'Please add credits to your account, then resend your message to continue.',
      url: 'https://router.tetrate.ai/billing',
    });
  });

  it('parses wrapped JSON-RPC errors', () => {
    expect(
      parseAcpCreditsExhaustedError({
        error: {
          code: -32603,
          message: 'Add credits to continue.',
          data: {
            reason: 'credits_exhausted',
          },
        },
      })
    ).toEqual({
      message: 'Add credits to continue.',
    });
  });

  it('ignores non-credits-exhausted errors', () => {
    expect(
      parseAcpCreditsExhaustedError({
        code: -32603,
        message: 'Something failed.',
        data: {
          reason: 'provider_error',
        },
      })
    ).toBeNull();
  });
});
