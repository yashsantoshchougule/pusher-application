import { useState } from 'react';

export default function ProfileAvatar({ url, name, className = 'profile-avatar' }) {
  const [failed, setFailed] = useState(false);
  const initials = name.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join('').toUpperCase();
  let safeUrl = null;
  try {
    const candidate = new URL(url);
    if (candidate.protocol === 'https:' && !candidate.username && !candidate.password) safeUrl = candidate.href;
  } catch { /* Use initials. */ }
  return <span className={className} aria-hidden="true">{safeUrl && !failed
    ? <img src={safeUrl} alt="" referrerPolicy="no-referrer" onError={() => setFailed(true)} />
    : initials}</span>;
}
