export async function resetRecoveryPassword(auth, snapshot, password, confirmation) {
  if (password !== confirmation) throw new Error('The passwords do not match.');
  const recovery = snapshot();
  const { data, error } = await auth.getUser();
  if (!recovery.ready || error || data.user?.id !== recovery.userId || snapshot() !== recovery) {
    throw new Error('This reset link has expired. Request a new link.');
  }
  const result = await auth.updateUser({ password });
  if (result.error) throw result.error;
  try {
    const { error: closeError } = await auth.signOut({ scope: 'local' });
    return !closeError;
  } catch {
    return false;
  }
}
