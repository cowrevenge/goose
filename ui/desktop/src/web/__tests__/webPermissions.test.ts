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
// THE MODE IS A SESSION PROPERTY, NOT A CONFIG KEY (measured on the box: writing GOOSE_MODE left every web
// session born 'auto', which answers its own permission request, so no card ever appeared). The only call the
// worker honours is session/set_mode, so the hook has to make it - and these arms are what prove it does.
const agentRequestMock = vi.fn();
let currentChat = '';

vi.mock('../../acp/acpConnection', () => ({
  getAcpClient: async () => ({
    connection: { agent: { request: (m: string, p: unknown) => agentRequestMock(m, p) } },
  }),
}));

vi.mock('../preloadShim', () => ({
  currentChatSessionId: () => currentChat,
}));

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

describe('the mode is put on the SESSION the worker reads', () => {
    beforeEach(() => {
      agentRequestMock.mockReset();
      agentRequestMock.mockResolvedValue({});
      upsertConfigMock.mockResolvedValue(undefined);
      currentChat = '';
      globalThis.localStorage?.clear();
    });

    it('sends session/set_mode with the mode the person chose', async () => {
      const { makePermissionHook, resetWebPermissionsForTests } = await import('../webPermissions');
      resetWebPermissionsForTests();
      const out = await makePermissionHook().setMode('approve', 'sess-9');
      expect(upsertConfigMock).toHaveBeenCalledWith('GOOSE_MODE', 'approve', false);
      const [method, params] = agentRequestMock.mock.calls[0] ?? [];
      expect(String(method)).toContain('session/set_mode');
      expect(params).toEqual({ sessionId: 'sess-9', modeId: 'approve' });
      expect(out).toContain('session/set_mode approve');
    });

    it('the per-turn helper does not re-tell a session it already told (it runs on EVERY prompt)', async () => {
      // Dedupe lives in ensureWebSessionMode because webSubmit calls it before every message; an explicit
      // setMode() is a person clicking, and approve -> smart_approve -> approve in one chat must all land.
      const { makePermissionHook, ensureWebSessionMode, resetWebPermissionsForTests } =
        await import('../webPermissions');
      resetWebPermissionsForTests();
      globalThis.localStorage?.setItem('cowweb:gooseMode', 'approve');
      currentChat = 'sess-dup';
      await ensureWebSessionMode();
      const before = agentRequestMock.mock.calls.length;
      const second = await ensureWebSessionMode();
      expect(agentRequestMock.mock.calls.length).toBe(before);
      expect(second).toContain('already approve');
      // and an explicit click still goes through, even for the same chat and the same mode
      await makePermissionHook().setMode('approve', 'sess-dup');
      expect(agentRequestMock.mock.calls.length).toBe(before + 1);
    });

    it('says so when there is no session to tell, and still writes the config', async () => {
      const { makePermissionHook, resetWebPermissionsForTests } = await import('../webPermissions');
      resetWebPermissionsForTests();
      const out = await makePermissionHook().setMode('approve');
      expect(agentRequestMock).not.toHaveBeenCalled();
      expect(upsertConfigMock).toHaveBeenCalled();
      expect(out).toContain('no session to tell');
    });

    it('remembers the choice across a reload (localStorage), so a new chat is not silently auto', async () => {
      const { makePermissionHook, resetWebPermissionsForTests } = await import('../webPermissions');
      resetWebPermissionsForTests();
      await makePermissionHook().setMode('smart_approve', 'sess-mem');
      expect(globalThis.localStorage?.getItem('cowweb:gooseMode')).toBe('smart_approve');
      resetWebPermissionsForTests();               // as if the page were reloaded
      currentChat = 'sess-fresh';
      agentRequestMock.mockClear();                // the arm is about the call AFTER the reload
      const { ensureWebSessionMode } = await import('../webPermissions');
      await ensureWebSessionMode();
      const [, params] = agentRequestMock.mock.calls[0] ?? [];
      expect(params).toEqual({ sessionId: 'sess-fresh', modeId: 'smart_approve' });
    });

    it('does NOT spend a round trip for the mode the worker already defaults to', async () => {
      const { resetWebPermissionsForTests, ensureWebSessionMode } = await import('../webPermissions');
      resetWebPermissionsForTests();
      globalThis.localStorage?.removeItem('cowweb:gooseMode');
      const out = await ensureWebSessionMode('sess-default');
      expect(agentRequestMock).not.toHaveBeenCalled();
      expect(out).toContain('default auto');
    });

    it('reports a refusal instead of throwing when the worker rejects the mode', async () => {
      const { makePermissionHook, resetWebPermissionsForTests } = await import('../webPermissions');
      resetWebPermissionsForTests();
      agentRequestMock.mockRejectedValue(new Error('mode not offered'));
      const out = await makePermissionHook().setMode('approve', 'sess-bad');
      expect(out).toContain('ok: GOOSE_MODE=approve');    // the config write did land
      expect(out).toContain('set_mode failed');           // and the half that failed says so
      expect(out).toContain('mode not offered');
    });
  });
});
