---
name: skill-author
description: >-
  Use when creating a new agent skill or revising an existing one (user-level
  or project-level). Covers pre-authoring scope alignment, cross-harness
  configuration, and writing principles.
---

# Create Skill

A skill is a concise guide that equips a capable model with domain context, conventions, and helper tools for a recurring class of tasks. Write skills in **English** by default unless the user specifies another language.

## 1. Align on Scope Before Writing

Before drafting files, confirm the skill's scope with the user. Settling the interface, trigger boundaries, and packaging up front avoids rework and surfaces design preferences early.

Align on the following items (folding in anything the user has already specified):

- **Name**: lowercase, hyphenated identifier matching the skill directory.
- **Drafted `description`**: the trigger summary models read before activating the skill; it should make clear what the skill covers and when it applies.
- **Scripts**: whether the skill will include helper scripts, and if so, the planned language (`bash`, `python`, `javascript`, or `TBD` / depends on the situation when not yet decided).
- **Invocation type**: `normal` (model-discoverable from its `description`) or `user-only` (invoked explicitly by the user).
- **Placement** (when not already clear): user-level shared skill vs. project-level skill.

Once aligned, proceed to authoring.

## 2. Writing Principles

### Write Like a Textbook, Not an Assembly-Line Manual

Assume the reader is an advanced model with strong comprehension and judgment.

- Lead with high-level principles, mental models, and the reasoning behind them so the agent can handle edge cases sensibly.
- When bundling scripts, references, or workflows, explain what each tool or stage is *for* and what guarantees it provides, rather than scripting every step for blind compliance.
- Leave room for judgment so the agent can adapt the approach to the situation at hand.

### Positive Framing (The White-Elephant Principle)

Language models allocate attention to whatever is emphasized in context. Describing an undesired behavior at length often keeps that behavior salient.

- Focus instructions on **what to do** and why it works.
- Use counter-examples only as brief, secondary clarification attached to a positive guideline.
- **Exception—counteracting existing bias**: Explicit negative framing and contrast are appropriate when intentionally overriding a tendency already present in the model's defaults or injected elsewhere in the context (for instance, countering a model's habitual lecturing tone or overriding a harness's default instruction to ask permission before delegating to subagents).

### Keep Examples Generic

Prefer abstract, illustrative examples over concrete past cases. Real cases merit careful consideration before inclusion for two reasons:

- **Privacy**: specific names, paths, emails, hosts, or project artifacts can inadvertently expose information the user prefers to keep private.
- **Anchoring**: concrete cases can nudge the agent toward reproducing a pre-baked answer from the example rather than thinking through the current task independently.

## 3. Structure and Cross-Harness Configuration

### Directory Layout

Keep `SKILL.md` focused and readable, as it loads into context whenever the skill activates. Place bulky reference material in `references/` and executable helpers in `scripts/`, linking to them from `SKILL.md` so the agent reads or runs them only when needed.

### `user-only` Skills Across Harnesses

Because user-level skills are shared across harnesses, configure `user-only` invocation for all harnesses together:

1. In `SKILL.md` YAML frontmatter (Claude Code and Antigravity):

   ```yaml
   disable-model-invocation: true
   ```

2. In `agents/openai.yaml` within the skill directory (Codex):

   ```yaml
   policy:
     allow_implicit_invocation: false
   ```

Normal skills omit both settings so implicit discovery remains enabled.

