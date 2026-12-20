/**
 * The permission hook a browser control uses to put a tool into ask_before before it can prove the card.
 * These arms are about the HOOK's contract (what it forwards, what it refuses), because the card's own
 * behaviour is asserted in src/components/ToolApprovalButtons.test.tsx and pressed against a real model in
 * cow/web/prove_desktop.py. What could silently rot here is the fail-closed gate: a level the worker does
 * not recognise must never leave the page, or an arm that says 'the card never appeared' would be a lie
 * about our own call.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const setToolPermissionsMock = vi.fn();
const listToolsMock = vi.fn();
const upsertConfigMock = vi.fn();

vi.mock('../../acp/permissions', () => ({
  setToolPermissions: (entries: unknown) => setToolPermissionsMock(entries),
  listTools: (sessionId: string, extensionName?: string) =>
    listToolsMock(sessionId, extensionName),
}));

// GOOSE_MODE decides whether the worker ASKS at all (auto answers its own permission request), so the hook
// has to write it - and it must write it the way Settings does, through the same acp/config call, or the arm
// would prove the card works while the product's own settings path is what actually changed it.
vi.mock('../../acp/config', () => ({
  acpUpsertConfig: (key: string, value: unknown, isSecret: boolean) =>
    upsertConfigMock(key, value, isSecret),
}));

import { makePermissionHook } from '../webPermissions';

describe('web permission hook', () => {
  beforeEach(() => {
    setToolPermissionsMock.mockReset();
    listToolsMock.mockReset();
    upsertConfigMock.mockReset();
  });
  afterEach(() => vi.clearAllMocks());

  it('forwards exactly the entry shape goose expects', async () => {
    setToolPermissionsMock.mockResolvedValue(undefined);
    const out = await makePermissionHook().set('developer__shell', 'ask_before');
    expect(setToolPermissionsMock).toHaveBeenCalledWith([
      { toolName: 'developer__shell', permission: 'ask_before' },
    ]);
    expect(out).toContain('ok');
  });

  it('refuses a level the worker would silently ignore, and sends nothing', async () => {
    const out = await makePermissionHook().set('developer__shell', 'always');
    expect(setToolPermissionsMock).not.toHaveBeenCalled();
    expect(out).toContain('rejected');
    expect(out).toContain('ask_before'); // the message says what is allowed
  });

  it('refuses an empty tool name (a typo would set a rule for nothing)', async () => {
    const out = await makePermissionHook().set('   ', 'always_allow');
    expect(setToolPermissionsMock).not.toHaveBeenCalled();
    expect(out).toContain('rejected');
  });

  it('accepts all three levels goose recognises', async () => {
    setToolPermissionsMock.mockResolvedValue(undefined);
    for (const level of ['always_allow', 'ask_before', 'never_allow']) {
      const out = await makePermissionHook().set('t', level);
      expect(out).toContain('ok');
    }
    expect(setToolPermissionsMock).toHaveBeenCalledTimes(3);
  });

  it('reports a transport failure instead of throwing at the caller', async () => {
    setToolPermissionsMock.mockRejectedValue(new Error('socket closed'));
    const out = await makePermissionHook().set('t', 'ask_before');
    expect(out).toContain('failed');
    expect(out).toContain('socket closed');
  });

  it('lists what the worker believes, with a null for a tool with no rule', async () => {
    listToolsMock.mockResolvedValue([
      { name: 'developer__shell', permission: 'ask_before' },
      { name: 'developer__read', permission: null },
    ]);
    const raw = await makePermissionHook().list('session-1', 'developer');
    expect(listToolsMock).toHaveBeenCalledWith('session-1', 'developer');
    expect(JSON.parse(raw)).toEqual([
      { name: 'developer__shell', permission: 'ask_before' },
      { name: 'developer__read', permission: null },
    ]);
  });

  it('sets the approval mode through the SAME call Settings uses', async () => {
    upsertConfigMock.mockResolvedValue(undefined);
    const out = await makePermissionHook().setMode('approve');
    expect(upsertConfigMock).toHaveBeenCalledWith('GOOSE_MODE', 'approve', false);
    expect(out).toContain('ok');
  });

  it('refuses a mode goose would not recognise, and writes nothing', async () => {
    const out = await makePermissionHook().setMode('turbo');
    expect(upsertConfigMock).not.toHaveBeenCalled();
    expect(out).toContain('rejected');
    expect(out).toContain('smart_approve');
  });

  it('installs as one named global so a control has one way in', async () => {
    const { installWebPermissions } = await import('../webPermissions');
    installWebPermissions();
    const hook = (globalThis as Record<string, unknown>).__gooseWebPermissions as {
      set: (a: string, b: string) => Promise<string>;
      setMode: (m: string) => Promise<string>;
    };
    setToolPermissionsMock.mockResolvedValue(undefined);
    upsertConfigMock.mockResolvedValue(undefined);
    expect(typeof hook.set).toBe('function');
    expect(typeof hook.setMode).toBe('function');
    expect(await hook.set('t', 'never_allow')).toContain('ok');
    expect(await hook.setMode('auto')).toContain('ok');
  });
});
