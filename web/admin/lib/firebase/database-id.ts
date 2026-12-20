export function firestoreDatabaseId(projectId: string | undefined): string {
  const configured = process.env.NEXT_PUBLIC_FIRESTORE_DATABASE_ID?.trim();
  if (projectId && projectId !== "based-hardware") {
    return configured || "(default)";
  }
  if (configured === "(default)") {
    throw new Error(
      "Production Firestore requires a named database. Use omi-uc1."
    );
  }
  // ADC may discover the project after initialization. Use the production default in that case.
  return configured || "omi-uc1";
}
