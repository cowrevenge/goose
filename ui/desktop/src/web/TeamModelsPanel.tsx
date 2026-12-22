/**
 * Settings > Models for the team web build.
 *
 * Desktop's Models page manages provider sign-ins (Anthropic/OpenAI/GitHub Copilot...) held on THIS
 * machine. Staff in a browser have none of those: the models they can use are OUR profiles, listed in
 * profiles.yaml on the sg.gs server, and what each one means is decided server-side - gateway.py starts
 * one `goose serve` worker per profile with that profile's OPENAI_HOST/GOOSE_MODEL. So this panel edits
 * that catalogue, through the backend, and the browser still never speaks to a model server itself.
 *
 * It reads/writes GET + POST /api/admin/profiles (cow/web/backend.py), which rewrites the YAML on the
 * box (with a .bak) and reloads it in place; the gateway re-reads the file when its mtime moves, so an
 * edit here is what the NEXT message uses. Prove arms for those endpoints live in prove_backend.py and
 * the panel is exercised end to end by prove_desktop.py (`settings-models-*` arms).
 *
 * TODO(shane): once the sggs Keycloak realm is the login, gate this on a group (e.g. 'goose-admins')
 * instead of the server-wide switch. Until then backend.py serves it only while GOOSE_WEB_ADMIN_MODELS=1
 * (the box default; the whole app is LAN-only), and the POST still requires a signed-in user.
 */
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { LoaderCircle, Plus, Trash2 } from 'lucide-react';
import { Button } from '../components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Input } from '../components/ui/input';
import { Switch } from '../components/ui/switch';
import { defineMessages, useIntl } from '../i18n';
import { cn } from '../utils';

const i18n = defineMessages({
  title: { id: 'settings.webModels.title', defaultMessage: 'Models' },
  description: {
    id: 'settings.webModels.description',
    defaultMessage:
      'The models your team can pick in the composer. Each one runs on our own GPU hosts; a message starts on the profile you choose and stays there until it finishes.',
  },
  add: { id: 'settings.webModels.add', defaultMessage: 'Add model' },
  save: { id: 'settings.webModels.save', defaultMessage: 'Save changes' },
  saving: { id: 'settings.webModels.saving', defaultMessage: 'Saving...' },
  saved: { id: 'settings.webModels.saved', defaultMessage: 'Saved' },
  remove: { id: 'settings.webModels.remove', defaultMessage: 'Remove' },
  makeDefault: { id: 'settings.webModels.makeDefault', defaultMessage: 'Default' },
  loading: { id: 'settings.webModels.loading', defaultMessage: 'Loading models...' },
  empty: { id: 'settings.webModels.empty', defaultMessage: 'No models yet - add one.' },
  thinking: { id: 'settings.webModels.thinking', defaultMessage: 'Thinking' },
  effort: { id: 'settings.webModels.effort', defaultMessage: 'Effort' },
  effortAuto: { id: 'settings.webModels.effortAuto', defaultMessage: 'Auto' },
  effort_off: { id: 'settings.webModels.effortOff', defaultMessage: 'Off' },
  effort_low: { id: 'settings.webModels.effortLow', defaultMessage: 'Low' },
  effort_medium: { id: 'settings.webModels.effortMedium', defaultMessage: 'Medium' },
  effort_high: { id: 'settings.webModels.effortHigh', defaultMessage: 'High' },
  thinkingHint: {
    id: 'settings.webModels.thinkingHint',
    defaultMessage: 'Send the model reasoning tokens with each message',
  },
  name: { id: 'settings.webModels.name', defaultMessage: 'Name' },
  label: { id: 'settings.webModels.label', defaultMessage: 'Shown as' },
  hint: { id: 'settings.webModels.hint', defaultMessage: 'Hint' },
  host: { id: 'settings.webModels.host', defaultMessage: 'Server (OpenAI-compatible)' },
  model: { id: 'settings.webModels.model', defaultMessage: 'Model id' },
  context: { id: 'settings.webModels.context', defaultMessage: 'Context (tokens)' },
  concurrency: { id: 'settings.webModels.concurrency', defaultMessage: 'Max concurrent' },
  offline: { id: 'settings.webModels.offline', defaultMessage: 'not reachable right now' },
  denied: {
    id: 'settings.webModels.denied',
    defaultMessage: 'Editing is disabled on this server (GOOSE_WEB_ADMIN_MODELS=0).',
  },
});

interface Row {
  name: string;
  hint?: string;
  host: string;
  model: string;
  context?: number | string;
  thinking?: string;
  /** the level the composer's Thinking chip starts on for this profile; blank = derive from thinking */
  effort?: string;
  max_concurrency?: number | string;
  available?: boolean;
  reason?: string | null;
}

const blank = (): Row => ({
  name: '',
  hint: '',
  host: 'http://',
  model: '',
  context: '',
  thinking: 'on',
  effort: '',
  max_concurrency: '',
});

/**
 * profiles.yaml spells thinking unquoted, and YAML reads `thinking: off` as the BOOLEAN False, so this
 * accepts both spellings. Without it the Switch showed Flash (thinking off) as ON, because
 * `false !== 'off'` is true - a wrong toggle on the one control the brief asks staff to trust.
 */
const thinkingOff = (v: unknown): boolean =>
  v === false ||
  (typeof v === 'string' && ['off', 'false', 'no', '0'].includes(v.trim().toLowerCase()));

export function TeamModelsPanel() {
  const intl = useIntl();
  const [rows, setRows] = useState<Row[]>([]);
  const [defaultName, setDefaultName] = useState('');
  const [canEdit, setCanEdit] = useState(true);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedAt, setSavedAt] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetch('/api/admin/profiles', { credentials: 'same-origin' });
      if (res.status === 403 || res.status === 404) {
        setCanEdit(false);
        setError(intl.formatMessage(i18n.denied));
        return;
      }
      if (!res.ok) {
        setError(`could not read models (${res.status})`);
        return;
      }
      const data = (await res.json()) as {
        profiles?: Row[];
        default?: string;
        can_edit?: boolean;
      };
      setRows(Array.isArray(data.profiles) ? data.profiles : []);
      setDefaultName(data.default || '');
      setCanEdit(data.can_edit !== false);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not read models');
    } finally {
      setLoading(false);
    }
  }, [intl]);

  useEffect(() => {
    void load();
  }, [load]);

  const patch = (i: number, field: keyof Row, value: string | number) => {
    setRows((prev) => prev.map((r, j) => (j === i ? { ...r, [field]: value } : r)));
    setSavedAt(null);
  };

  const addRow = () => {
    setRows((prev) => [...prev, blank()]);
    setSavedAt(null);
  };

  const removeRow = (i: number) => {
    setRows((prev) => prev.filter((_, j) => j !== i));
    setSavedAt(null);
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await fetch('/api/admin/profiles', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          profiles: rows.map((r) => ({
            name: String(r.name || '').trim(),
            hint: r.hint || '',
            host: String(r.host || '').trim(),
            model: String(r.model || '').trim(),
            ...(r.context !== '' && r.context != null ? { context: Number(r.context) } : {}),
            thinking: thinkingOff(r.thinking) ? 'off' : 'on',
            ...(r.effort ? { effort: String(r.effort) } : {}),
            ...(r.max_concurrency !== '' && r.max_concurrency != null
              ? { max_concurrency: Number(r.max_concurrency) }
              : {}),
          })),
          default: defaultName,
        }),
      });
      const data = (await res.json().catch(() => ({}))) as {
        error?: string;
        errors?: string[];
        profiles?: Row[];
        default?: string;
      };
      if (!res.ok) {
        setError(
          [data.error, ...(data.errors || [])].filter(Boolean).join(' · ') ||
            `save failed (${res.status})`
        );
        return;
      }
      // Re-read rather than trust the echo: the server is the authority on what it accepted,
      // and it also re-probes each host so the availability dot is not stale.
      await load();
      setSavedAt(new Date().toLocaleTimeString());
    } catch (e) {
      setError(e instanceof Error ? e.message : 'save failed');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4 pb-8" data-testid="team-models-panel">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-4">
          <div className="space-y-1">
            <CardTitle className="text-base">{intl.formatMessage(i18n.title)}</CardTitle>
            <p className="text-sm text-text-secondary">{intl.formatMessage(i18n.description)}</p>
          </div>
          <div className="flex flex-shrink-0 items-center gap-2">
            {savedAt && !saving ? (
              <span className="text-xs text-text-secondary" data-testid="team-models-saved">
                {intl.formatMessage(i18n.saved)} {savedAt}
              </span>
            ) : null}
            {canEdit ? (
              <>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={addRow}
                  disabled={saving}
                  data-testid="team-model-add"
                  className="gap-1.5"
                >
                  <Plus className="h-4 w-4" />
                  {intl.formatMessage(i18n.add)}
                </Button>
                <Button
                  size="sm"
                  onClick={() => void save()}
                  disabled={saving || loading || rows.length === 0}
                  data-testid="team-model-save"
                  className="gap-1.5"
                >
                  {saving ? <LoaderCircle className="h-4 w-4 animate-spin" /> : null}
                  {saving ? intl.formatMessage(i18n.saving) : intl.formatMessage(i18n.save)}
                </Button>
              </>
            ) : null}
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {loading ? (
            <p className="text-sm text-text-secondary">{intl.formatMessage(i18n.loading)}</p>
          ) : rows.length === 0 ? (
            <p className="text-sm text-text-secondary">{intl.formatMessage(i18n.empty)}</p>
          ) : (
            rows.map((r, i) => (
              <div
                key={`${r.name || 'row'}-${i}`}
                data-testid={`team-model-row-${r.name || i}`}
                className={cn(
                  'rounded-lg border border-border-primary bg-background-secondary/40 p-4',
                  r.available === false && 'opacity-80'
                )}
              >
                <div className="mb-3 flex items-center gap-3">
                  <span className="truncate text-sm font-medium text-text-primary">
                    {r.name ? `sg.gs/${r.model || r.name}` : intl.formatMessage(i18n.add)}
                  </span>
                  {r.available === false ? (
                    <span className="truncate text-xs text-danger/80" title={r.reason || ''}>
                      {intl.formatMessage(i18n.offline)}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => setDefaultName(r.name)}
                    disabled={saving || !r.name}
                    data-testid={`team-model-default-${r.name || i}`}
                    className={cn(
                      'ml-auto rounded-full border px-2.5 py-0.5 text-xs transition-colors',
                      r.name === defaultName
                        ? 'border-border-primary bg-background-tertiary text-text-primary'
                        : 'border-transparent text-text-secondary hover:bg-background-tertiary/60'
                    )}
                  >
                    {intl.formatMessage(i18n.makeDefault)}
                  </button>
                  {canEdit ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => removeRow(i)}
                      disabled={saving}
                      data-testid={`team-model-remove-${r.name || i}`}
                      title={intl.formatMessage(i18n.remove)}
                      className="h-7 w-7 p-0 text-text-secondary hover:text-error"
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  ) : null}
                </div>
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <Field label={intl.formatMessage(i18n.name)}>
                    <Input
                      value={r.name}
                      onChange={(e) => patch(i, 'name', e.target.value)}
                      disabled={saving || !canEdit}
                      data-testid={`team-model-field-${r.name || i}-name`}
                      className="h-8 text-sm"
                    />
                  </Field>
                  <Field label={intl.formatMessage(i18n.hint)}>
                    <Input
                      value={r.hint || ''}
                      onChange={(e) => patch(i, 'hint', e.target.value)}
                      disabled={saving || !canEdit}
                      className="h-8 text-sm"
                    />
                  </Field>
                  <Field label={intl.formatMessage(i18n.host)}>
                    <Input
                      value={r.host}
                      onChange={(e) => patch(i, 'host', e.target.value)}
                      disabled={saving || !canEdit}
                      data-testid={`team-model-field-${r.name || i}-host`}
                      className="h-8 text-sm"
                      placeholder="http://10.0.0.1:8000"
                    />
                  </Field>
                  <Field label={intl.formatMessage(i18n.model)}>
                    <Input
                      value={r.model}
                      onChange={(e) => patch(i, 'model', e.target.value)}
                      disabled={saving || !canEdit}
                      data-testid={`team-model-field-${r.name || i}-model`}
                      className="h-8 text-sm"
                      placeholder="qwen4-35b-a3b"
                    />
                  </Field>
                  <Field label={intl.formatMessage(i18n.context)}>
                    <Input
                      type="number"
                      value={r.context ?? ''}
                      onChange={(e) => patch(i, 'context', e.target.value)}
                      disabled={saving || !canEdit}
                      className="h-8 text-sm"
                      placeholder="262144"
                    />
                  </Field>
                  <Field label={intl.formatMessage(i18n.concurrency)}>
                    <Input
                      type="number"
                      value={r.max_concurrency ?? ''}
                      onChange={(e) => patch(i, 'max_concurrency', e.target.value)}
                      disabled={saving || !canEdit}
                      className="h-8 text-sm"
                      placeholder="4"
                    />
                  </Field>
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <span className="text-xs text-text-secondary">
                    {intl.formatMessage(i18n.thinking)}
                  </span>
                  <Switch
                    checked={!thinkingOff(r.thinking)}
                    onCheckedChange={(v: boolean) => patch(i, 'thinking', v ? 'on' : 'off')}
                    disabled={saving || !canEdit}
                    data-testid={`team-model-thinking-${r.name || i}`}
                    id={`team-model-thinking-${i}`}
                    /* Desktop's own second Switch variant. The default one paints the track and the
                       thumb with the SAME token (background-primary), so in the dark theme a checked
                       switch is indistinguishable from an unchecked one - the arm read aria-checked
                       true for Fast while the screenshot showed no visible thumb. 'mono' is Desktop's
                       visible pair (white track / black thumb in dark), so staff can read the state. */
                    variant="mono"
                  />
                  <span className="text-xs text-text-secondary">
                    {intl.formatMessage(i18n.thinkingHint)}
                  </span>
                  {/* The level the composer's Thinking chip starts on. It lives here, next to the flag
                      that decides it, because the two disagreeing on screen is what made Shane ask
                      'which one is wrong'. Empty = derive from Thinking. */}
                  <span className="ml-2 text-xs text-text-secondary">
                    {intl.formatMessage(i18n.effort)}
                  </span>
                  {(['', 'off', 'low', 'medium', 'high'] as const).map((e) => (
                    <button
                      key={e || 'auto'}
                      type="button"
                      disabled={saving || !canEdit}
                      data-testid={`team-model-effort-${r.name || i}-${e || 'auto'}`}
                      onClick={() => patch(i, 'effort', e)}
                      className={cn(
                        'rounded-full border px-2 py-0.5 text-[11px] transition-colors',
                        String(r.effort || '') === e
                          ? 'border-border-primary bg-background-tertiary text-text-primary'
                          : 'border-transparent text-text-secondary hover:bg-background-tertiary/60'
                      )}
                    >
                      {e
                        ? intl.formatMessage(i18n[`effort_${e}` as 'effort_off'])
                        : intl.formatMessage(i18n.effortAuto)}
                    </button>
                  ))}
                </div>
              </div>
            ))
          )}
          {error ? (
            <p className="text-sm text-danger" data-testid="team-models-error">
              {error}
            </p>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1">
      <span className="text-xs text-text-secondary">{label}</span>
      {children}
    </label>
  );
}

export default TeamModelsPanel;
