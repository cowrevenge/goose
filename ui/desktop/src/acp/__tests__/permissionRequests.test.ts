import type {
  RequestPermissionRequest,
  RequestPermissionResponse,
} from '@agentclientprotocol/sdk/unstable';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  acpPermissionLog,
  cancelAcpPermissionRequestsForSession,
  permissionGenerationId,
  requestAcpPermission,
  resolveAcpPermissionRequest,
} from '../permissionRequests';
import { acpChatSessionActions } from '../chatSessionStore';

vi.mock('../chatSessionStore', () => ({
  acpPermissionUserInputRequestId: (toolCallId: string) => `permission:${toolCallId}`,
  acpChatSessionActions: {
    applyPermissionRequest: vi.fn(),
    cancelPermissionRequest: vi.fn(),
    resolveUserInputRequest: vi.fn(),
  },
}));

function permissionRequest(sessionId: string, toolCallId: string): RequestPermissionRequest {
  return {
    sessionId,
    options: [
      { optionId: 'allow-once', name: 'Allow once', kind: 'allow_once' },
      { optionId: 'reject-once', name: 'Deny once', kind: 'reject_once' },
    ],
    toolCall: {
      toolCallId,
      title: 'Read file',
      rawInput: { path: 'README.md' },
      content: [
        {
          type: 'content',
          content: { type: 'text', text: 'Allow reading README.md?' },
        },
      ],
    },
  };
}

const TEST_SESSION_IDS = ['session-1', 'session-2'];

async function expectStillPending(promise: Promise<RequestPermissionResponse>): Promise<void> {
  let settled = false;
  promise.then(
    () => {
      settled = true;
    },
    () => {
      settled = true;
    }
  );

  await Promise.resolve();

  expect(settled).toBe(false);
}

function appliedGeneration(callIndex = 0): string {
  return vi.mocked(acpChatSessionActions.applyPermissionRequest).mock.calls[callIndex][0]
    .generation;
}

describe('ACP permission requests', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    for (const sessionId of TEST_SESSION_IDS) {
      cancelAcpPermissionRequestsForSession(sessionId);
    }
  });

  afterEach(() => {
    for (const sessionId of TEST_SESSION_IDS) {
      cancelAcpPermissionRequestsForSession(sessionId);
    }
  });

  it('keeps permission requests pending until explicit resolve', async () => {
    const response = requestAcpPermission(permissionRequest('session-1', 'tool-1'));
    const generation = appliedGeneration();

    await expectStillPending(response);

    expect(resolveAcpPermissionRequest('session-1', 'tool-1', generation, 'allow_once')).toBe(true);
    expect(acpChatSessionActions.resolveUserInputRequest).toHaveBeenCalledWith(
      'session-1',
      'permission:tool-1'
    );
    await expect(response).resolves.toEqual({
      outcome: {
        outcome: 'selected',
        optionId: 'allow-once',
      },
    });
  });

  it('cancels only pending requests for the requested session', async () => {
    const sessionOneResponse = requestAcpPermission(permissionRequest('session-1', 'tool-1'));
    const sessionTwoResponse = requestAcpPermission(permissionRequest('session-2', 'tool-2'));
    const sessionTwoGeneration = appliedGeneration(1);

    cancelAcpPermissionRequestsForSession('session-1');

    await expect(sessionOneResponse).resolves.toEqual({
      outcome: {
        outcome: 'cancelled',
      },
    });
    await expectStillPending(sessionTwoResponse);
    expect(acpChatSessionActions.cancelPermissionRequest).toHaveBeenCalledWith(
      'session-1',
      'tool-1',
      appliedGeneration()
    );

    expect(
      resolveAcpPermissionRequest('session-2', 'tool-2', sessionTwoGeneration, 'deny_once')
    ).toBe(true);
    await expect(sessionTwoResponse).resolves.toEqual({
      outcome: {
        outcome: 'selected',
        optionId: 'reject-once',
      },
    });
  });

  it('answers every copy of a re-delivered request with ONE click (the tool never ran when we cancelled the first)', async () => {
    // WHY THIS CHANGED: on the box the agent asks once but we receive the request TWICE for the same
    // sessionId+toolCallId (the ACP client re-delivers it). The old code resolved the earlier copy with
    // outcome:'cancelled' - which is us telling the worker the human said NO. Staff clicked Allow once, the
    // chatState log said 'answered', and the approved command STILL never executed, because the worker had
    // already been handed a cancellation for the copy it was waiting on. Evidence: /tmp/cowran_*.ok never
    // appeared after a click. So a duplicate is kept, and one click answers every pending copy.
    const firstResponse = requestAcpPermission(permissionRequest('session-1', 'tool-1'));
    const firstGeneration = appliedGeneration();
    const secondResponse = requestAcpPermission(permissionRequest('session-1', 'tool-1'));
    const secondGeneration = appliedGeneration(1);

    // neither copy is thrown away any more
    await expectStillPending(firstResponse);
    await expectStillPending(secondResponse);
    expect(firstGeneration).not.toBe(secondGeneration);

    // one decision from the person settles both, so whichever copy the worker waits on gets a real answer
    expect(resolveAcpPermissionRequest('session-1', 'tool-1', secondGeneration, 'allow_once')).toBe(
      true
    );
    await expect(secondResponse).resolves.toEqual({
      outcome: { outcome: 'selected', optionId: 'allow-once' },
    });
    await expect(firstResponse).resolves.toEqual({
      outcome: { outcome: 'selected', optionId: 'allow-once' },
    });

    // and the requests are gone: a stale card cannot answer again after the fact
    expect(resolveAcpPermissionRequest('session-1', 'tool-1', secondGeneration, 'allow_once')).toBe(
      false
    );
  });

  it('fails closed when a legacy card has no permission generation', async () => {
    const response = requestAcpPermission(permissionRequest('session-1', 'tool-1'));

    expect(resolveAcpPermissionRequest('session-1', 'tool-1', undefined, 'allow_once')).toBe(false);
    await expectStillPending(response);
  });

  it('keeps distinct tool call IDs independently resolvable', async () => {
    const firstResponse = requestAcpPermission(permissionRequest('session-1', 'tool-1'));
    const firstGeneration = appliedGeneration();
    const secondResponse = requestAcpPermission(permissionRequest('session-1', 'tool-2'));
    const secondGeneration = appliedGeneration(1);

    expect(resolveAcpPermissionRequest('session-1', 'tool-1', firstGeneration, 'allow_once')).toBe(
      true
    );
    await expect(firstResponse).resolves.toMatchObject({ outcome: { outcome: 'selected' } });
    await expectStillPending(secondResponse);

    expect(resolveAcpPermissionRequest('session-1', 'tool-2', secondGeneration, 'deny_once')).toBe(
      true
    );
    await expect(secondResponse).resolves.toMatchObject({ outcome: { outcome: 'selected' } });
  });
});

/**
 * THE BUG THESE ARMS EXIST FOR, from the box (goose's own log):
 *
 *   goose::acp::server  "permission request failed"  -32603
 *     {"details": "globalThis.crypto.randomUUID is not a function"}
 *
 * crypto.randomUUID is a SECURE-CONTEXT-only API. The team web UI is served over plain http://10.0.0.93, so on
 * the staff surface that line threw before the card could render: the agent's session/request_permission came
 * back as a JSON-RPC internal error, so no card appeared AND the tool call waited forever on an approval that
 * could never arrive. One call, two symptoms: no card AND a tool call waiting on an approval that could never
 * arrive. Node's jsdom test world HAS randomUUID, so the old suite could never see this - each arm below removes
 * the API the browser would be missing.
 */
describe('permissionGenerationId in an insecure context (plain http team webui)', () => {
  const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  const saved = Object.getOwnPropertyDescriptor(globalThis, 'crypto');

  function withCrypto(value: unknown) {
    Object.defineProperty(globalThis, 'crypto', { value, configurable: true, writable: true });
  }

  afterEach(() => {
    if (saved) {
      Object.defineProperty(globalThis, 'crypto', saved);
    } else {
      delete (globalThis as Record<string, unknown>).crypto;
    }
  });

  it('uses crypto.randomUUID when the browser actually has it (a secure context)', async () => {
    const spy = vi.fn(() => 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee');
    withCrypto({ randomUUID: spy, getRandomValues: (a: Uint8Array) => a });
    const p = requestAcpPermission(permissionRequest('session-1', 'tool-1'));
    await expectStillPending(p);
    expect(spy).toHaveBeenCalled();
    expect(appliedGeneration()).toBe('aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee');
  });

  it('still issues a generation when randomUUID is missing, so the card renders', async () => {
    // This is the team-webui shape: getRandomValues exists, randomUUID does not.
    withCrypto({
      getRandomValues: (a: Uint8Array) => {
        for (let i = 0; i < a.length; i += 1) a[i] = i;
        return a;
      },
    });
    const p = requestAcpPermission(permissionRequest('session-1', 'tool-1'));
    await expectStillPending(p); // did NOT throw, so the agent still has a live request
    const g = appliedGeneration();
    expect(typeof g).toBe('string');
    expect(g).toMatch(UUID_V4);
  });

  it('issues a distinct id per request with no crypto at all (the last resort)', () => {
    withCrypto(undefined);
    const a = permissionGenerationId();
    const b = permissionGenerationId();
    expect(typeof a).toBe('string');
    expect(a).not.toBe(b);
    // a counter that resets each call would make these equal inside the same millisecond
    const many = new Set(Array.from({ length: 200 }, () => permissionGenerationId()));
    expect(many.size).toBe(200);
  });

  it('survives a crypto object that throws on the getter', () => {
    Object.defineProperty(globalThis, 'crypto', {
      configurable: true,
      get() {
        throw new Error('blocked by the browser');
      },
    });
    const id = permissionGenerationId();
    expect(typeof id).toBe('string');
    expect(id.length).toBeGreaterThan(8);
  });

  it('a permission asked over plain http can still be answered', async () => {
    withCrypto({
      getRandomValues: (a: Uint8Array) => {
        for (let i = 0; i < a.length; i += 1) a[i] = 7;
        return a;
      },
    });
    const p = requestAcpPermission(permissionRequest('session-1', 'tool-1'));
    const g = appliedGeneration();
    expect(resolveAcpPermissionRequest('session-1', 'tool-1', g, 'allow_once')).toBe(true);
    await expect(p).resolves.toMatchObject({
      outcome: { outcome: 'selected', optionId: 'allow-once' },
    });
  });
});
/**
 * An ALLOW click must never travel back as a CANCELLATION.
 *
 * Box evidence: Allow once was clicked, the chatState log said 'resolveUserInputRequest: answered', and the
 * approved command STILL did not execute (/tmp/cowran_*.ok never appeared). The remaining path that produces
 * exactly that is our option mapping: we select an option by its `kind`, and when the agent offers options
 * without a kind we used to fall through to cancelledPermissionResponse() - a 'no' sent for a 'yes'.
 */
describe('permission answers when the agent offers options without a kind', () => {
  function kindlessRequest(sessionId: string, toolCallId: string, ids: string[]) {
    return {
      sessionId,
      options: ids.map((optionId) => ({ optionId, name: optionId })),
      toolCall: { toolCallId, title: 'developer__shell', rawInput: { command: 'sleep 45' } },
    } as unknown as RequestPermissionRequest;
  }

  it('sends a selection, not a cancellation, when Allow once is clicked', async () => {
    const p = requestAcpPermission(kindlessRequest('session-k1', 'tool-k1', ['allow', 'reject']));
    const gen = appliedGeneration();
    expect(resolveAcpPermissionRequest('session-k1', 'tool-k1', gen, 'allow_once')).toBe(true);
    const response = await p;
    expect(response.outcome.outcome).toBe('selected');
    expect((response.outcome as { optionId?: string }).optionId).toBe('allow');
    expect(response.outcome.outcome).not.toBe('cancelled');
  });

  it('picks the reject-looking option when Deny is clicked', async () => {
    const p = requestAcpPermission(kindlessRequest('session-k2', 'tool-k2', ['approve', 'reject']));
    const gen = appliedGeneration();
    expect(resolveAcpPermissionRequest('session-k2', 'tool-k2', gen, 'deny_once')).toBe(true);
    const response = await p;
    expect(response.outcome.outcome).toBe('selected');
    expect((response.outcome as { optionId?: string }).optionId).toBe('reject');
  });

  it('still falls back to the first offered option rather than a cancellation', async () => {
    const p = requestAcpPermission(kindlessRequest('session-k3', 'tool-k3', ['only_choice']));
    const gen = appliedGeneration();
    expect(resolveAcpPermissionRequest('session-k3', 'tool-k3', gen, 'allow_once')).toBe(true);
    const response = await p;
    expect(response.outcome.outcome).toBe('selected');
    expect((response.outcome as { optionId?: string }).optionId).toBe('only_choice');
  });

  it('a cancel action is still a cancellation (we did not widen the wrong answer)', async () => {
    const p = requestAcpPermission(kindlessRequest('session-k4', 'tool-k4', ['allow', 'reject']));
    const gen = appliedGeneration();
    expect(resolveAcpPermissionRequest('session-k4', 'tool-k4', gen, 'cancel')).toBe(true);
    const response = await p;
    expect(response.outcome.outcome).toBe('cancelled');
  });
});
/**
 * THE DENY SIDE IS THE DANGEROUS ONE. Measured on the box: the agent's options were allow-shaped, our fallback
 * picked options[0], and the tool we had just DENIED ran anyway (permission-card-deny-stops-the-tool reported
 * click='clicked visible tool-approval-deny' with output_seen=True). An allow click may fall back to the first
 * option (a person said yes); a deny click may not.
 */
describe('a deny must not fall through to an allow option', () => {
  function allowShapedOnly(sessionId: string, toolCallId: string) {
    return {
      sessionId,
      options: [
        { optionId: 'allow_once', name: 'Allow once' },
        { optionId: 'allow_always', name: 'Always allow' },
      ],
      toolCall: { toolCallId, title: 'developer__shell', rawInput: { command: 'touch /tmp/oops' } },
    } as unknown as RequestPermissionRequest;
  }

  it('answers a deny with no matching option by NOT selecting an allow', async () => {
    const p = requestAcpPermission(allowShapedOnly('session-d1', 'tool-d1'));
    const gen = appliedGeneration();
    expect(resolveAcpPermissionRequest('session-d1', 'tool-d1', gen, 'deny_once')).toBe(true);
    const response = await p;
    // 'cancelled' is the safe answer for a denial we cannot map; 'selected: allow_once' is the bug.
    expect(response.outcome.outcome).toBe('cancelled');
    expect((response.outcome as { optionId?: string }).optionId).not.toBe('allow_once');
    // and the seam says so, because a cancellation is precisely the answer that skips a command while the
    // screen still reads 'answered'.
    const answered =
      acpPermissionLog('tool-d1')
        .map((r) => r.why)
        .find((w) => w.startsWith('answered tool-d1')) || '';
    expect(answered).toContain('sent=CANCELLED');
    expect(answered).toContain('offered=[allow_once/undefined, allow_always/undefined]');
  });

  it('still selects the reject option when the agent does offer one', async () => {
    const req = {
      sessionId: 'session-d2',
      options: [
        { optionId: 'allow_once', name: 'Allow once' },
        { optionId: 'reject_once', name: 'Deny once' },
      ],
      toolCall: { toolCallId: 'tool-d2', title: 'developer__shell', rawInput: {} },
    } as unknown as RequestPermissionRequest;
    const p = requestAcpPermission(req);
    const gen = appliedGeneration();
    expect(resolveAcpPermissionRequest('session-d2', 'tool-d2', gen, 'deny_once')).toBe(true);
    const response = await p;
    expect(response.outcome.outcome).toBe('selected');
    expect((response.outcome as { optionId?: string }).optionId).toBe('reject_once');
  });

  it('and allow keeps its fallback (a yes must not become a no)', async () => {
    const p = requestAcpPermission(allowShapedOnly('session-d3', 'tool-d3'));
    const gen = appliedGeneration();
    expect(resolveAcpPermissionRequest('session-d3', 'tool-d3', gen, 'allow_once')).toBe(true);
    const response = await p;
    expect(response.outcome.outcome).toBe('selected');
  });
  // The seam the box control reads (window.__goosePermissionLog). It is the only thing that tells a press
  // that was refused from a press that was answered and then died on the way out - and on 10.0.0.93 that is
  // literally the difference between three suspected owners of the same symptom. These two arms keep it from
  // rotting into a log that says nothing.
  it('the seam records the two steps a clean answer takes', async () => {
    const p = requestAcpPermission(permissionRequest('seam-1', 'tool-seam-1'));
    const gen = appliedGeneration();
    expect(resolveAcpPermissionRequest('seam-1', 'tool-seam-1', gen, 'allow_once')).toBe(true);
    await p;
    const why = acpPermissionLog('tool-seam-1').map((r) => r.why);
    expect(why.some((w) => w.startsWith('asked tool-seam-1'))).toBe(true);
    expect(why.some((w) => w.startsWith('answered tool-seam-1'))).toBe(true);
    // the response we hand the worker is the whole claim: goose parses the option id STRING
    // (PermissionDecision::from_str(...).unwrap_or(Cancel)), so a cancelled answer skips a command the person
    // approved while every screen on our side still says 'answered'. The seam has to print what was sent.
    const answered = why.find((w) => w.startsWith('answered tool-seam-1')) || '';
    expect(answered).toContain('sent=selected:allow-once');
    expect(answered).toContain('offered=[allow-once/allow_once, reject-once/reject_once]');
    expect(why.some((w) => w.startsWith('store answered tool-seam-1'))).toBe(true);
    expect(why.some((w) => w.startsWith('agent answered tool-seam-1'))).toBe(true);
    expect(why.some((w) => w.startsWith('FAILED'))).toBe(false);
  });

  it('the seam names the step that threw, so an answered press is not mistaken for a delivered one', async () => {
    // The exact shape measured on the box: 'answered' appeared in the log, the card never changed and the
    // tool never ran, because the store call threw into the caller's console.error. Without a named step
    // that log line is worse than no log - it says the click worked.
    vi.mocked(acpChatSessionActions.resolveUserInputRequest).mockImplementationOnce(() => {
      throw new Error('store exploded');
    });
    const p = requestAcpPermission(permissionRequest('seam-2', 'tool-seam-2'));
    const gen = appliedGeneration();
    expect(() => resolveAcpPermissionRequest('seam-2', 'tool-seam-2', gen, 'allow_once')).toThrow(
      'store exploded'
    );
    const why = acpPermissionLog('tool-seam-2').map((r) => r.why);
    expect(why.some((w) => w.startsWith('FAILED store answered tool-seam-2'))).toBe(true);
    expect(why.some((w) => w.startsWith('agent answered tool-seam-2'))).toBe(false);
    // and the promise is still pending: the agent was never told, which is why the tool never ran.
    await expectStillPending(p);
  });
});
