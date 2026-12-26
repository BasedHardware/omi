type AppFields = {
  capabilities?: unknown;
  category?: unknown;
  connected_accounts?: unknown;
  persona_prompt?: unknown;
  private_sources?: unknown;
};

/**
 * A persona, whose prompt and description the backend manages. The lists carry
 * neither its prompt nor its sources, and an older one may lack the capability.
 */
export const isPersona = (app: AppFields | null | undefined): boolean =>
  !!app &&
  ((Array.isArray(app.capabilities) && app.capabilities.includes("persona")) ||
    app.category === "personality-emulation" ||
    (Array.isArray(app.connected_accounts) &&
      app.connected_accounts.length > 0) ||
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
