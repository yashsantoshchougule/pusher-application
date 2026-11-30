/** Group GoTrue MFA listFactors() responses into verified and unverified TOTP lists. */
export function summarizeMfaFactors(data) {
  const all = Array.isArray(data?.all) ? data.all : [];
  const verified = Array.isArray(data?.totp) && data.totp.length
    ? data.totp.filter(factor => factor?.status === 'verified')
    : all.filter(factor => factor?.factor_type === 'totp' && factor?.status === 'verified');
  const unverified = all.filter(factor => factor?.factor_type === 'totp' && factor?.status !== 'verified');
  return { verified, unverified };
}

/** Remove stale unverified TOTP enrollments before enrolling a fresh authenticator factor. */
export async function enrollCleanTotp(mfaApi) {
  const listed = await mfaApi.listFactors();
  if (listed.error) throw listed.error;
  const { unverified } = summarizeMfaFactors(listed.data);
  for (const stale of unverified) {
    if (!stale?.id) continue;
    const removed = await mfaApi.unenroll({ factorId: stale.id });
    if (removed.error) throw removed.error;
  }
  const enrolled = await mfaApi.enroll({ factorType: 'totp' });
  if (enrolled.error) throw enrolled.error;
  return enrolled.data;
}
