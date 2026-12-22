/**
 * The Prompts page's two helpers, with known answers.
 *
 * These are the parts of 'Used when:' and 'validate on Save' that can silently rot: a label that is null for
 * a template goose actually ships, or a validator that lets an unbalanced `{{` through - which is the failure
 * the person only discovers as an endless spinner in a chat that starts AFTER the save. The component renders
 * whatever these return, so the answers are asserted here.
 */
import { describe, expect, it } from 'vitest';
import { templateProblems, usedWhenFor } from '../promptGuide';

describe('prompt guide: used when', () => {
  it('explains the templates goose actually ships', () => {
    for (const name of [
      'system',
      'session_name',
      'permission_judge',
      'subagent_system',
      'apps_create',
      'apps_iterate',
      'tiny_model_system',
    ]) {
      expect(usedWhenFor(name), name).toBeTruthy();
    }
  });

  it('is the right SHAPE of answer for the riskiest one', () => {
    // 'system' is the file that changes every future chat; the label has to say so in words a person acts on
    expect(usedWhenFor('system')).toMatch(/EVERY chat/i);
  });

  it('is case-insensitive and says nothing rather than guessing', () => {
    expect(usedWhenFor('SYSTEM')).toBeTruthy();
    expect(usedWhenFor('a-recipe-prompt-nobody-knows')).toBeNull();
    expect(usedWhenFor(null)).toBeNull();
    expect(usedWhenFor('')).toBeNull();
  });

  it('covers the memory rules prompt, which the memories layer seeds', () => {
    expect(usedWhenFor('memory_rules')).toMatch(/memory/i);
  });
});

describe('prompt guide: validate before save', () => {
  it('accepts a normal template', () => {
    expect(
      templateProblems('You are goose.\n{% for e in extensions %}{{ e }}{% endfor %}')
    ).toEqual([]);
  });

  it('refuses an empty template instead of leaving the agent with no instructions', () => {
    const p = templateProblems('   \n ');
    expect(p.some((x) => x.kind === 'empty')).toBe(true);
    // and it does not pile on other complaints when the whole thing is blank
    expect(p).toHaveLength(1);
  });

  it('catches an unbalanced variable brace', () => {
    const p = templateProblems('hello {{ extensions');
    expect(p.map((x) => x.kind)).toContain('braces');
    expect(p[0].message).toMatch(/chat/i); // says WHEN it would break, not just that it is wrong
  });

  it('catches an unbalanced block tag', () => {
    // '{%' opened, '%}' never closed - the braces themselves are fine so this isolates the block rule
    expect(templateProblems('{% for x in y {{ x }}').map((k) => k.kind)).toContain(
      'unclosed-block'
    );
  });

  it('does NOT invent variable-name errors (a false refusal teaches people to stop using the page)', () => {
    expect(templateProblems('{{ anything_goes_here }} and a name like {{ session_id }}')).toEqual(
      []
    );
  });

  it('treats null and undefined as empty rather than throwing', () => {
    expect(templateProblems(undefined)[0].kind).toBe('empty');
    expect(templateProblems(null)[0].kind).toBe('empty');
  });
});
