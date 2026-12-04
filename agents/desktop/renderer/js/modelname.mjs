// «Модель» в окне: Hermes называет только уровень SYSAI — «Custom endpoint · sysai/strong», и по нему не понять,
// какая LLM работает (просьба владельца 04.12). Уровень → настоящая модель знает SYSAI (/v1/models: model у каждого
// уровня, served — какая ответила последней). Здесь — только подпись из этих данных. Без DOM: проверяет юнит-тест.

export const TIER_RU = { cheap: 'Быстрая', mid: 'Средняя', strong: 'Сильная', vision: 'Зрение', auto: 'Авто', main: 'Основная' };

// the tier out of whatever Hermes calls the option: «sysai/strong», «Custom endpoint · sysai/strong», «strong»
export function tierOf(value) {
  const s = String(value || '').toLowerCase();
  const m = /sysai\/([a-z_]+)/.exec(s);
  if (m) return m[1];
  return TIER_RU[s] ? s : '';
}

// «anthropic/claude-sonnet-4.5» → «Claude Sonnet 4.5», «google/gemini-3.8-flash» → «Gemini 3.8 Flash»,
// «openai/gpt-6.1-terra» → «GPT 6.1 Terra»
export function shortModel(id) {
  let s = String(id || '').trim();
  if (!s) return '';
  s = s.split('/').pop().replace(/:.*$/, '');
  return s.split(/[-_ ]+/).filter(Boolean).map((w) => {
    const low = w.toLowerCase();
    if (low === 'gpt') return 'GPT';
    if (/^o\d/.test(low) || /^\d/.test(w)) return w;
    return w[0].toUpperCase() + w.slice(1);
  }).join(' ');
}

// opt — the ACP config option «model»; info — what models:now returned ({tiers, served}).
// -> {text, title, real}: text for the chip; real — true when the real LLM is named (not the tier alone)
export function modelLabel(opt, info) {
  const values = [];
  for (const o of (opt && opt.options) || []) {
    if (o && Array.isArray(o.options)) values.push(...o.options); else if (o) values.push(o);
  }
  const cur = values.find((v) => v.value === (opt && opt.currentValue));
  const raw = (cur && cur.name) || (opt && opt.currentValue) || '';
  const tier = tierOf(opt && opt.currentValue) || tierOf(raw);
  const tiers = (info && info.tiers) || {};
  const served = (info && info.served) || {};
  // auto: the router picks per request — the one that answered last is the honest answer
  const real = tier === 'auto' ? (served.tier === 'auto' || !served.tier ? served.model : '') : tiers[tier]
    || (served.tier === tier ? served.model : '');
  if (!tier) {
    // not a SYSAI tier (another endpoint, a model named directly): show it without the provider noise
    const plain = String(raw).replace(/^custom endpoint\s*·\s*/i, '');
    return { text: plain || 'модель', short: plain || 'модель', title: `Модель разговора: ${raw || 'не названа'}`, real: Boolean(plain) };
  }
  const name = TIER_RU[tier] || tier;
  const lines = [`Уровень SYSAI: ${name} (sysai/${tier})`];
  if (real) lines.push(`LLM: ${real}`);
  if (served.model && served.model !== real) lines.push(`Последний ответ: ${served.model}${served.route ? ` (${served.route})` : ''}`);
  if (!real) lines.push('Какая LLM за уровнем — SYSAI ещё не ответил (нет связи или старый сервер)');
  return { text: real ? `${shortModel(real)} · ${name.toLowerCase()}` : `${name} · sysai/${tier}`,
    short: real ? shortModel(real) : `${name} · sysai/${tier}`, title: lines.join('\n'), real: Boolean(real) };
}
