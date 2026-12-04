export const DEMO_PULSE_MS = 1200;
export const MAX_SIGNALS = 80;

const text = (value, fallback) => String(value || '').trim().slice(0, 120) || fallback;

export function pulseDuration(signal = {}) {
  const n = Number(signal.timer_ms ?? signal.timerMs ?? signal.pulse_ms ?? signal.pulseMs);
  return Number.isFinite(n) && n > 0 ? Math.max(100, Math.min(30000, Math.round(n))) : DEMO_PULSE_MS;
}

export function signalsFromSpec(spec) {
  if (!spec || typeof spec !== 'object') return [];
  const types = spec.types && typeof spec.types === 'object' ? spec.types : {};
  const signals = [];
  const add = (id, label, address, direction, timerMs) => {
    if (signals.length >= MAX_SIGNALS) return;
    signals.push({ id: text(id, `signal-${signals.length + 1}`), label: text(label, 'Сигнал'),
      address: text(address, 'адрес не задан'), direction, durationMs: pulseDuration({ timerMs }),
      timed: Number.isFinite(Number(timerMs)) && Number(timerMs) > 0 });
  };
  for (const mechanism of Array.isArray(spec.mechanisms) ? spec.mechanisms : []) {
    if (!mechanism || typeof mechanism !== 'object') continue;
    const kind = types[mechanism.type] || {};
    const title = text(mechanism.title || mechanism.id, 'Механизм');
    for (const [key, address] of Object.entries(mechanism.out || {})) {
      const names = Array.isArray(kind.out) ? kind.out : [];
      const label = names.includes(key) ? `${title} · ${key}` : `${title} · ${key}`;
      add(`${mechanism.id || title}-out-${key}`, label, address, 'out', mechanism.timer_ms || mechanism.pulse_ms);
    }
    for (const [key, address] of Object.entries(mechanism.in || {})) {
      add(`${mechanism.id || title}-in-${key}`, `${title} · ${key}`, address, 'in', mechanism.timer_ms || mechanism.pulse_ms);
    }
  }
  for (const signal of Array.isArray(spec.signals) ? spec.signals : []) {
    if (!signal || typeof signal !== 'object') continue;
    add(signal.id, signal.title || signal.id, signal.channel || signal.address, signal.dir, signal.timer_ms || signal.pulse_ms);
  }
  return signals;
}

export function normalizeSignalMap(value) {
  if (!value || typeof value !== 'object' || value.version !== 1 || !Array.isArray(value.signals)) {
    throw new Error('Ожидается карта сигналов version 1 со списком signals');
  }
  const rows = value.signals.slice(0, MAX_SIGNALS).map((signal, i) => {
    if (!signal || typeof signal !== 'object') return null;
    return { id: text(signal.id, `signal-${i + 1}`), label: text(signal.label || signal.title, `Сигнал ${i + 1}`),
      address: text(signal.address || signal.channel, 'адрес не задан'), direction: signal.direction === 'in' ? 'in' : 'out',
      durationMs: pulseDuration(signal), timed: Number.isFinite(Number(signal.timer_ms ?? signal.timerMs))
        && Number(signal.timer_ms ?? signal.timerMs) > 0 };
  }).filter(Boolean);
  return { plc: text(value.plc, 'ПЛК'), controller: text(value.controller, 'Контроллер'),
    hmi: text(value.hmi, 'HMI'), protocol: text(value.protocol, 'не задан'), signals: rows };
}
