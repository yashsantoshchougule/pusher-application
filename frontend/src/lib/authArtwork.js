const DAY_MINUTES = 1440;
const NIGHT_START_MINUTES = 20 * 60;
const DAY_OFFSET = DAY_MINUTES - NIGHT_START_MINUTES;

const ARTWORK_WINDOWS = [
  { start: 0, end: 540, base: 77, count: 24, phase: 'Night' },
  { start: 540, end: 960, base: 1, count: 25, phase: 'Morning' },
  { start: 960, end: 1260, base: 26, count: 23, phase: 'Afternoon' },
  { start: 1260, end: 1440, base: 49, count: 28, phase: 'Evening' },
];

/** Select the 1..100 time-lapse artwork frame matching local clock phase. */
export function authArtworkFrame(date = new Date()) {
  const target = date instanceof Date && !Number.isNaN(date.getTime()) ? date : new Date();
  const minute = target.getHours() * 60 + target.getMinutes();
  const shifted = (minute + DAY_OFFSET) % DAY_MINUTES;
  const windowSpec = ARTWORK_WINDOWS.find(w => shifted >= w.start && shifted < w.end) || ARTWORK_WINDOWS[0];
  const elapsed = shifted - windowSpec.start;
  const duration = windowSpec.end - windowSpec.start;
  const offset = Math.min(windowSpec.count - 1, Math.floor((elapsed / duration) * windowSpec.count));
  const frame = windowSpec.base + offset;
  return {
    frame,
    phase: windowSpec.phase,
    src: `/auth-art/${String(frame).padStart(3, '0')}.webp`,
  };
}

/** Resolve only the time-lapse image URL for the auth artwork slot. */
export function authArtworkPath(date = new Date()) {
  return authArtworkFrame(date).src;
}
