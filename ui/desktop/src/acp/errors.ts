import { RequestError } from '@agentclientprotocol/sdk/unstable';
import { errorMessage } from '../utils/conversionUtils';

export interface AcpCreditsExhaustedError {
  message: string;
  url?: string;
}

const CREDITS_EXHAUSTED_REASON = 'credits_exhausted';
const TURN_FAILED_REASON = 'turn_failed';
const AUTH_REQUIRED_CODE = -32000;

// Kept in sync with RECIPE_PARAMS_CANCELLED_REASON in crates/goose/src/acp/server/recipe.rs.
const RECIPE_PARAMS_CANCELLED_REASON = 'recipe_params_cancelled';

export const RECIPE_PARAMETER_SCOPES_UNSUPPORTED_MESSAGE =
  'The connected Goose server does not support securely scoped deeplink recipe parameters. Update the server and try again.';

export class RecipeParameterScopesUnsupportedError extends Error {
  constructor() {
    super(RECIPE_PARAMETER_SCOPES_UNSUPPORTED_MESSAGE);
    this.name = 'RecipeParameterScopesUnsupportedError';
  }
}

export function isRecipeParameterScopesUnsupported(
  error: unknown
): error is RecipeParameterScopesUnsupportedError {
  return error instanceof RecipeParameterScopesUnsupportedError;
}

export class RecipeDeclinedError extends Error {
  constructor() {
    super('Recipe was not trusted by the user');
    this.name = 'RecipeDeclinedError';
  }
}

export function isRecipeDeclined(error: unknown): error is RecipeDeclinedError {
  return error instanceof RecipeDeclinedError;
}

export function isRecipeParamsCancelled(error: unknown): boolean {
  return asAcpJsonRpcError(error)?.data?.reason === RECIPE_PARAMS_CANCELLED_REASON;
}

export function parseAcpCreditsExhaustedError(error: unknown): AcpCreditsExhaustedError | null {
  const jsonRpcError = asAcpJsonRpcError(error);
  if (jsonRpcError?.data?.reason !== CREDITS_EXHAUSTED_REASON) {
    return null;
  }

  const url = typeof jsonRpcError.data.url === 'string' ? jsonRpcError.data.url : undefined;

  return {
    message: jsonRpcError.message,
    ...(url ? { url } : {}),
  };
}

export function isAcpTurnError(error: unknown): boolean {
  return asAcpJsonRpcError(error)?.data?.reason === TURN_FAILED_REASON;
}

export function formatAcpError(error: unknown): string {
  if (error instanceof RequestError && error.code === AUTH_REQUIRED_CODE) {
    return 'Sign in to your provider, then try again.';
  }
  // A browser fetch that cannot reach the server does not reject with an Error - it rejects with a
  // ProgressEvent, which has no message, so the old path fell through to String(err) and staff were shown
  // "Couldn't start chat  [object Event]" (Shane, 19 Dec, on the web app). An Event is not something a
  // person can act on: name the failure, say what to check, and keep their message.
  if (isTransportFailure(error)) {
    return transportMessage(error);
  }
  const message = errorMessage(error);
  if (!message || message === '[object Event]' || /^\[object /.test(message)) {
    return transportMessage(error);
  }
  return message;
}

/**
 * Did the request fail to reach the server (as opposed to the server answering with an error)?
 * Anything with an Event shape, and the fetch/TypeError network spellings, count. A JSON-RPC error with a
 * real message does NOT - that is the server talking, and its message is worth showing.
 */
export function isTransportFailure(error: unknown): boolean {
  if (typeof Event !== 'undefined' && error instanceof Event) {
    return true;
  }
  if (error instanceof TypeError) {
    return /fetch|network|load failed|terminated/i.test(error.message || '');
  }
  if (!isRecord(error)) {
    return false;
  }
  const type = (error as Record<string, unknown>).type;
  const hasMessage =
    'message' in error && typeof (error as Record<string, unknown>).message === 'string';
  return (
    typeof type === 'string' &&
    ['error', 'timeout', 'offline'].includes(type) &&
    !hasMessage &&
    !('code' in error)
  );
}

export function transportMessage(error: unknown): string {
  const offline =
    typeof navigator !== 'undefined' && (navigator as { onLine?: boolean }).onLine === false;
  if (offline) {
    return 'You appear to be offline - the chat could not reach the box. Reconnect and press send again; your message is still here.';
  }
  void error;
  return 'The box did not answer, so the chat could not start. Check that the gateway is running, then try again - press send once more and your message is still here.';
}

interface AcpJsonRpcError {
  message: string;
  data: Record<string, unknown>;
}

function asAcpJsonRpcError(error: unknown): AcpJsonRpcError | null {
  if (!isRecord(error)) {
    return null;
  }

  const candidate = isRecord(error.error) ? error.error : error;
  if (typeof candidate.message !== 'string' || !isRecord(candidate.data)) {
    return null;
  }

  return {
    message: candidate.message,
    data: candidate.data,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function acpErrorMessage(error: unknown): string | null {
  if (!isRecord(error)) {
    return null;
  }

  const candidate = 'error' in error && isRecord(error.error) ? error.error : error;
  if (!isRecord(candidate)) {
    return null;
  }
  if (typeof candidate.data === 'string') {
    return candidate.data;
  }
  return typeof candidate.message === 'string' ? candidate.message : null;
}

export function normalizeAcpError(error: unknown, fallback: string): Error {
  const message = acpErrorMessage(error);
  if (message) {
    return new Error(message);
  }
  if (error instanceof Error) {
    return error;
  }
  return new Error(fallback);
}
