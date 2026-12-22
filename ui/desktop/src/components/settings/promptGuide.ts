/**
 * What each goose prompt is FOR, in one sentence, and whether a template is safe to save.
 *
 * Two small things Shane asked for on the Prompts page (20 Dec):
 *  - 'Used when:' - the list shows names like `session_name` and `permission_judge` and nothing about when
 *    goose reaches for them, so a staff member editing a prompt is guessing which one they are standing on.
 *    A wrong guess here is not cosmetic: saving a broken `system` template changes every future chat.
 *  - validate on Save - the save path today writes whatever is typed (acpSavePrompt writes the file with no
 *    check), so one unbalanced `{{` turns the agent off for everyone using that profile. Catch the shapes
 *    that are certainly broken BEFORE the write, and say why.
 *
 * This lives in its own module, away from the component, so a test can ask the SHIPPING function with known
 * answers (the template rules are the sort of thing that silently passes when they are inlined into JSX).
 * Deliberately conservative: it only refuses what is certainly wrong, because a false refusal teaches people
 * to stop using the page.
 */

/** One line per template name goose ships (crates/goose prompts + our own additions). Keys are matched
 *  case-insensitively and a name we do not know renders nothing rather than a lie. */
const USED_WHEN: Record<string, string> = {
  system:
    'built at the start of EVERY chat - the agent you are talking to. The highest-risk file here.',
  tiny_model_system:
    'on the small fast model, for the quick side jobs (naming a session, judging a tool).',
  session_name: 'once, right after a chat starts, to give it the title you see in the sidebar.',
  subagent_system: "when goose delegates a task to a subagent, as that subagent's system prompt.",
  apps_create: 'when you ask goose to build a new app, to write its HTML/CSS/JS.',
  apps_iterate: 'when you ask goose to improve an existing app, to rewrite it from your feedback.',
  permission_judge:
    'before a tool call, to decide whether it can be allowed without interrupting you.',
  compaction: 'when the conversation gets long and goose has to compress its history.',
  compaction_request: 'as the instruction that asks the model to produce that compressed summary.',
  compaction_summary: 'when reading the summary back into a long conversation.',
  memory_rules:
    "before goose writes a memory - what belongs in user.md and in a chat's memory file.",
};

export function usedWhenFor(name?: string | null): string | null {
  if (!name) return null;
  const key = String(name).trim().toLowerCase();
  return USED_WHEN[key] ?? null;
}

export interface TemplateProblem {
  kind: 'empty' | 'braces' | 'unclosed-block' | 'unknown-variable';
  message: string;
}

/**
 * Is this template saveable? Returns the problems, empty when it is fine.
 *
 * Rules, and why each is here:
 *  - empty: saving an empty `system` prompt would leave the agent with no instructions at all, and it is a
 *    thing people do by accident (select-all, delete, Save).
 *  - unbalanced `{{` / `}}`: Jinja renders these; an unbalanced pair is a render error at CHAT time, which is
 *    the worst moment to discover it (the person sees nothing, the spinner just never ends).
 *  - an unclosed `{% block`: same failure mode.
 *  - NOT checked on purpose: variable names. Goose passes different contexts per template and a false
 *    'unknown variable' would block a legitimate edit.
 */
export function templateProblems(text?: string | null): TemplateProblem[] {
  const raw = String(text ?? '');
  const problems: TemplateProblem[] = [];
  if (!raw.trim()) {
    problems.push({
      kind: 'empty',
      message: 'The template is empty. goose would have no instructions to send.',
    });
    return problems;
  }
  const opens = (raw.match(/\{\{/g) || []).length;
  const closes = (raw.match(/\}\}/g) || []).length;
  if (opens !== closes) {
    problems.push({
      kind: 'braces',
      message: `Unbalanced template braces: ${opens} '{{' and ${closes} '}}'. A template like this fails when a chat starts, not now.`,
    });
  }
  const blockOpens = (raw.match(/\{%/g) || []).length;
  const blockCloses = (raw.match(/%\}/g) || []).length;
  if (blockOpens !== blockCloses) {
    problems.push({
      kind: 'unclosed-block',
      message: `Unbalanced template tags: ${blockOpens} '{%' and ${blockCloses} '%}'.`,
    });
  }
  return problems;
}
