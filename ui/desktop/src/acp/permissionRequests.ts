import type {
  RequestPermissionRequest,
  RequestPermissionResponse,
} from '@agentclientprotocol/sdk/unstable';
import type { Permission } from '../types/permissions';
import { acpChatSessionActions, acpPermissionUserInputRequestId } from './chatSessionStore';
import { uniqueId } from '../lib/uniqueId';
import type { AcpPermissionRequest } from './permissionRequestTypes';

interface PendingPermissionRequest {
  request: RequestPermissionRequest;
  generation: string;
  resolve: (response: RequestPermissionResponse) => void;
}

const pendingRequests = new Map<string, PendingPermissionRequest[]>();

/**
 * Why a click was refused, in the process that decides it. Every `return false` below is a different failure
 * with a different owner (the store, the card, the agent), and on the box all three looked identical: the arm
 * pressed the button, nothing ran, and nothing anywhere said why. Records the ask and each refusal, never the
 * prompt text. Read it from the page with window.__goosePermissionLog().
 */
const PERMISSION_LOG_LIMIT = 80;
const permissionLog: { t: number; why: string }[] = [];

function notePermission(why: string): void {
  try {
    permissionLog.push({ t: Date.now(), why });
    if (permissionLog.length > PERMISSION_LOG_LIMIT)
      permissionLog.splice(0, permissionLog.length - PERMISSION_LOG_LIMIT);
  } catch {
    /* a logging seam must never break the approval path */
  }
}

export function acpPermissionLog(toolCallId?: string): { t: number; why: string }[] {
  const rows = permissionLog.slice(-PERMISSION_LOG_LIMIT);
  if (!toolCallId) return rows;
  return rows.filter((r) => String(r.why).includes(toolCallId));
}

if (typeof window !== 'undefined') {
  (window as unknown as { __goosePermissionLog?: unknown }).__goosePermissionLog = acpPermissionLog;
}

/**
 * A unique id for one permission request. It must NOT be `crypto.randomUUID()` directly: that API exists only
 * in a secure context, and the team web UI is served over plain http://10.0.0.93 - where it threw before the
 * card could render, which is what made the agent's session/request_permission fail with -32603 and left the
 * turn waiting on an approval nobody could give. See lib/uniqueId.ts for the whole account.
 */
export const permissionGenerationId = uniqueId;

export async function requestAcpPermission(
  request: RequestPermissionRequest
): Promise<RequestPermissionResponse> {
  const key = permissionRequestKey(request.sessionId, request.toolCall.toolCallId);
  const generation = permissionGenerationId();

  return new Promise<RequestPermissionResponse>((resolve) => {
    // MEASURED ON THE BOX: the agent asks once and we see TWO writes for the same sessionId+toolCallId (the
    // ACP client re-delivers the request). This used to resolve the earlier copy with outcome:'cancelled' -
    // which tells the worker the human said NO. The person then clicked Allow once, our chatState log said
    // 'answered', and the tool STILL never ran, because the worker had already been handed a cancellation for
    // the request it was waiting on. So a repeat is kept, not cancelled: one click resolves every pending copy
    // of that call with the SAME decision (see resolveAcpPermissionRequest).
    const permissionRequest: AcpPermissionRequest = { generation, request };
    const list = pendingRequests.get(key) ?? [];
    list.push({ ...permissionRequest, resolve });
    pendingRequests.set(key, list);
    notePermission(
      `asked ${request.toolCall.toolCallId} [${String(request.toolCall.title || '').slice(0, 70)}] ` +
        `gen=${String(generation).slice(0, 8)} copies=${list.length}`
    );
    acpChatSessionActions.applyPermissionRequest(permissionRequest);
  });
}

export function resolveAcpPermissionRequest(
  sessionId: string,
  toolCallId: string,
  generation: string | undefined,
  action: Permission
): boolean {
  const key = permissionRequestKey(sessionId, toolCallId);
  const list = pendingRequests.get(key);
  if (!list || !list.length) {
    notePermission(
      `refused ${toolCallId}: nothing pending for that call (clicked gen=${String(generation).slice(0, 8)})`
    );
    return false;
  }
  // The card that was clicked names ONE generation. Because the same call can be pending more than once (the
  // re-delivery above), that one human decision is applied to every pending copy - the worker gets a real
  // answer no matter which copy it is waiting on, and never an accidental 'cancelled'.
  // A card must say WHICH request it is answering; an untagged click is a stale render and is refused (an
  // earlier arm pins this, and it is what stops an old card resolving a newer question).
  if (!generation) {
    notePermission(
      `refused ${toolCallId}: the card carried no generation (pending: ${list.map((p) => String(p.generation).slice(0, 8)).join(',')})`
    );
    return false;
  }
  const hit = list.filter((pending) => pending.generation === generation);
  if (!hit.length) {
    notePermission(
      `refused ${toolCallId}: clicked gen=${String(generation).slice(0, 8)} not pending (pending: ${list.map((p) => String(p.generation).slice(0, 8)).join(',')})`
    );
    return false;
  }
  const response = permissionResponseForAction(hit[0].request, action);
  pendingRequests.delete(key);
  // Print WHAT WE SENT. The worker turns a permission answer into a decision by parsing the option id STRING
  // (crates/goose/src/acp/common.rs: PermissionDecision::from_str(...).unwrap_or(Cancel)), so a response that
  // is a cancellation - or carries an id it never offered - reads as 'no' and the approved command is skipped
  // while every screen on our side says 'answered'. That is the one fact the arms could not see.
  const offered = (hit[0].request.options || []).map((o) => `${o.optionId}/${o.kind}`);
  const sentOutcome = (response as { outcome?: { outcome?: string; optionId?: string } }).outcome;
  notePermission(
    `answered ${toolCallId} ${action}: ${list.length} copy/copies resolved ` +
      `sent=${sentOutcome?.outcome === 'selected' ? 'selected:' + String(sentOutcome?.optionId) : 'CANCELLED'} ` +
      `offered=[${offered.join(', ')}]`
  );
  // Everything below can throw, and the caller's `catch` only does console.error - which on the box meant a
  // press that the seam recorded as 'answered', the card that never changed, and a tool that never ran, with
  // no trace of which of the two steps failed. Record the step and the error, then rethrow so behaviour is
  // unchanged: the receipt still has to come from the component, and an exception still has to propagate.
  try {
    acpChatSessionActions.resolveUserInputRequest(
      sessionId,
      acpPermissionUserInputRequestId(toolCallId)
    );
    notePermission(`store answered ${toolCallId}: the chat is back to streaming`);
  } catch (err) {
    notePermission(`FAILED store answered ${toolCallId}: ${String(err).slice(0, 160)}`);
    throw err;
  }
  try {
    for (const pending of list) {
      pending.resolve(response);
    }
    notePermission(`agent answered ${toolCallId}: the worker has the decision`);
  } catch (err) {
    notePermission(`FAILED agent answered ${toolCallId}: ${String(err).slice(0, 160)}`);
    throw err;
  }
  return true;
}

export function cancelAcpPermissionRequestsForSession(sessionId: string): void {
  for (const [key, list] of pendingRequests) {
    const stillHere = list.filter((pending) => pending.request.sessionId === sessionId);
    if (!stillHere.length) {
      continue;
    }
    pendingRequests.delete(key);
    for (const pending of stillHere) {
      acpChatSessionActions.cancelPermissionRequest(
        sessionId,
        pending.request.toolCall.toolCallId,
        pending.generation
      );
      pending.resolve(cancelledPermissionResponse());
    }
  }
}

function permissionResponseForAction(
  request: RequestPermissionRequest,
  action: Permission
): RequestPermissionResponse {
  if (action === 'cancel') {
    return cancelledPermissionResponse();
  }

  const optionId = permissionOptionIdForAction(request, action);
  if (!optionId) {
    return cancelledPermissionResponse();
  }

  return {
    outcome: {
      outcome: 'selected',
      optionId,
    },
  };
}

function permissionOptionIdForAction(
  request: RequestPermissionRequest,
  action: Permission
): string | undefined {
  const kind = permissionOptionKindForAction(action);
  if (!kind) {
    return undefined;
  }

  const exact = request.options.find((candidate) => candidate.kind === kind);
  if (exact) {
    return exact.optionId;
  }

  // The human CLICKED this button. If the agent offered options without the kind we expect (an older agent,
  // or a tool that only offers one choice), answering 'cancelled' is strictly worse than answering with the
  // option it did offer: we would be telling the worker 'no' on a click that meant 'yes'. Measured on the
  // box: Allow once was clicked, the chat state said answered, and the approved command still never executed
  // - which is the signature of a cancellation going back where a selection should have.
  // Order matters: prefer an option whose id/name reads as the allow we were asked for, then the first one.
  const wantsAllow = kind === 'allow_once' || kind === 'allow_always';
  const words = wantsAllow ? ['allow', 'yes', 'once', 'always'] : ['deny', 'reject', 'no'];
  const byWord = request.options.find((candidate) => {
    const hay = `${candidate.optionId ?? ''} ${candidate.name ?? ''}`.toLowerCase();
    return words.some((w) => hay.includes(w));
  });
  if (byWord) {
    return byWord.optionId;
  }
  // Asymmetric on purpose, and this is the safety-critical half. An ALLOW click with nothing to match may fall
  // back to the first offered option: a person said yes, so 'no' is the worse mistake. A DENY click may NOT:
  // measured on the box, the agent's options were allow-shaped, our fallback chose options[0], and the tool we
  // had just DENIED ran anyway (permission-card-deny-stops-the-tool: click='clicked visible
  // tool-approval-deny', output_seen=True). For a denial with nothing to match, say cancelled - which the
  // agent treats as no-outcome and does not run the tool.
  if (wantsAllow) {
    return request.options[0]?.optionId;
  }
  return undefined;
}

function permissionOptionKindForAction(action: Permission) {
  switch (action) {
    case 'allow_once':
      return 'allow_once';
    case 'always_allow':
      return 'allow_always';
    case 'deny_once':
      return 'reject_once';
    case 'always_deny':
      return 'reject_always';
    case 'cancel':
      return undefined;
  }
}

function cancelledPermissionResponse(): RequestPermissionResponse {
  return {
    outcome: {
      outcome: 'cancelled',
    },
  };
}

function permissionRequestKey(sessionId: string, toolCallId: string): string {
  return `${sessionId}\u0000${toolCallId}`;
}
