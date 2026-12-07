// The level of the model for the next stage of a project → the model of the conversation. plc_stage_update writes
// the level and its reason into pipeline.json (`model`: hub/seed/plc-kit/plcmodel.py); Hermes changes the model of a
// session only between two messages (ACP session/set_config_option). So the window sets it before a message goes
// and, when a stage closes in the middle of a turn, ends the turn there and goes on by itself. Only a model Hermes
// itself lists is set: the one option that names «sysai/<level>»; none or several — the model stays, and the window
// says so. No DOM here: the unit tests import it.
import { describeTool } from './toolname.mjs';

export const MODEL_OPTION = 'model';

// the models Hermes offers for the conversation: null — it offers no choice of model at all
function offered(config) {
  const opt = (config || []).find((o) => o && o.id === MODEL_OPTION);
  if (!opt) return null;
  const values = [];
  for (const o of opt.options || []) {
    if (o && Array.isArray(o.options)) values.push(...o.options);
    else if (o) values.push(o);
  }
  return { current: String(opt.currentValue || ''), values: values.map((v) => String(v.value || '')) };
}

// The option of Hermes for a level: «sysai/strong» itself, or the only one that ends with it after a separator
// (a provider prefix). '' — no such option, or more than one: nothing is picked for the engineer.
function optionFor(values, tier) {
  const name = `sysai/${tier}`;
  if (values.includes(name)) return name;
  const ends = values.filter((v) => v.endsWith(name) && /[^a-z0-9]/i.test(v[v.length - name.length - 1] || ''));
  return ends.length === 1 ? ends[0] : '';
}

const forStage = (model) => (model.stage_title ? ` для этапа «${model.stage_title}»` : '');

// What the window does about the level written in pipeline.json. `applied` — the key of the level it has already
// dealt with in this conversation: a level is acted on once, so a model the engineer picks by hand afterwards stays
// until the level changes. -> {action: none | set | keep | missing, key, value, notice}
export function modelPlan({ config, model, applied = '' }) {
  const none = { action: 'none', key: applied, value: '', notice: '' };
  const level = (key) => (model && typeof model[key] === 'string' ? model[key] : '');
  const tier = level('tier');
  const wanted = level('wanted');
  if (!tier && !wanted) return none;
  const key = `${tier}|${wanted}`;
  if (key === applied) return none;
  const reason = String(model.reason || '').trim();
  if (!tier) {
    // the project asks for a level, and which one the agent may take is not known (its rules were not read)
    return { action: 'keep', key, value: '', notice: `Модель разговора не меняется${forStage(model)}: ${reason}.` };
  }
  const list = offered(config);
  if (!list) {
    return { action: 'missing', key, value: '',
      notice: `Уровень модели${forStage(model)} — sysai/${tier} (${reason}), но Hermes не даёт выбрать модель разговора: `
        + 'она остаётся прежней.' };
  }
  const name = `sysai/${tier}`;
  const value = optionFor(list.values, tier);
  if (!value) {
    return { action: 'missing', key, value: '',
      notice: `Уровень модели${forStage(model)} — ${name} (${reason}), но в списке моделей Hermes его нет: разговор `
        + `остаётся на ${list.current || 'прежней модели'}. Модель можно выбрать вручную под полем сообщения.` };
  }
  if (list.current === value) {
    // the level the project asks for is not the one it gets: the engineer reads why the model did not change
    const notice = model.wanted ? `Модель разговора остаётся ${name}${forStage(model)}: ${reason}.` : '';
    return { action: 'keep', key, value, notice };
  }
  return { action: 'set', key, value, name, notice: `Модель разговора — ${name}${forStage(model)}: ${reason}.` };
}

// plc_stage_update went through: the next stage, and with it the level, may be another one now
export function stageUpdated(d) {
  return Boolean(d) && d.status === 'completed' && describeTool(d).tool === 'plc_stage_update';
}

// The turn is ended in the middle only for a stage that is still to do: after the last stage the agent is writing
// its summary, and the model changes before the next message as usual.
export function handsOver(plan, model) {
  return Boolean(plan && plan.action === 'set' && model && model.stage);
}

export function handoffNotice(plan, model) {
  return `Следующий этап${model.stage_title ? ` «${model.stage_title}»` : ''} идёт на ${plan.name}: ${String(model.reason || '').trim()}. `
    + 'Модель меняется только между сообщениями — останавливаю ход, ставлю модель и продолжаю.';
}

export function handoffText(plan, model) {
  return `Окно остановило ход, чтобы сменить модель разговора: теперь ${plan.name}${forStage(model)}. Это не ошибка и не `
    + 'просьба инженера. Продолжай с этого этапа: сначала plc_stage_update с одной project_dir, сделанное не переделывай.';
}
