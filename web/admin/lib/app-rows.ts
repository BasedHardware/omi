type AppFields = {
  capabilities?: unknown;
  persona_prompt?: unknown;
  private_sources?: unknown;
};

/** A persona, whose prompt and description the backend manages. */
export const isPersona = (app: AppFields | null | undefined): boolean =>
  !!app &&
  ((Array.isArray(app.capabilities) && app.capabilities.includes("persona")) ||
    !!app.persona_prompt ||
    !!app.private_sources);

/** An app as staff see it: what its maker wrote, not what the backend manages. */
export function staffAppRow<T extends object>(app: T): Partial<T> {
  if (!isPersona(app)) return app;
  const {
    persona_prompt: _prompt,
    description: _description,
    chat_prompt: _chatPrompt,
    ...rest
  } = app as T & Record<string, unknown>;
  return rest as Partial<T>;
}
